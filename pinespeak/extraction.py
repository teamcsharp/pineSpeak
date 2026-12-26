"""Explicit extraction of one freshly selected Clip recording; never controls capture.

Requests are ephemeral capabilities owned by the authenticated actor. Ordinary
worker jobs remain durable and independent if the requesting client goes away.
"""
import asyncio
import json
import math
import time
import uuid
from datetime import datetime, timezone
from .worker import DeviceUnavailable
from .media import digest_file


class ExtractionError(ValueError):
    pass


class ExtractionFailure(Exception):
    def __init__(self, reason, message):
        self.reason, self.message = reason, message


class LatestExtraction:
    REQUEST_SECONDS = 1800
    RETAIN_SECONDS = 600
    POLL_SECONDS = .5
    MAX_ACTIVE = 8
    MAX_REQUESTS = 32
    MAX_TEXT = 2_000_000

    def __init__(self, worker):
        self.worker = worker
        self.requests = {}
        self.closed = False

    def view(self, request):
        keys = ('id', 'state', 'closed', 'reason', 'message', 'started_at', 'expires_at',
                'session_id', 'recording_id', 'history_id', 'selection_basis')
        result = {key: request[key] for key in keys}
        if request['state'] == 'ready':
            result['text'] = request['text']
        return result

    def get(self, request_id, actor):
        request = self.requests.get(request_id)
        if request is None:
            raise KeyError('Extraction request not found; the service may have restarted. Request it again.')
        if request['owner'] != actor:
            raise PermissionError('Extraction request belongs to another client')
        return self.view(request)

    def start(self, actor):
        if self.closed:
            raise ExtractionError('PineSpeak is shutting down')
        config = self.worker.config
        if not config.scheduler or config.legacy_scheduler or not config.device_operations:
            raise ExtractionError('The PineSpeak device scheduler must be enabled for latest-word extraction')
        now = time.time()
        for key, old in list(self.requests.items()):
            if old['closed'] and old['finished_at'] + self.RETAIN_SECONDS < now:
                del self.requests[key]
        active = sum(not item['closed'] for item in self.requests.values())
        if active >= self.MAX_ACTIVE:
            raise ExtractionError('Too many extraction requests are active; wait for one to finish')
        while len(self.requests) >= self.MAX_REQUESTS:
            completed = [item for item in self.requests.values() if item['closed']]
            if not completed:
                raise ExtractionError('Too many extraction requests are active')
            del self.requests[min(completed, key=lambda item: item['finished_at'])['id']]
        request = dict(id=uuid.uuid4().hex, owner=actor, state='queued', closed=False,
                       reason=None, message='Waiting to inspect the Clip', started_at=now,
                       expires_at=now+self.REQUEST_SECONDS, session_id=None, recording_id=None,
                       history_id=None, selection_basis=None, finished_at=None)
        self.requests[request['id']] = request
        request['task'] = asyncio.create_task(self.run(request))
        return self.view(request)

    def state(self, request, state, message):
        request['state'], request['message'] = state, message

    def finish(self, request, reason=None, message=None, text=None):
        request.update(closed=True, finished_at=time.time(), reason=reason,
                       state='ready' if text is not None else 'error',
                       message=message or 'Latest words are ready')
        if text is not None:
            request['text'] = text

    @staticmethod
    def signature(item):
        return item.get('files'), item.get('size')

    def prior(self):
        with self.worker.store.connection() as db:
            sessions = {row['id']: json.loads(row['metadata']) for row in db.execute('SELECT id,metadata FROM sessions')}
            rows = {row['session_id']: dict(row) for row in db.execute(
                "SELECT r.session_id,r.synced_at,(SELECT min(j.created_at) FROM jobs j WHERE j.kind='sync' AND j.session_id=r.session_id) AS first_seen_at FROM recordings r WHERE r.device_id='Clip_B1FB'")}
        return sessions, rows

    @staticmethod
    def timestamp(sid, now):
        try:
            if len(sid) != 14 or not sid.isascii() or not sid.isdigit():
                return None
            stamp = datetime.strptime(sid, '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc)
            value = stamp.timestamp()
            return value if stamp.year >= 2000 and value <= now + 300 else None
        except (ValueError, OverflowError):
            return None

    def choose(self, inventory, prior, journal=None):
        """Never infer chronology from small reset IDs or ingestion order."""
        if not inventory:
            raise ExtractionFailure('no_recordings', 'The Clip has no recordings. Record a message and try again.')
        ids = [str(item['id']) for item in inventory]
        if len(set(ids)) != len(ids):
            raise ExtractionFailure('invalid_inventory', 'The Clip returned an inconsistent recording list. Try again.')
        if len(inventory) == 1:
            return inventory[0], 'only_device_recording'
        sessions, rows = prior
        def existed_before(item, before):
            sid = str(item['id'])
            old, row = sessions.get(sid), rows.get(sid)
            return (old is not None and row is not None and row['synced_at'] <= before
                    and all(isinstance(value, int) and value >= 0 for value in self.signature(item))
                    and self.signature(old) == self.signature(item))
        # Connected notification order can disambiguate a clock-reset session,
        # but only when every competing recording demonstrably existed earlier.
        if journal and journal.get('connected') is True and journal.get('state') == 'IDLE' and not journal.get('gap') and not journal.get('errors'):
            starts, stopped = {}, []
            for event in journal.get('events', []):
                if event.get('connection_epoch') != journal.get('connection_epoch'):
                    continue
                sid, observed = event.get('session_id'), event.get('observed_at')
                if not isinstance(observed, (float, int)) or not math.isfinite(observed):
                    continue
                if event.get('type') == 'recording.started':
                    starts[sid] = observed
                elif event.get('type') == 'recording.stopped' and sid in starts and observed >= starts[sid]:
                    stopped.append((observed, sid, starts[sid]))
            if stopped:
                _, sid, started = max(stopped)
                candidate = next((item for item in inventory if str(item['id']) == sid), None)
                if candidate and all(str(item['id']) == sid or existed_before(item, started) for item in inventory):
                    return candidate, 'observed_recording'
        now = time.time()
        dated = [(self.timestamp(sid, now), item) for sid, item in zip(ids, inventory)]
        valid = [(stamp, item) for stamp, item in dated if stamp is not None]
        if valid:
            stamp, candidate = max(valid, key=lambda pair: pair[0])
            # A known newer calendar ID must not hide an unseen lower-date
            # recording after a device clock rollback. Notification evidence
            # above can disambiguate; absent that, require explicit selection.
            candidate_id = str(candidate['id'])
            known_candidate = candidate_id in sessions and candidate_id in rows
            lower_unseen = any(value is not None and value < stamp and
                               (str(item['id']) not in sessions or str(item['id']) not in rows
                                or self.signature(sessions[str(item['id'])]) != self.signature(item))
                               for value, item in dated)
            lower_arrived_later = known_candidate and any(
                value is not None and value < stamp and str(item['id']) in rows
                and (rows[str(item['id'])].get('first_seen_at') or rows[str(item['id'])]['synced_at'])
                    > rows[candidate_id]['synced_at']
                for value, item in dated)
            if (not (known_candidate and lower_unseen) and not lower_arrived_later
                    and all(value is not None or existed_before(item, stamp) for value, item in dated)):
                return candidate, 'device_timestamp'
        raise ExtractionFailure('ambiguous_latest', 'The Clip clock cannot identify the newest recording safely. Choose the recording in History.')

    async def inspect(self, request):
        worker = self.worker
        while True:
            if not worker.presence().get('connected'):
                self.state(request, 'waiting_for_device', 'Waiting for the Clip to return')
                worker.next_presence = 0
            elif (worker.live_link and worker.live_link.active) or worker.operation.locked():
                self.state(request, 'synchronizing', 'Waiting for the device to become available')
            else:
                async with worker.operation:
                    if worker.live_link and worker.live_link.active:
                        continue
                    try:
                        prior = self.prior()
                        inspected_at = time.time()
                        self.state(request, 'synchronizing', 'Checking the current recordings on the Clip')
                        if not await worker.discover():
                            self.state(request, 'waiting_for_idle', 'Finish the recording with the Clip button')
                        else:
                            inventory = list(worker.last_inventory)
                            await worker.refresh_status()
                            if worker.status.get('state') != 'IDLE' or worker.status.get('recording') or worker.status.get('sync'):
                                self.state(request, 'waiting_for_idle', 'Finish the recording with the Clip button')
                            else:
                                journal = None
                                if getattr(worker, 'button_link', None):
                                    try:
                                        journal = await worker.button_link.journal()
                                    except Exception:
                                        pass
                                changed = journal and any(
                                    isinstance(event.get('observed_at'), (int, float))
                                    and event['observed_at'] > inspected_at
                                    for event in journal.get('events', []))
                                if journal and journal.get('connected') is not True:
                                    self.state(request, 'waiting_for_device', 'Waiting for the Clip to return')
                                elif journal and (journal.get('state') not in ('IDLE', None) or changed):
                                    self.state(request, 'waiting_for_idle', 'Checking the recording that just changed')
                                else:
                                    selected, basis = self.choose(inventory, prior, journal)
                                    return selected, basis
                    except DeviceUnavailable:
                        self.state(request, 'waiting_for_device', 'Waiting for the Clip to return')
            await asyncio.sleep(self.POLL_SECONDS)

    def recording(self, sid):
        with self.worker.store.connection() as db:
            row = db.execute("SELECT id FROM recordings WHERE device_id='Clip_B1FB' AND session_id=?", (sid,)).fetchone()
        return self.worker.store.get(row['id']) if row else None

    def check_selected(self, selected):
        sid = str(selected['id'])
        store = self.worker.store
        row, session = self.recording(sid), store.session(sid)
        if row and row.get('trashed'):
            raise ExtractionFailure('latest_trashed', 'The newest recording is in Trash. Restore it in History first.')
        if session and session['state'] in ('deleting', 'device_deleted', 'delete_unconfirmed'):
            raise ExtractionFailure('latest_unavailable', 'The newest recording is unavailable or its deletion is unresolved. Check History.')
        if selected.get('recording') or selected.get('state') in ('RECORDING', 'PAUSED'):
            raise ExtractionFailure('recording_changed', 'The Clip recording changed during inspection. Finish it and try again.')
        if selected.get('files') == 0 or selected.get('size') == 0:
            raise ExtractionFailure('no_audio', 'The newest recording has no audio yet. Finish the recording and try again.')
        return row

    async def wait_job(self, request, job, phase):
        while True:
            current = self.worker.store.job(job['id'])
            if current is None or current['state'] in ('failed', 'cancelled'):
                raise ExtractionFailure(phase+'_failed', 'The selected recording could not be '+('synchronized' if phase == 'synchronizing' else 'transcribed')+'. Check History and retry.')
            if current['state'] == 'completed':
                return
            if current['state'] == 'waiting_for_device':
                self.state(request, 'waiting_for_device', 'Waiting for the Clip to finish transferring this recording')
            else:
                self.state(request, phase, 'Synchronizing the selected recording' if phase == 'synchronizing' else 'Transcribing the selected recording')
            await asyncio.sleep(self.POLL_SECONDS)

    async def extract(self, request):
        selected, basis = await self.inspect(request)
        sid = str(selected['id'])
        request.update(session_id=sid, selection_basis=basis)
        self.check_selected(selected)
        await self.wait_job(request, self.worker.queue_sync(sid, force=True), 'synchronizing')
        row = self.check_selected(selected)
        session = self.worker.store.session(sid)
        if not row or not session or self.signature(session['metadata']) != self.signature(selected):
            raise ExtractionFailure('recording_changed', 'The selected recording changed during synchronization. Try again.')
        if row.get('verification_error') or not row['metadata'].get('device_inventory_verified'):
            raise ExtractionFailure('audio_unverified', 'The selected audio has not been verified. Synchronize it again.')
        digest, rid = row['digest'], row['id']
        request.update(recording_id=rid, history_id='recording:'+rid)
        if row['machine_text'] is None:
            await self.wait_job(request, self.worker.queue_transcription(row, force=True, priority=10), 'transcribing')
        # Serialize the final file/DB check with the worker's transfer and
        # canonical-file replacement. Waiting for jobs never holds this lock.
        async with self.worker.operation:
            session = self.worker.store.session(sid)
            if not session or self.signature(session['metadata']) != self.signature(selected):
                raise ExtractionFailure('recording_changed', 'The selected recording changed before its text was ready. Try again.')
            row = self.check_selected(selected)
            if not row or row['digest'] != digest or row.get('verification_error'):
                raise ExtractionFailure('audio_changed', 'The selected audio changed before its text was ready. Try again.')
            path = self.worker.media.audio(rid)
            actual = await asyncio.to_thread(digest_file, path)
            row = self.check_selected(selected)
            if not row or row['digest'] != digest or actual != digest or row.get('verification_error'):
                raise ExtractionFailure('audio_changed', 'The selected audio changed before its text was ready. Try again.')
            text = row['machine_text']
            if not isinstance(text, str) or not text.strip():
                raise ExtractionFailure('no_speech', 'No spoken words were found in the newest recording.')
            if len(text) > self.MAX_TEXT:
                raise ExtractionFailure('text_too_large', 'The transcript is too large for quick copying. Export it from History.')
            self.finish(request, text=text)

    async def run(self, request):
        try:
            await asyncio.wait_for(self.extract(request), self.REQUEST_SECONDS)
        except asyncio.CancelledError:
            self.finish(request, 'service_stopped', 'PineSpeak stopped before extraction finished. Request it again.')
            raise
        except asyncio.TimeoutError:
            self.finish(request, 'timed_out', 'Extraction timed out. Bring the Clip nearby, finish recording, and try again.')
        except ExtractionFailure as exc:
            self.finish(request, exc.reason, exc.message)
        except Exception:
            # Provider errors can contain paths or credentials; do not expose them.
            self.finish(request, 'extraction_failed', 'Extraction failed. Check the selected recording in History and retry.')

    async def close(self):
        self.closed = True
        tasks = [item['task'] for item in self.requests.values() if not item['task'].done()]
        for item in self.requests.values():
            if not item['closed']:
                self.finish(item, 'service_stopped', 'PineSpeak stopped before extraction finished. Request it again.')
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
