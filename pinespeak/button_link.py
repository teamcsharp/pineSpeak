"""Explicit, ephemeral routing of newly observed physical Clip recordings.

The existing Clip owner journals notifications and validates guarded silence
stops; this coordinator never opens a Bluetooth connection or starts audio.
The regular worker saves/transcribes recordings independently, including after
a routing lease has been disarmed.
"""
import asyncio
import hashlib
import hmac
import json
import math
import re
import statistics
import time
import uuid
from collections import deque
import httpx
from . import casual, failed
from .live_link import LiveError


class ButtonLink:
    LEASE_SECONDS = 15
    POLL_SECONDS = 0.03
    MAX_PENDING = 16
    OBSERVER_GRACE_SECONDS = 3
    PROCESSING_SECONDS = 600
    CONTINUITY_SECONDS = 3600
    MAX_EVENTS = 256
    HISTORY_GESTURE_SECONDS = 5
    MAX_EVENT_BYTES = 1024 * 1024
    MAX_EVENT_WAIT_SECONDS = 5
    ROUTING_EVENTS = {"recording.started", "recording.stopped", "recording.paused", "recording.resumed",
                      "processing", "capture.pending", "recording.failed", "recording.silence", "transcript.final", "history.requested"}

    STEPS = {"recording.started": "listening", "recording.stopped": "transcribing", "processing": "transcribing",
             "transcript.final": "done", "recording.failed": "failed"}
    step = ("off", 0.0)
    ran_out = False  # the recording ended by its silence, not by the button

    def now(self, state=None):
        """What the pendant is doing, for the desktop widget and the Notebook. `state` is what it says itself."""
        step, at = self.step
        if state == "RECORDING" and step != "listening":
            step, at = self.step = ("listening", time.time())
        elif state == "IDLE" and step == "listening" and time.time() - at > 1:
            step, at = self.step = ("transcribing" if self.active else "off", time.time())
        elif step == "transcribing" and not self.expecting(time.time() - at):
            step, at = self.step = ("off", time.time())  # its words went another way: nobody would ever say that they came
        s = self.current if self.current and not self.current["closed"] else None
        pause = s.get("pause") if s and step == "listening" else None
        until = time.time()
        if pause:  # nothing heard for a while because of a weak link: the silence does not run on meanwhile
            seen = ((self.last_snapshot or {}).get("audio_activity") or {}).get("observed_at")
            if isinstance(seen, (int, float)) and seen >= pause["since"]:
                until = min(until, seen + .8)
        return {"step": "pause" if pause else step if s or state or step != "listening" else "off", "age": round(time.time() - at, 2), "ran_out": self.ran_out,
                "left": round(max(0, pause["seconds"] - (until - pause["since"])), 2) if pause else None,
                "quiet": round(max(0, until - pause["since"]), 2) if pause else None,
                "silence": max(self.LEAST_SILENCE, self.current["silence_seconds"] if self.current else 0), "takes": self.takes(s),
                "soon": self.soon() if step == "transcribing" else None}

    async def music(self, after):
        """The computer will play music from so far into a silence on: the pendant hears it, and it must not pass for speech."""
        response = await self.client.post("/api/button-events/music", json={"after": after}, timeout=3)
        return not response.is_error

    TAKES = 4.0  # until there is something to go by
    _takes = (None, 0.0, TAKES)

    def takes(self, s=None):
        """Seconds from the end of a recording until its words are there: the middle of what recordings of about this length took lately."""
        item = next((i for i in reversed((s or {}).get("pending", {}).values()) if i.get("started_at") and not i.get("stopped")), None)
        since, now = item and item["started_at"], time.time()
        if self._takes[0] == since and now - self._takes[1] < (5 if since else 60):
            return self._takes[2]
        try:
            with self.worker.store.connection() as db:
                rows = [tuple(r) for r in db.execute(
                    "SELECT * FROM (SELECT audio_duration_sec AS long,coalesce(delivered_at,client_received_at,final_emitted_at)-recording_stopped_at AS took FROM dictation_traces "
                    "WHERE recording_stopped_at IS NOT NULL AND audio_duration_sec>0 ORDER BY recording_started_at DESC LIMIT 150) WHERE took BETWEEN 0.2 AND 60 LIMIT 120")]
            if since:
                long = max(1.0, now - since)
                rows = sorted(rows, key=lambda r: abs(r[0] - long) / (5 + long))[:15]
            value = round(statistics.median(r[1] for r in rows), 2) if len(rows) >= 5 else self.TAKES
        except Exception:
            value = self.TAKES
        self._takes = (since, now, value)
        return value

    _writing = (None, 0.0)

    def soon(self):
        """Seconds until the words of the last recording are there, from the moment they are being written down on."""
        sid = next((k for k, i in reversed((self.current or {}).get("pending", {}).items()) if i.get("stopped")), None)
        if not sid:
            return None
        if self._writing[0] != sid:
            try:
                with self.worker.store.connection() as db:
                    row = db.execute("SELECT asr_started_at,audio_duration_sec FROM dictation_traces WHERE session_id=? AND asr_started_at IS NOT NULL", (sid,)).fetchone()
                    if not row:
                        return None
                    long = row[1] or 20
                    took = [r[0] for r in db.execute(
                        "SELECT asr_completed_at-asr_started_at FROM (SELECT * FROM dictation_traces WHERE asr_completed_at>asr_started_at AND audio_duration_sec>0 "
                        "ORDER BY recording_started_at DESC LIMIT 120) ORDER BY abs(audio_duration_sec-?) LIMIT 15", (long,))]
            except Exception:
                return None
            self._writing = (sid, row[0] + (statistics.median(took) if len(took) >= 5 else 1.2) + .15)
        return round(max(0, self._writing[1] - time.time()), 2)

    def expecting(self, age):
        """Are the words of a recording still on their way to the computer that holds the link?"""
        return age < 3 or bool(self.active and self.current["pending"]) and age < self.PROCESSING_SECONDS

    async def reset(self, reconnect=True):
        """Starts the pendant over: nothing is waited for any more, and its connection is made anew. What was
        recorded stays in the library; only its words are no longer typed."""
        ended, s = 0, self.current
        if self.active:
            for sid in list(s["pending"]):
                s["pending"].pop(sid, None)
                self.emit(s, "recording.failed", {"segment_id": sid, "session_id": sid, "reason": "reset"})
                ended += 1
            self.show_pause(s)
            self.refresh_state(s)
        self.step, self.ran_out = ("off", time.time()), False
        connection = "kept"
        if reconnect:
            try:
                response = await self.client.post("/api/button-events/reconnect", json={}, timeout=13)
                connection = "recording" if response.status_code == 409 else "unavailable" if response.is_error else "renewed"
            except Exception:
                connection = "unavailable"
            self.worker.next_poll = 0
        return {"ok": True, "ended": ended, "connection": connection}

    UNUSABLE_SECONDS = 15  # words that came but cannot be handed out are not waited for any longer
    IDLE_SECONDS = 2.0  # idle this long without a stop: the stop was lost
    EARLY_SECONDS = 3.0  # less said than this may only be a noise or a first word
    EARLY_SILENCE = 3.0
    PICK_UP_SECONDS = .5  # each time a thought is picked up again, later pauses in it may last this much longer
    LONGEST_PAUSE = 4.0
    # In 256 recordings (164 minutes) of this library speech went on after a pause of 1.5 s in 19 % of them, after 2 s in
    # 10 %, after 2.5 s in 6 %. A shorter silence than this never ends a recording, whatever a computer asks for.
    LEAST_SILENCE = 2.5

    def __init__(self, worker, live):
        self.worker = worker
        self.live = live
        self.start_lock = live.start_lock
        self.client = httpx.AsyncClient(base_url=worker.config.clip_url, timeout=4, trust_env=False)
        self.sessions = {}
        self.current = None
        self.last_snapshot = None
        self.last_snapshot_at = 0
        self.history_wake = None
        with self.worker.store.connection() as db:
            row = db.execute("SELECT value FROM library_metadata WHERE key='history_wake_recipient'").fetchone()
            wanted_row = db.execute("SELECT value FROM library_metadata WHERE key='live_link_wanted'").fetchone()
        try:
            recipient = json.loads(row["value"]) if row else None
            self.history_recipient = recipient if (isinstance(recipient, dict)
                and isinstance(recipient.get("actor"), str)
                and re.fullmatch(r"[a-f0-9]{64}", recipient.get("client_hash", ""))) else None
        except (ValueError, TypeError):
            self.history_recipient = None
        self.live_link_wanted = bool(wanted_row and wanted_row["value"] == "1")

    @property
    def active(self):
        self.expire()
        return bool(self.current and not self.current["closed"])

    def expire(self):
        if self.current and not self.current["closed"] and time.time() >= self.current["expires_at"]:
            self.finish(self.current, "lease_expired")

    async def look(self):
        """The pendant's own state, also when no computer is watching its button."""
        if time.time() - self.last_snapshot_at > .5:
            try:
                await self.journal()
            except Exception:
                return None
        return self.last_snapshot.get("state") if self.last_snapshot.get("connected") else None

    async def journal(self, after=0):
        response = await self.client.get("/api/button-events", params={"after": after})
        data = response.json()
        if response.is_error or data.get("ok") is not True:
            raise LiveError("Clip button observation is unavailable; update its service")
        if (not isinstance(data.get("boot_id"), str) or not data["boot_id"]
                or not isinstance(data.get("cursor"), int) or data["cursor"] < 0
                or not isinstance(data.get("connection_epoch"), int)
                or not isinstance(data.get("events"), list)):
            raise LiveError("Clip button observation returned an invalid response")
        self.last_snapshot, self.last_snapshot_at = data, time.time()
        return data

    # Set by the API: does what this press is set to do. It sorts out repeats by gesture ID.
    on_press = None
    PRESSES = {"button.single_tap": "single", "button.triple_tap": "triple"}

    def press_gesture(self, boot_id, event, now):
        at = event["observed_at"]
        if (self.on_press and event.get("source") == "device" and event.get("state") in ("IDLE", "WIFI_SYNC")
                and 0 <= now - at <= self.HISTORY_GESTURE_SECONDS):
            self.on_press(self.PRESSES[event["type"]], f"{boot_id}:{event['cursor']}")

    async def gestures(self, after=0):
        """Lightweight read-only double-tap gesture feed for native desktop overlays.

        Never touches or competes with an active button-link lease, and reuses a
        very fresh snapshot when ButtonLink.poll() is already polling at 30ms.
        """
        after = max(0, int(after or 0))
        snap = self.last_snapshot
        if (snap is None or (time.time() - self.last_snapshot_at) > 0.04
                or (after > 0 and snap.get("cursor", 0) < after)):
            snap = await self.journal(after)
        boot_id = str(snap.get("boot_id") or "")
        cursor = int(snap.get("cursor") or 0)
        connected = snap.get("connected") is True
        state = str(snap.get("state") or "unknown")
        now = time.time()
        items = []
        last_at = -1.0
        for ev in snap.get("events") or []:
            ev_cursor = ev.get("cursor")
            if not isinstance(ev_cursor, int) or ev_cursor <= after:
                continue
            if ev.get("type") != "button.double_tap":
                continue
            at = ev.get("observed_at")
            if (ev.get("connected") is not True or ev.get("source") != "device"
                    or ev.get("state") not in ("IDLE", "WIFI_SYNC")
                    or isinstance(at, bool) or not isinstance(at, (int, float))
                    or not math.isfinite(at)):
                continue
            if not (0 <= now - at <= self.HISTORY_GESTURE_SECONDS):
                continue
            if last_at >= 0 and abs(at - last_at) < 0.55:
                continue
            last_at = at
            items.append({
                "id": ev_cursor,
                "event": "history.requested",
                "payload": {
                    "requested_at": at,
                    "source": "device_double_tap",
                    "gesture_id": f"{boot_id}:{ev_cursor}",
                },
            })
        return {
            "ok": True,
            "boot_id": boot_id,
            "cursor": cursor,
            "connected": connected,
            "state": state,
            "server_time": now,
            "items": items,
        }

    async def capabilities(self):
        self.expire()
        try:
            data = await self.journal()
            supported, connected, reason = True, data.get("connected") is True, None
        except Exception:
            supported, connected, reason = False, False, "button_observer_unavailable"
        s = self.current
        # The PineBox credential is shared by computers. The random lease ID is
        # returned only by start, never discoverable through shared status.
        return {"supported": supported, "connected": connected, "mode": "physical_button",
                "active": self.active, "state": s["state"] if self.active else "idle",
                "reason": reason or (s["reason"] if s and not s["closed"] else None),
                "lease_seconds": self.LEASE_SECONDS, "heartbeat_after": 5,
                "silence_seconds": s["silence_seconds"] if s and not s["closed"] else 1.5,
                "silence_stop_supported": data.get("silence_stop_supported") is True if supported else False,
                "silence_resolution_seconds": .2,
                "history_gesture_protocol_supported": data.get("history_gesture_protocol_supported") is True if supported else False,
                "history_gesture_supported": data.get("history_gesture_supported") is True if supported else False,
                "history_gesture_freshness_seconds": self.HISTORY_GESTURE_SECONDS,
                "history_wake_supported": True,
                "continuity_seconds": self.CONTINUITY_SECONDS,
                "inventory_baseline_ready": bool(s and not s["closed"] and s["inventory_ids"] is not None)}

    def owned(self, lease_id, actor):
        self.expire()
        s = self.sessions.get(lease_id)
        if s is None:
            raise KeyError("Live Link lease not found")
        if s["owner"] != actor:
            raise PermissionError("Live Link belongs to another client")
        return s

    def view(self, s):
        return {key: s[key] for key in ("id", "state", "reason", "expires_at", "closed", "silence_seconds")} | {
            "mode": "physical_button", "lease_seconds": self.LEASE_SECONDS, "heartbeat_after": 5,
            "server_time": time.time()}

    def emit(self, s, event, payload):
        size = len(str(payload).encode("utf-8"))
        if size > self.MAX_EVENT_BYTES:
            self.finish(s, "transcript_too_large")
            return
        while s["events"] and (len(s["events"]) >= self.MAX_EVENTS or s["event_bytes"] + size > self.MAX_EVENT_BYTES):
            old = s["events"].popleft()
            s["event_bytes"] -= old.pop("_size")
        step = self.STEPS.get(event)
        if event == "state":
            step = {"recording": "listening", "closed": "off"}.get(payload.get("state"))
        if step:
            self.step = (step, time.time())
        s["cursor"] += 1
        s["events"].append({"id": s["cursor"], "event": event, "payload": payload, "_size": size,
                            "_routing_generation": s["routing_generation"]})
        # Release every long-polling client of this lease immediately.
        signal = s.pop("_signal", None)
        if signal is not None:
            signal.set()
        if event == "history.requested":
            age = max(0, time.time() - payload["requested_at"])
            s["events"][-1]["_expires_monotonic"] = time.monotonic() + max(0, self.HISTORY_GESTURE_SECONDS - age)
        s["event_bytes"] += size
        s["updated_at"] = time.time()
        if event == "transcript.final":
            sid = payload["session_id"]
            previous = s["recent_finals"].get(sid)
            # Replay retains the original eligibility deadline. Wall-clock
            # adjustments must not extend clipboard-recovery eligibility.
            if not previous or previous["payload"] != payload:
                s["recent_finals"][sid] = {"payload": payload, "at": time.time(),
                    "expires_monotonic": time.monotonic() + self.PROCESSING_SECONDS}
            while len(s["recent_finals"]) > self.MAX_PENDING:
                del s["recent_finals"][min(s["recent_finals"], key=lambda key: s["recent_finals"][key]["at"])]

    def finish(self, s, reason):
        if s["closed"]:
            return
        s["closed"] = True
        s["state"] = "closed"
        s["reason"] = reason
        s["pending"].clear()
        s["recent_finals"].clear()
        if s.get("sdk_stop_used") and not s.get("revoke_task"):
            s["revoke_task"] = asyncio.create_task(self.revoke_stop_permit(s))
        self.emit(s, "state", {"state": "closed", "reason": reason})

    def store_cursor(self):
        with self.worker.store.connection() as db:
            return db.execute("SELECT coalesce(max(id),0) FROM events").fetchone()[0]

    def retained_segments(self, s):
        now = time.monotonic()
        for sid, value in list(s["recent_finals"].items()):
            if now >= value["expires_monotonic"]:
                s["recent_finals"].pop(sid, None)
        return list(dict.fromkeys([sid for sid, item in s["pending"].items() if item["stopped"] or item.get("completion_verified")]
                                  + list(s["recent_finals"])))

    def wait(self, s, reason):
        """Revoke field pins; retain bounded ownership for clipboard recovery."""
        if s["closed"]:
            return
        changed = s["observing"] or s["state"] != "waiting" or s["reason"] != reason
        s["observing"] = False
        if s["gap_started_monotonic"] is None:
            s["gap_started_monotonic"] = time.monotonic()
            s["gap_order_event_id"] = max(1, s["cursor"])
        for item in s["pending"].values():
            item["clipboard_only"] = True
            item["observing_resumed"] = False
            if not item["stopped"]:
                item["continuity"] = True
                item.setdefault("continuity_deadline", time.monotonic() + self.CONTINUITY_SECONDS)
        s["state"], s["reason"] = "waiting", reason
        if changed:
            retained = self.retained_segments(s)
            s["routing_generation"] += 1
            self.emit(s, "watch.reset", {"state": "waiting", "reason": reason,
                "retained_segments": retained, "clipboard_only": True})
            self.emit(s, "state", {"state": "waiting", "reason": reason})
            # A completed event may have been queued immediately before reset.
            # Replay preserves an existing stopped pin. A missing local start
            # may recover only to the clipboard with its unexpired atomic
            # observed-capture proof; consumers still deduplicate segment IDs.
            for sid, value in list(s["recent_finals"].items()):
                value["payload"]["clipboard_only"] = True
                self.emit(s, "transcript.final", value["payload"])

    def baseline(self, s, snapshot):
        """Only an observed idle device establishes a new, future-only watch.

        An already-running recording never becomes a new typing target.
        A previously owned exact session may instead resume clipboard-only
        observation through the separate guarded continuity path.
        """
        if snapshot.get("connected") is not True:
            self.wait(s, "disconnected")
            return
        if snapshot.get("state") not in ("IDLE", "WIFI_SYNC"):
            self.wait(s, "waiting_for_idle")
            return
        s["journal_cursor"] = snapshot["cursor"]
        s["boot_id"] = snapshot["boot_id"]
        s["connection_epoch"] = snapshot["connection_epoch"]
        s["observer_errors"] = snapshot.get("errors", 0)
        s["armed_at"] = time.time()
        s["observing"] = True
        s["state"], s["reason"] = "armed", None
        self.emit(s, "state", {"state": "armed"})

    def refresh_state(self, s):
        if s["closed"] or not s["observing"]:
            return
        state = "recording" if any(not item["stopped"] and (not item.get("continuity") or item.get("observing_resumed")) for item in s["pending"].values()) else "processing" if any(item["stopped"] or item.get("completion_verified") for item in s["pending"].values()) else "armed"
        if state != s["state"]:
            s["state"] = state
            self.emit(s, "state", {"state": state})

    @staticmethod
    def instance_hash(value):
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", value):
            raise LiveError("A private local client instance is required")
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def select_history_recipient(self, actor, client_instance):
        # The nonce is a private installation capability, not a machine name.
        # Shared status and durable event feeds never reveal it or its hash.
        recipient = {"actor": actor, "client_hash": self.instance_hash(client_instance)}
        with self.worker.store.connection() as db:
            db.execute("INSERT INTO library_metadata(key,value) VALUES('history_wake_recipient',?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(recipient),))
        self.history_recipient = recipient
        self.history_wake = None

    def set_live_link_wanted(self, wanted):
        self.live_link_wanted = bool(wanted)
        with self.worker.store.connection() as db:
            db.execute("INSERT INTO library_metadata(key,value) VALUES('live_link_wanted',?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if self.live_link_wanted else "0",))

    async def claim(self, actor, client_instance):
        client_hash = self.instance_hash(client_instance)
        async with self.start_lock:
            self.expire()
            self.select_history_recipient(actor, client_instance)
            if self.active and self.current:
                same_client = (self.current.get("owner") == actor
                               and hmac.compare_digest(self.instance_hash(self.current["client_instance"]), client_hash))
                if same_client:
                    return {"claimed": True, "already_active": True, "take_over": False, "server_time": time.time()}
                old = self.current
                self.finish(old, "transferred")
                if old.get("revoke_task"):
                    await old["revoke_task"]
                return {"claimed": True, "already_active": False, "take_over": True, "server_time": time.time()}
            return {"claimed": True, "already_active": False, "take_over": bool(self.live_link_wanted and not self.live.active), "server_time": time.time()}

    async def poll_history_wake(self, actor, client_instance, observer_instance):
        client_hash = self.instance_hash(client_instance)
        observer_hash = self.instance_hash(observer_instance)
        async with self.start_lock:
            self.expire()
            recipient = self.history_recipient
            selected = bool(recipient and recipient["actor"] == actor
                            and hmac.compare_digest(recipient["client_hash"], client_hash))
            result = {"recipient": selected, "state": "waiting", "events": [], "server_time": time.time(),
                      "live_link_wanted": bool(selected and self.live_link_wanted and not self.active and not self.live.active),
                      "clip_connected": False}
            if not selected:
                return result
            # An active lease owns its own gesture stream. Passive polling must
            # neither duplicate that stream nor adopt/discover its private lease.
            if self.active or self.live.active:
                self.history_wake = None
                result["state"] = "active" if self.active else "busy"
                return result
            old = self.history_wake
            same_observer = bool(old and old["observer_hash"] == observer_hash
                                 and time.monotonic() - old["polled_monotonic"] <= self.HISTORY_GESTURE_SECONDS)
            try:
                snapshot = await self.journal(old["cursor"] if same_observer else 0)
            except Exception:
                self.history_wake = None
                return result
            now, monotonic_now = time.time(), time.monotonic()
            result["server_time"] = now
            result["clip_connected"] = snapshot.get("connected") is True
            # Only an already-connected, known-idle journal may wake a desktop.
            # Startup, delayed/restarted desktop polls, transport gaps, malformed
            # pages, and busy snapshots reset the cursor without replay.
            valid = (snapshot.get("connected") is True and snapshot.get("state") in ("IDLE", "WIFI_SYNC")
                     and re.fullmatch(r"[a-f0-9]{32}", snapshot["boot_id"]) is not None
                     and type(snapshot.get("cursor")) is int and snapshot["cursor"] >= 0
                     and type(snapshot.get("connection_epoch")) is int and snapshot["connection_epoch"] >= 0
                     and type(snapshot.get("errors")) is int and snapshot["errors"] >= 0)
            if not valid:
                self.history_wake = None
                return result
            baseline = {"observer_hash": observer_hash, "boot_id": snapshot["boot_id"],
                        "connection_epoch": snapshot["connection_epoch"], "errors": snapshot["errors"],
                        "cursor": snapshot["cursor"], "polled_monotonic": monotonic_now}
            self.history_wake = baseline
            result["state"] = "ready"
            if (not same_observer or snapshot.get("gap")
                    or snapshot["boot_id"] != old["boot_id"]
                    or snapshot["connection_epoch"] != old["connection_epoch"]
                    or snapshot["errors"] != old["errors"]
                    or snapshot["cursor"] < old["cursor"]):
                return result
            expected, events, presses = old["cursor"], [], []
            for item in snapshot["events"]:
                if not isinstance(item, dict) or type(item.get("cursor")) is not int or item["cursor"] != expected + 1:
                    return result
                expected = item["cursor"]
                at = item.get("observed_at")
                if (expected > snapshot["cursor"] or item.get("connected") is not True
                        or item.get("connection_epoch") != snapshot["connection_epoch"]
                        or isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at)):
                    return result
                if (item.get("type") == "button.double_tap" and item.get("source") == "device"
                        and item.get("state") in ("IDLE", "WIFI_SYNC") and 0 <= now - at <= self.HISTORY_GESTURE_SECONDS):
                    events.append({"event": "history.requested", "payload": {
                        "requested_at": at, "source": "device_double_tap",
                        "gesture_id": snapshot["boot_id"] + ":" + str(expected)}})
                elif item.get("type") in self.PRESSES:
                    presses.append(item)
            # Do not deliver a partial page whose unseen suffix could contain a
            # gap or invalid observation. The fresh cursor consumes it once.
            if expected == snapshot["cursor"]:
                result["events"] = events
                for item in presses:
                    self.press_gesture(snapshot["boot_id"], item, now)
            return result

    async def start(self, actor, client_instance, silence_seconds=1.5):
        if isinstance(silence_seconds, bool) or not math.isfinite(silence_seconds) or not .02 <= silence_seconds <= 4:
            raise LiveError("Silence delay must be from 0.02 to 4 seconds")
        self.instance_hash(client_instance)
        async with self.start_lock:
            if self.active:
                raise LiveError("Live Link is already enabled on a computer; turn it off there first")
            if self.live.active:
                raise LiveError("Finish the current voice capture before enabling Live Link")
            try:
                snapshot = await self.journal()
            except Exception:
                snapshot = None
            now = time.time()
            for key, old in list(self.sessions.items()):
                if old["closed"] and now - old["updated_at"] > 600:
                    del self.sessions[key]
            if len(self.sessions) >= 16:
                del self.sessions[min(self.sessions, key=lambda key: self.sessions[key]["updated_at"])]
            s = {"id": uuid.uuid4().hex, "owner": actor, "client_instance": client_instance,
                 "state": "starting", "reason": None, "closed": False, "silence_seconds": silence_seconds, "expires_at": now + self.LEASE_SECONDS,
                 "armed_at": now, "updated_at": now, "cursor": 0, "events": deque(), "event_bytes": 0,
                 "journal_cursor": 0, "boot_id": None, "connection_epoch": None, "observer_errors": None,
                 "store_cursor": self.store_cursor(), "observing": False, "routing_generation": 0,
                 "created_monotonic": time.monotonic(), "created_at": now,
                 "inventory_sequence": 0, "inventory_ids": None, "inventory_at_monotonic": None,
                 "gap_started_monotonic": None, "gap_order_event_id": None,
                 "inventory_order_event_id": None,
                 "known_ids": self.known_recording_ids(),
                 "pending": {}, "seen": set(), "task": None, "recent_finals": {},
                 "observer_failure_since": None, "sdk_stop_used": False,
                 "last_stop_not_after": 0, "revoke_task": None}
            s["initial_store_cursor"] = s["store_cursor"]
            self.select_history_recipient(actor, client_instance)
            self.set_live_link_wanted(True)
            self.sessions[s["id"]] = self.current = s
            # Request the usual device worker's next idle inventory promptly.
            # Arming itself still sends no recording or BLE command.
            self.worker.next_poll = 0
            if snapshot is None:
                self.wait(s, "button_observer_unavailable")
            else:
                self.baseline(s, snapshot)
            s["task"] = asyncio.create_task(self.run(s))
            return self.view(s)

    def heartbeat(self, lease_id, actor):
        s = self.owned(lease_id, actor)
        if not s["closed"]:
            s["expires_at"] = time.time() + self.LEASE_SECONDS
        return self.view(s)

    def settings(self, lease_id, actor, silence_seconds):
        if isinstance(silence_seconds, bool) or not math.isfinite(silence_seconds) or not .02 <= silence_seconds <= 4:
            raise LiveError("Silence delay must be from 0.02 to 4 seconds")
        s = self.owned(lease_id, actor)
        if s["closed"]:
            raise LiveError("Live Link is no longer enabled")
        s["silence_seconds"] = silence_seconds
        self.emit(s, "settings", {"silence_seconds": silence_seconds})
        return self.view(s)

    async def revoke_stop_permit(self, s):
        try:
            response = await self.client.post("/api/button-events/revoke", json={"lease_id": s["id"]}, timeout=1)
            if not response.is_error and response.json().get("ok") is True:
                return
        except Exception:
            pass
        # If the owner cannot acknowledge revocation, wait out the bounded
        # permit before claiming disable is complete. No new stop can be sent.
        await asyncio.sleep(max(0, s.get("last_stop_not_after", 0) - time.time()) + .05)

    async def stop(self, lease_id, actor, keep_wanted=False):
        s = self.owned(lease_id, actor)
        if not keep_wanted:
            self.set_live_link_wanted(False)
        self.finish(s, "disabled")
        if s.get("revoke_task"):
            await s["revoke_task"]
        return self.view(s)

    def events(self, lease_id, actor, after):
        s = self.owned(lease_id, actor)
        if after > s["cursor"] or (s["events"] and after < s["events"][0]["id"] - 1):
            raise LiveError("Live Link event cursor expired; enable it again")
        page = [e for e in s["events"] if e["id"] > after][:100]
        cursor = page[-1]["id"] if page else after
        # A disconnect revokes field targeting. Proven complete captures and
        # bounded continuity claims may survive for clipboard-only recovery.
        # Disable, expiry, or elapsed retention suppress completed words even
        # when the computer had not yet polled the queued final event.
        retained = set(self.retained_segments(s))
        now, monotonic = time.time(), time.monotonic()
        pause = s.get("pause") if not s["closed"] and s["observing"] else None
        pause = pause and {**pause, "remaining": max(0.0, pause["since"] + pause["seconds"] - now)}
        items = [{k: v for k, v in e.items() if not k.startswith("_")} for e in page
                 if not (e["event"] == "transcript.final"
                         and (s["closed"] or e["payload"].get("session_id") not in s["recent_finals"]))
                 and not (e["event"] == "history.requested"
                          and (s["closed"] or not s["observing"]
                               or not 0 <= now - e["payload"]["requested_at"] <= self.HISTORY_GESTURE_SECONDS
                               or monotonic >= e["_expires_monotonic"]))
                 and not (e["event"] in self.ROUTING_EVENTS
                          and e["_routing_generation"] != s["routing_generation"]
                           and not (e["event"] == "recording.stopped" and e["payload"].get("session_id") in retained))]
        return {"items": items, "next_cursor": cursor, "state": s["state"], "reason": s["reason"],
                "closed": s["closed"] and cursor >= s["cursor"], "more": cursor < s["cursor"],
                "server_time": time.time(), "pause": pause,
                "retained_segments": self.retained_segments(s) if s["state"] == "waiting" else [],
                "continuity_pending": sum(bool(item.get("continuity")) for item in s["pending"].values())}

    async def wait_events(self, lease_id, actor, after, wait=0):
        """Return the next event page, holding an empty one for up to wait seconds.

        A held request delivers a gesture as soon as it is observed instead of on
        the client's next poll. Ownership is checked again after the hold, and the
        lease expiry is unaffected: only heartbeats renew it.
        """
        page = self.events(lease_id, actor, after)
        if not wait > 0:
            return page
        started = time.monotonic()
        if not page["items"] and not page["closed"] and page["next_cursor"] <= after:
            signal = self.owned(lease_id, actor).setdefault("_signal", asyncio.Event())
            try:
                await asyncio.wait_for(signal.wait(), min(wait, self.MAX_EVENT_WAIT_SECONDS))
            except asyncio.TimeoutError:
                pass
            page = self.events(lease_id, actor, after)
        return {**page, "long_poll": True, "held_seconds": time.monotonic() - started}

    def known_recording_ids(self):
        with self.worker.store.connection() as db:
            return {row[0] for row in db.execute(
                "SELECT id FROM sessions UNION SELECT session_id FROM recordings WHERE device_id='Clip_B1FB'")}

    @staticmethod
    def inventory_signature(item):
        files, size = item.get("files"), item.get("size")
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in (files, size)):
            return None
        return files, size

    def process_inventory(self, s):
        """Claim only complete, stable inventory differences inside this lease."""
        receipt = getattr(self.worker, "inventory_receipt", None)
        if s["closed"] or not isinstance(receipt, dict):
            return
        sequence = receipt.get("sequence")
        if not isinstance(sequence, int) or sequence <= s["inventory_sequence"]:
            return
        s["inventory_sequence"] = sequence
        began, finished, at = (receipt.get(key) for key in
                              ("started_monotonic", "observed_monotonic", "observed_at"))
        if (any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                for value in (began, finished, at))
                or not s["created_monotonic"] <= began <= finished <= time.monotonic()
                or not isinstance(receipt.get("items"), list)):
            return
        inventory = {}
        for row in receipt["items"]:
            sid = str(row.get("id", "")) if isinstance(row, dict) else ""
            if not re.fullmatch(r"[0-9]{14}", sid) or sid in inventory:
                return
            inventory[sid] = row
        previous = s["inventory_ids"]
        ownership_from = s["gap_started_monotonic"] if s["gap_started_monotonic"] is not None else s["inventory_at_monotonic"]
        continuity_recent = ownership_from is not None and 0 <= finished - ownership_from <= self.CONTINUITY_SECONDS
        order_anchor = s["gap_order_event_id"] if s["gap_started_monotonic"] is not None else s["inventory_order_event_id"]
        new_ids = {sid for sid in inventory if previous is not None and continuity_recent
                   and sid not in previous and sid not in s["known_ids"] and sid not in s["seen"]}
        ambiguous = len(new_ids) > 1
        if ambiguous:
            self.emit(s, "watch.notice", {"reason": "history_only_ambiguous_batch", "count": len(new_ids)})
        s["inventory_ids"] = set(inventory) | (previous or set())
        s["inventory_at_monotonic"] = finished
        for sid, row in inventory.items():
            signature = self.inventory_signature(row)
            if not signature or row.get("recording") or row.get("state") in ("RECORDING", "PAUSED"):
                continue
            item = s["pending"].get(sid)
            new = sid in new_ids and not ambiguous
            if item is None and new:
                s["seen"].add(sid)
                if len(s["pending"]) >= self.MAX_PENDING:
                    self.emit(s, "watch.notice", {"reason": "history_only_capacity"})
                    continue
                item = {"started_at": s["created_at"], "stopped": False, "continuity": True,
                        "clipboard_only": True, "basis": "inventory_delta", "claimed_at": at,
                        "inventory_order": order_anchor,
                        "continuity_deadline": time.monotonic() + self.CONTINUITY_SECONDS}
                s["pending"][sid] = item
            if item and item.get("continuity") and time.monotonic() < item["continuity_deadline"]:
                if not item.get("completion_verified") or item.get("inventory_signature") != signature:
                    # ASR may finish before a stable return inventory proves
                    # completion. Revisit this lease's outbox, never old history.
                    s["store_cursor"] = min(s["store_cursor"], s["initial_store_cursor"])
                item["completion_verified"] = True
                item["inventory_signature"] = signature
                item.setdefault("basis", "observed_start")
                item.setdefault("claimed_at", item["started_at"])
                if not item.get("claim_event_id"):
                    order = item.get("start_event_id", item.get("inventory_order", s["cursor"] + 1))
                    self.emit(s, "capture.pending", {"session_id": sid, "segment_id": sid,
                        "basis": item["basis"], "claimed_at": item["claimed_at"],
                        "clipboard_only": True, "order_event_id": order})
                    item["claim_event_id"] = order
        s["known_ids"].update(inventory)
        s["inventory_order_event_id"] = max(1, s["cursor"])
        if s["gap_started_monotonic"] is None or finished >= s["gap_started_monotonic"]:
            s["gap_started_monotonic"] = None
            s["gap_order_event_id"] = None

    def recording_exists(self, sid, before):
        with self.worker.store.connection() as db:
            return db.execute("SELECT 1 FROM recordings WHERE device_id='Clip_B1FB' AND session_id=? AND synced_at<=?", (sid, before)).fetchone() is not None

    async def resume_observation(self, s, snapshot):
        """Reattach only an exact previously observed start; never start audio."""
        sid = snapshot.get("session_id")
        item = s["pending"].get(sid)
        if (snapshot.get("connected") is not True or snapshot.get("state") not in ("RECORDING", "PAUSED")
                or snapshot.get("continuity_resume_supported") is not True or not item
                or item["stopped"] or not item.get("continuity")
                or snapshot["boot_id"] != item.get("sdk_start_boot")
                or time.monotonic() >= item.get("continuity_deadline", 0)
                or time.monotonic() < item.get("resume_retry_at", 0)):
            return False
        self.expire()
        if s["closed"]:
            return False
        try:
            s["sdk_stop_used"] = True
            deadline = min(s["expires_at"], time.time() + 3)
            s["last_stop_not_after"] = max(s["last_stop_not_after"], deadline)
            response = await self.client.post("/api/button-events/resume-observation", json={
                "boot_id": snapshot["boot_id"], "connection_epoch": snapshot["connection_epoch"],
                "session_id": sid, "start_cursor": item["sdk_start_cursor"],
                "start_connection_epoch": item["sdk_start_epoch"],
                "lease_id": s["id"], "not_after": deadline}, timeout=4)
            data = response.json()
            self.expire()
            if (s["closed"] or response.is_error or data.get("ok") is not True
                    or data.get("session_id") != sid or data.get("connection_epoch") != snapshot["connection_epoch"]
                    or not isinstance(data.get("cursor"), int) or data["cursor"] < snapshot["cursor"]):
                item["resume_retry_at"] = time.monotonic() + 1
                return False
            s["boot_id"], s["connection_epoch"] = snapshot["boot_id"], snapshot["connection_epoch"]
            s["observer_errors"] = snapshot.get("errors", 0)
            s["journal_cursor"] = data["cursor"]
            s["observing"] = True
            item["observing_resumed"] = True
            s["state"], s["reason"] = "recording", None
            self.emit(s, "capture.pending", {"session_id": sid, "segment_id": sid,
                "basis": "observed_start", "claimed_at": item["started_at"], "clipboard_only": True,
                "order_event_id": item["start_event_id"], "awaiting_device": False, "recording": True})
            self.emit(s, "state", {"state": "recording", "clipboard_only": True})
            return True
        except Exception:
            item["resume_retry_at"] = time.monotonic() + 1
            return False

    @staticmethod
    def picked_up(item, quiet, held=0):
        """Count how often speech went on after a pause that was already running out. `held`: how long nothing arrived in it."""
        heard, quiet = quiet, None if quiet is None else quiet - held
        before, seen = item.get("quiet"), item.get("quiet_for", 0)
        if quiet is None or before is None or quiet > before + .05:
            if before is not None and seen >= .7:
                item["picked_up"] = item.get("picked_up", 0) + 1
            item["quiet_for"] = 0
        if quiet is not None:
            item["quiet_for"] = max(item.get("quiet_for", 0), time.time() - heard)
        item["quiet"] = quiet

    @staticmethod
    def show_pause(s, sid=None, since=None, seconds=None):
        """The pause that is running out, for the ring on the computer. Not an event: only the latest one matters."""
        pause = None if since is None else {"session_id": sid, "since": since, "seconds": seconds}
        if pause != s.get("pause"):
            s["pause"] = pause
            signal = s.pop("_signal", None)
            if signal is not None:
                signal.set()

    async def stop_on_silence(self, s, snapshot):
        """Only the exact new physical recording may be stopped on fresh silence."""
        heard = snapshot.get("audio_activity")
        if isinstance(heard, dict) and s["pending"].get(heard.get("session_id")):
            self.picked_up(s["pending"][heard["session_id"]], heard.get("quiet_since"), heard.get("held") or 0)
        if snapshot.get("state") != "RECORDING" or not isinstance(heard, dict) or heard.get("quiet_since") is None:
            self.show_pause(s)
        if s["closed"] or not s["observing"] or snapshot.get("silence_stop_supported") is not True:
            return
        audio = snapshot.get("audio_activity")
        if not isinstance(audio, dict):
            return
        sid = audio.get("session_id")
        item = s["pending"].get(sid)
        now = time.time()
        observed, quiet = audio.get("observed_at"), audio.get("quiet_since")
        if (not item or item["stopped"] or snapshot.get("state") != "RECORDING"
                or snapshot.get("session_id") != sid or audio.get("connection_epoch") != s["connection_epoch"]
                or audio.get("voice_seen") is not True or item.get("silence_stop_requested")
                or now < item.get("stop_retry_at", 0)
                or any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                       for value in (observed, quiet))
                or observed < item["started_at"] or not 0 <= now - observed <= .8
                or quiet < item["started_at"]):
            return
        # A click or a first word is not yet a dictation: give it longer before ending it.
        least = max(s["silence_seconds"], self.LEAST_SILENCE)
        needed = least if quiet - item["started_at"] >= self.EARLY_SECONDS else max(least, self.EARLY_SILENCE)
        needed = max(needed, min(self.LONGEST_PAUSE, needed + self.PICK_UP_SECONDS * min(3, item.get("picked_up", 0))))
        self.show_pause(s, sid, quiet, needed)
        if now - quiet < needed:
            return
        if self.worker.operation.locked():
            return
        async with self.worker.operation:
            self.expire()
            if s["closed"] or not s["observing"]:
                return
            try:
                s["sdk_stop_used"] = True
                not_after = min(s["expires_at"], time.time() + 3)
                s["last_stop_not_after"] = not_after
                self.ran_out = True  # said before it stops, which is seen at once
                response = await self.client.post("/api/button-events/stop-on-silence", json={
                    "boot_id": s["boot_id"], "connection_epoch": s["connection_epoch"],
                    "session_id": sid, "silence_seconds": needed,
                    "lease_id": s["id"], "not_after": not_after}, timeout=7)
                data = response.json()
                if response.is_error or data.get("ok") is not True or data.get("session_id") != sid:
                    item["stop_retry_at"] = time.time() + 1
                    self.ran_out = False
                    return
                self.expire()
                if s["closed"] or not s["observing"]:
                    return
                item["silence_stop_requested"] = True
                self.emit(s, "recording.silence", {"segment_id": sid, "session_id": sid})
                # Confirmed SDK stop observation drives the ordinary sync path
                # on the next poll; do not invent a completed transcript here.
            except Exception:
                self.ran_out = False
                item["stop_retry_at"] = time.time() + 1

    def stopped(self, s, sid, item, at):
        item["stopped"] = True
        item["stopped_at"] = at
        self.emit(s, "recording.stopped", {"segment_id": sid, "session_id": sid, "stopped_at": at})
        self.emit(s, "processing", {"segment_id": sid, "session_id": sid})
        if hasattr(self.worker.store, "trace_upsert"):
            self.worker.store.trace_upsert(sid, recording_stopped_at=at, sync_queued_at=time.time(), status="syncing")
        # Fast path: sync this exact session_id directly at top priority
        # instead of paginating all 100+ sessions over BLE first.
        if hasattr(self.worker, "queue_sync"):
            self.worker.queue_sync(sid, priority=10)
        else:
            self.worker.next_poll = 0
            self.worker.store.enqueue("discover", "discover:physical-stop:" + sid, priority=10)

    def missed_stops(self, s, snapshot):
        """A stop can get lost on the way. The pendant records one thing at a time, so a
        recording is over once it has been idle for a moment, or has begun another."""
        open_ones = [(sid, item) for sid, item in s["pending"].items() if not item["stopped"] and not item.get("continuity")]
        idle, now = snapshot.get("state") in ("IDLE", "WIFI_SYNC"), time.time()
        for n, (sid, item) in enumerate(open_ones):
            if idle:
                item.setdefault("idle_since", now)
            else:
                item.pop("idle_since", None)
            if n < len(open_ones) - 1 or idle and now - item["idle_since"] >= self.IDLE_SECONDS:
                self.stopped(s, sid, item, now)

    async def poll(self, s):
        self.expire()
        if s["closed"]:
            return
        self.process_inventory(s)
        try:
            snapshot = await self.journal(s["journal_cursor"] if s["observing"] else 0)
        except Exception:
            now = time.time()
            if s["observer_failure_since"] is None:
                s["observer_failure_since"] = now
            if now - s["observer_failure_since"] >= self.OBSERVER_GRACE_SECONDS:
                self.wait(s, "button_observer_unavailable")
            self.process_store(s)
            return
        s["observer_failure_since"] = None
        self.expire()
        if s["closed"]:
            return
        if not s["observing"]:
            if await self.resume_observation(s, snapshot):
                self.process_store(s)
                return
            self.baseline(s, snapshot)
            self.process_store(s)
            return
        # A break invalidates old routing, but not the user's enabled setting.
        # Re-arm on a later idle observation with fresh journal/store cursors.
        if snapshot["boot_id"] != s["boot_id"]:
            self.wait(s, "observer_restarted"); self.process_store(s); return
        connection_lost = snapshot.get("connected") is not True or snapshot["connection_epoch"] != s["connection_epoch"]
        if (snapshot.get("gap") or snapshot["cursor"] < s["journal_cursor"]
                or snapshot.get("errors", 0) != s["observer_errors"]):
            self.wait(s, "observation_gap"); self.process_store(s); return
        previous = s["journal_cursor"]
        boundary = False
        for event in snapshot["events"]:
            cursor = event.get("cursor")
            if not isinstance(cursor, int) or cursor != previous + 1 or cursor > snapshot["cursor"]:
                self.wait(s, "observation_gap"); self.process_store(s); return
            if event.get("connection_epoch") != s["connection_epoch"] and connection_lost:
                boundary = True
                break
            previous = s["journal_cursor"] = cursor
            sid = str(event.get("session_id", ""))
            kind = event.get("type")
            at = event.get("observed_at")
            if (event.get("connected") is not True or event.get("connection_epoch") != s["connection_epoch"]
                    or isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at)):
                self.wait(s, "observation_gap"); self.process_store(s); return
            if kind == "button.double_tap":
                # A UI request is useful only while the same live connection
                # and lease remain current. Never recover it from an old epoch.
                now = time.time()
                if (not connection_lost and snapshot.get("state") in ("IDLE", "WIFI_SYNC")
                        and event.get("state") in ("IDLE", "WIFI_SYNC") and event.get("source") == "device"
                        and re.fullmatch(r"[a-f0-9]{32}", s["boot_id"])
                        and at >= s["armed_at"] and 0 <= now - at <= self.HISTORY_GESTURE_SECONDS):
                    self.emit(s, "history.requested", {"requested_at": at,
                        "source": "device_double_tap", "gesture_id": s["boot_id"] + ":" + str(cursor)})
                continue
            if kind in self.PRESSES:
                if not connection_lost and at >= s["armed_at"]:
                    self.press_gesture(s["boot_id"], event, time.time())
                continue
            if not re.fullmatch(r"[0-9]{14}", sid):
                continue
            if kind == "recording.started":
                self.ran_out = False
                if event.get("source") != "device" or at < s["armed_at"] or sid in s["seen"] or self.recording_exists(sid, s["armed_at"]):
                    continue
                if len(s["pending"]) >= self.MAX_PENDING or len(s["seen"]) >= 4096:
                    self.emit(s, "watch.notice", {"reason": "history_only_capacity"})
                    continue
                s["seen"].add(sid)
                s["pending"][sid] = {"started_at": at, "stopped": False,
                    "sdk_start_cursor": cursor, "sdk_start_epoch": s["connection_epoch"],
                    "sdk_start_boot": s["boot_id"]}
                if getattr(self.worker, "parts", None):
                    self.worker.parts.began(sid, at)
                self.emit(s, "recording.started", {"segment_id": sid, "session_id": sid, "started_at": at})
                s["pending"][sid]["start_event_id"] = s["cursor"]
                if hasattr(self.worker.store, "trace_upsert"):
                    self.worker.store.trace_upsert(sid, recording_started_at=at, status="recording")
            elif sid in s["pending"]:
                item = s["pending"][sid]
                if kind == "recording.stopped" and not item["stopped"]:
                    self.stopped(s, sid, item, at)
                elif kind == "recording.marked" and not item["stopped"] and getattr(self.worker, "parts", None):
                    self.worker.parts.marked(sid, at)
                elif kind in ("recording.paused", "recording.resumed"):
                    self.emit(s, kind, {"segment_id": sid, "session_id": sid})
        # Consume the contiguous owned-epoch prefix before a reconnect reset.
        # Never adopt a different epoch's unseen starts as field targets.
        if connection_lost and (boundary or s["journal_cursor"] >= snapshot["cursor"]):
            self.wait(s, "disconnected"); self.process_store(s); return
        # Drain SDK pages before consuming completions, preserving start/stop order.
        if s["journal_cursor"] < snapshot["cursor"]:
            if s["journal_cursor"] == previous and not snapshot["events"]:
                self.wait(s, "observation_gap")
            self.refresh_state(s)
            return
        if not connection_lost:
            self.missed_stops(s, snapshot)
        await self.stop_on_silence(s, snapshot)
        self.expire()
        if s["closed"]:
            return
        self.process_store(s)

    def process_store(self, s):
        if s["closed"]:
            return
        now = time.time()
        for sid, item in list(s["pending"].items()):
            expired = (time.monotonic() >= item.get("continuity_deadline", float("inf"))
                       if item.get("continuity") else
                       item["stopped"] and now - item.get("stopped_at", item["started_at"]) > self.PROCESSING_SECONDS)
            unusable = not item.get("continuity") and now - item.get("unusable_since", now) > self.UNUSABLE_SECONDS
            if expired or unusable:
                self.emit(s, "recording.failed", {"segment_id": sid, "session_id": sid,
                    "reason": "processing_timeout" if expired else "words_unusable"})
                s["pending"].pop(sid, None)
        result = self.worker.store.events(s["store_cursor"], 200)
        for event in result["items"]:
            s["store_cursor"] = event["id"]
            payload = event.get("payload", {})
            if event["event"] in ("job.failed", "job.canceled", "job.cancelled"):
                job = self.worker.store.job(payload.get("job_id"))
                if job:
                    if (event["event"] == "job.failed" and job["kind"] in ("sync", "discover")
                            and job.get("payload", {}).get("retry_on_return")):
                        continue
                    failed_sid = job.get("session_id")
                    if not failed_sid and job.get("recording_id"):
                        source = self.worker.store.get(job["recording_id"])
                        failed_sid = source.get("session_id") if source else None
                    pending = s["pending"].get(failed_sid)
                    if pending and (pending["stopped"] or pending.get("completion_verified")) and event["created_at"] >= pending["started_at"]:
                        self.emit(s, "recording.failed", {"segment_id": failed_sid, "session_id": failed_sid,
                            "reason": "processing_failed" if event["event"] == "job.failed" else "processing_canceled"})
                        s["pending"].pop(failed_sid, None)
                continue
            sid = str(payload.get("session_id", ""))
            item = s["pending"].get(sid)
            if event["event"] == "transcription.completed" and item and item["stopped"] and event["created_at"] >= item["started_at"]:
                item.setdefault("unusable_since", now)  # unless they pass what follows, now or when they are written down again
            if (event["event"] != "transcription.completed" or not item or not (item["stopped"] or item.get("completion_verified"))
                    or payload.get("device_id") != "Clip_B1FB"
                    or event["created_at"] < item["started_at"]):
                continue
            rid = payload.get("recording_id")
            row = self.worker.store.get(rid) if isinstance(rid, str) else None
            if (not row or row.get("trashed") or row.get("verification_error")
                    or row.get("session_id") != sid or row.get("device_id") != "Clip_B1FB"):
                continue
            if item.get("continuity"):
                session = self.worker.store.session(sid)
                if (not session or session["state"] != "complete"
                        or self.inventory_signature(session["metadata"]) != item.get("inventory_signature")
                        or not row.get("metadata", {}).get("device_inventory_verified")):
                    continue
            text = payload.get("text")
            if not isinstance(text, str) or row.get("machine_text") != text:
                continue
            final = {"segment_id": sid, "session_id": sid, "recording_id": rid,
                     "text": text.strip()}
            commands = getattr(self.worker, "commands", None)
            command = commands.held("recording:" + rid) if commands else None
            if failed.kind(text) in ("silence", "sound") or len(text) > failed.LONGEST and failed.kind(text) == "repeat" or self.worker.store.is_noise(rid):
                final["text"] = ""  # a noise is never typed
            page_router = getattr(self.worker.store, "page_dictation", None)
            document = page_router.delivered("recording:" + rid) if page_router else None
            if document:
                final["text"], final["command"], final["document"] = "", {"name": "Notebook page", "target": "document"}, document
            elif command:
                # Spark is carrying these words out; the PC must not type or copy them.
                final["text"], final["command"] = "", command
            elif final["text"] and getattr(self.worker, "casual", None):
                document = self.worker.casual.take("recording:" + rid, text)
                if document:  # added to the document that is being spoken; typed and copied nowhere
                    final["text"], final["command"], final["document"] = "", dict(casual.ENTRY), document
            if item.get("basis") != "inventory_delta":
                final["started_at"] = item["started_at"]
            if item.get("clipboard_only"):
                final["clipboard_only"] = True
            if item.get("continuity"):
                final["continuity_capture"] = {"basis": item["basis"],
                    "claimed_at": item["claimed_at"], "completed_at": time.time(),
                    "order_event_id": item["claim_event_id"], "expires_at": time.time() + self.PROCESSING_SECONDS,
                    "clipboard_only": True}
            start_id = item.get("start_event_id")
            stopped_at = item.get("stopped_at")
            if (not item.get("continuity") and isinstance(start_id, int) and not isinstance(start_id, bool) and 0 < start_id <= s["cursor"]
                    and isinstance(stopped_at, (int, float)) and not isinstance(stopped_at, bool)
                    and math.isfinite(stopped_at) and item["started_at"] <= stopped_at <= time.time()):
                # Atomic proof lets a client recover a missed start to its own
                # clipboard only. It never authorizes inferring a field pin.
                # Unwatched/offline recordings cannot enter this pending map.
                final["observed_capture"] = {"started_at": item["started_at"], "stopped_at": stopped_at,
                    "start_event_id": start_id, "expires_at": time.time() + self.PROCESSING_SECONDS}
            self.emit(s, "transcript.final", final)
            if hasattr(self.worker.store, "trace_upsert"):
                self.worker.store.trace_upsert(sid, recording_id=rid, final_emitted_at=time.time(), status="delivering")
            s["pending"].pop(sid, None)
        self.refresh_state(s)

    async def run(self, s):
        try:
            while not s["closed"]:
                try:
                    await self.poll(s)
                except Exception:
                    self.wait(s, "routing_unavailable")
                await asyncio.sleep(self.POLL_SECONDS)
        except asyncio.CancelledError:
            self.finish(s, "service_shutdown")

    async def close(self):
        for s in self.sessions.values():
            self.finish(s, "service_shutdown")
            if s["task"] and not s["task"].done():
                s["task"].cancel()
        await asyncio.gather(*(s["task"] for s in self.sessions.values() if s["task"]), return_exceptions=True)
        await asyncio.gather(*(s["revoke_task"] for s in self.sessions.values() if s.get("revoke_task")), return_exceptions=True)
        await self.client.aclose()
