"""Physical recording observations and guarded silence stop in the existing owner.

Firmware has no button/AT origin flag. source=device is an unsolicited SD
transition not associated with a command through this owner. No observation
connects, starts capture, changes device settings, or reads recorded audio.
Only the explicit silence-stop endpoint may stop the exact observed session.
"""
from collections import OrderedDict, deque
import re
import math
import threading
import time
import uuid

from fastapi import Query, HTTPException
from pydantic import BaseModel, Field, ConfigDict


class ButtonEvents:
    SOFT_SECONDS = 2.0
    # The computer may play music while a silence runs out, and the pendant hears it from the speakers. Measured there, it
    # stays around level 1 with short tips above; a voice at the pendant has level 3 and more for most of a syllable.
    VOICE_LEVEL = 3
    VOICE_FRAMES = 4  # of 20 ms each, within one notification
    # Something that hums or drives past gets as loud, but stays level. A voice falls off between its syllables.
    VOICE_SWING = 2
    SWING_PACKETS = 3
    LONGEST_GAP = 15.0  # a weak link holds the notifications back, sometimes for seconds
    HELD_SECONDS = 4  # longer than any hold: should its end never arrive

    STATES = frozenset(("IDLE", "RECORDING", "PAUSED", "STREAMING", "WIFI_SYNC", "UNINITIALIZED", "ERROR"))

    def __init__(self, get_existing, capacity=512, clock=time.time):
        self.get_existing = get_existing
        self.clock = clock
        self.lock = threading.RLock()
        self.boot_id = uuid.uuid4().hex
        self.events = deque(maxlen=capacity)
        self.cursor = 0
        self.connection_epoch = 0
        self.connected = False
        self.state = None
        self.session_id = None
        self.active = None
        self.device = None
        self.errors = 0
        self.last_error = None
        self.commands = OrderedDict()
        self.command_sessions = OrderedDict()
        self.command_token = 0
        self.audio_activity = None
        self.recent = []  # the last few notifications
        self.music = (None, 0.0)  # so many seconds into a silence music begins; known until
        self.held_until = 0.0  # the button is down during a recording, as far as is known
        self.revoked_leases = {}
        self.history_gesture_supported = False
        self._last_double_tap_at = 0.0
        self._last_triple_tap_at = 0.0
        self._last_single_tap_at = 0.0
        self.listener = None

    @staticmethod
    def session(value):
        return value if isinstance(value, str) and re.fullmatch(r"[0-9]{14}", value) else None

    def error(self, code):
        with self.lock:
            self.errors += 1
            self.last_error = code

    @staticmethod
    def is_connected(device):
        try:
            return bool(device is not None and device.is_connected)
        except Exception:
            return False

    def connection(self, device, connected):
        with self.lock:
            if device is not self.device:
                return
            connected = bool(connected)
            if connected == self.connected:
                return
            self.connected = connected
            self.connection_epoch += 1
            self.history_gesture_supported = False
            self._last_double_tap_at = 0.0
            self._last_triple_tap_at = 0.0
            self._last_single_tap_at = 0.0
            # Never carry a recording identity or command intent across links.
            self.active = None
            self.audio_activity = None
            self.state = None
            self.session_id = None
            self.commands.clear()
            self.command_sessions.clear()

    def attach(self, device):
        if device is None:
            if self.device is not None:
                self.connection(self.device, False)
            return
        with self.lock:
            if self.device is not device:
                if self.device is not None:
                    self.connection(self.device, False)
                self.device = device
                self.active = None
                self.state = None
                self.session_id = None
            if getattr(device, "_pinespeak_button_journal", None) is not self:
                previous = getattr(device, "event_callback", None)
                def observe(event):
                    try:
                        self.receive(device, event)
                    except Exception:
                        self.error("event_observer_failed")
                    if previous is not None:
                        try:
                            previous(event)
                        except Exception:
                            self.error("previous_callback_failed")
                device.event_callback = observe
                device._pinespeak_button_journal = self
            self.connection(device, self.is_connected(device))

    def append(self, kind, sid, source, duration=None, state=None):
        self.cursor += 1
        event = {"cursor": self.cursor, "type": kind, "session_id": sid,
                 "observed_at": self.clock(), "source": source,
                 "connected": self.connected, "connection_epoch": self.connection_epoch}
        if isinstance(duration, (int, float)) and not isinstance(duration, bool) and 0 <= duration <= 864000:
            event["duration"] = duration
        if state is not None:
            event["state"] = state
        self.events.append(event)
        if self.listener is not None:
            try:
                self.listener(event)
            except Exception:
                self.error("listener_failed")

    def source_for(self, sid):
        now = self.clock()
        self.commands = OrderedDict((key, value) for key, value in self.commands.items()
                                        if value["until"] >= now)
        if sid in self.command_sessions:
            return "command"
        if any(value["start"] for value in self.commands.values()):
            return "command"
        return "device"

    def receive(self, device, event):
        with self.lock:
            if device is not self.device or not isinstance(event, dict):
                return
            # Read a cached connection property only; never run a status command.
            self.connection(device, self.is_connected(device))
            if not self.connected:
                return
            if event.get("event") == "ble" and event.get("status") == "disconnected":
                self.connection(device, False)
                return
            if event.get("event") == "button":
                # This is a genuine firmware gesture, not a start/stop or
                # pause/resume timing heuristic. Older firmware sends none.
                if (event.get("status") == "double_click" and self.state == "IDLE"
                        and not getattr(device, "_pinespeak_rtc_active", False)):
                    self.history_gesture_supported = True
                    now_dt = self.clock()
                    if (now_dt - self._last_double_tap_at) >= 0.55:
                        self._last_double_tap_at = now_dt
                        self.append("button.double_tap", None, "device", state="IDLE")
                # Firmware 1.0.5: one press, once no second one followed.
                elif (event.get("status") == "single_click" and self.state == "IDLE"
                        and not getattr(device, "_pinespeak_rtc_active", False)):
                    now_st = self.clock()
                    if (now_st - self._last_single_tap_at) >= 0.55:
                        self._last_single_tap_at = now_st
                        self.append("button.single_tap", None, "device", state="IDLE")
                # Firmware 1.0.11: the button is down during a recording. Whoever holds it to end the recording is
                # silent for that second, and that silence must neither end it nor start the music.
                elif event.get("status") in ("down", "up"):
                    down = event["status"] == "down" and self.state == "RECORDING"
                    self.held_until = self.clock() + self.HELD_SECONDS if down else 0.0
                    if down and self.audio_activity:
                        self.audio_activity = {**self.audio_activity, "quiet_since": None, "calm": 0}
                # Firmware 1.0.5: three presses while watch mode streams end it.
                elif event.get("status") == "triple_click" and getattr(device, "_pinespeak_rtc_active", False):
                    device._pinespeak_rtc_triple_press = True
                # Firmware 1.0.4: a third press shortly after an idle double tap.
                elif (event.get("status") == "triple_click" and self.state == "IDLE"
                        and not getattr(device, "_pinespeak_rtc_active", False)):
                    now_tt = self.clock()
                    if (now_tt - self._last_triple_tap_at) >= 0.55:
                        self._last_triple_tap_at = now_tt
                        self.append("button.triple_tap", None, "device", state="IDLE")
                return
            if event.get("event") == "mark":
                # One press while it records: the pendant goes on and sets a mark there.
                sid = self.session(event.get("session")) or (self.active or {}).get("session_id")
                if self.active and self.active["session_id"] == sid and self.state == "RECORDING":
                    self.append("recording.marked", sid, "device")
                return
            if event.get("event") not in ("state", "state_change"):
                return
            state = event.get("state")
            if state not in self.STATES:
                self.error("invalid_state_event")
                return
            sid = self.session(event.get("session"))
            if state in ("RECORDING", "PAUSED") and not sid and self.active:
                # Just after a start the pendant says it records, but not yet what.
                # Forgetting the recording here would lose its stop.
                return
            old_state, old_sid = self.state, self.session_id
            self.state, self.session_id = state, sid
            if state == "STREAMING":
                self.active = None
                return
            if state in ("RECORDING", "PAUSED") and not sid:
                self.error("invalid_recording_session")
                self.active = None
                return
            if state == "RECORDING":
                if getattr(device, "_pinespeak_rtc_active", False):
                    self.active = None
                    return
                if self.active and self.active["session_id"] == sid:
                    if old_state == "PAUSED":
                        self.append("recording.resumed", sid, self.active["source"])
                    return
                # A status snapshot of an already-running recording is a baseline,
                # never a new button press, including a later pause/resume.
                if old_sid == sid and old_state in ("RECORDING", "PAUSED"):
                    return
                # Without a known idle baseline this may be the resume of an
                # outdoor recording whose start was never observed here.
                if old_state not in ("IDLE", "WIFI_SYNC"):
                    self.active = None
                    return
                source = self.source_for(sid)
                self.active = {"session_id": sid, "source": source}
                self.audio_activity, self.held_until = None, 0.0
                self.append("recording.started", sid, source)
            elif state == "PAUSED":
                if self.active and self.active["session_id"] == sid and old_state != "PAUSED":
                    self.append("recording.paused", sid, self.active["source"])
            elif state in ("IDLE", "WIFI_SYNC"):
                if self.active and self.active["session_id"] == sid:
                    self.append("recording.stopped", sid, self.active["source"], event.get("duration"))
                self.active = None

    def audio_vis(self, device, raw):
        """Observe existing energy notifications; retain no audio or transcript."""
        with self.lock:
            if (device is not self.device or not self.connected or not self.is_connected(device)
                    or self.state != "RECORDING" or not self.active
                    or self.active["source"] != "device" or getattr(device, "_pinespeak_rtc_active", False)):
                return
            if len(raw) == 7 and raw[-1] < 16:
                levels = [level for byte in raw[:6] for level in (byte & 15, byte >> 4)] + [raw[-1]]
            elif len(raw) == 13:
                levels = list(raw)
            else:
                return
            if any(level > 10 for level in levels):
                return
            now = self.clock()
            old = self.audio_activity
            # Missing telemetry is not silence, and not speech either: the silence before it goes on where it was.
            gap = now - old["observed_at"] if old else 0.0
            quiet_since, held = (old.get("quiet_since"), old.get("held", 0.0)) if old else (None, 0.0)
            if gap > .8 and quiet_since is not None:
                quiet_since, held = (quiet_since + gap, held + gap) if gap <= self.LONGEST_GAP else (None, held)
            recent = self.recent = (self.recent if old else [])[1 - self.SWING_PACKETS:] + [levels]
            voice_seen = bool(old and old["voice_seen"])
            # Firmware orders 20 ms frame energies oldest to newest and sends them
            # about every 200 ms. The pause starts after the last loud one, so that a
            # word begun and ended between two notifications counts as well.
            after = next((k for k, level in enumerate(reversed(levels)) if level >= 2), None)
            loud_until = old.get("loud_until") if old else None
            calm = old.get("calm", 0) if old and quiet_since is not None else 0
            begins, known_until = self.music
            music = begins is not None and now < known_until and quiet_since is not None and now - quiet_since >= begins
            if music and not self.like_a_voice(levels, recent):
                pass  # only the music, or something that hums: the silence goes on
            elif after is not None:
                voice_seen, calm, loud_until = True, 0, now - after * .02
                quiet_since = None if after < 5 else loud_until
            elif voice_seen and quiet_since is None:
                quiet_since = now
            elif quiet_since is not None:
                # Picking a thought up again often starts softly. In a pause that was
                # silent until now this keeps the recording open, for two seconds at
                # most, so that a room's own noise cannot.
                soft = sum(level == 1 for level in levels[-10:]) >= 4
                if soft and calm >= 2 and loud_until is not None and now - loud_until <= self.SOFT_SECONDS:
                    quiet_since = now
                elif not soft and max(levels[-10:]) == 0:
                    calm += 1
            if now < self.held_until:
                quiet_since, calm = None, 0
            self.audio_activity = {"session_id": self.active["session_id"],
                "connection_epoch": self.connection_epoch, "observed_at": now,
                "voice_seen": voice_seen, "quiet_since": quiet_since,
                "loud_until": loud_until, "calm": calm, "held": held,
                "level": levels[-1], "packets": (old["packets"] if old else 0) + 1}

    def like_a_voice(self, levels, recent):
        every = sorted(level for packet in recent for level in packet)
        swing = every[-1 - len(every) // 10] - every[len(every) // 10]
        return sum(level >= self.VOICE_LEVEL for level in levels) >= self.VOICE_FRAMES and swing >= self.VOICE_SWING

    def expect_music(self, after, seconds):
        """From so far into a silence on, only a voice at the pendant itself counts as speech. None: there is no music."""
        with self.lock:
            self.music = (None, 0.0) if after is None else (max(0.0, after - .1), self.clock() + seconds)

    def resume_observation(self, device, boot_id, epoch, sid, start_cursor, start_epoch, lease_id, not_after):
        """Restore metadata for an exact witnessed recording; never issue device commands."""
        with self.lock:
            now = self.clock()
            if (lease_id in self.revoked_leases or isinstance(not_after, bool)
                    or not isinstance(not_after, (int, float)) or not math.isfinite(not_after)
                    or not 0 < not_after - now <= 5):
                raise ValueError("The observation permit expired or was revoked")
            if (device is not self.device or self.boot_id != boot_id or self.connection_epoch != epoch
                    or not self.connected or not self.is_connected(device)
                    or self.state not in ("RECORDING", "PAUSED") or self.session_id != sid
                    or getattr(device, "_pinespeak_rtc_active", False) or self.source_for(sid) != "device"):
                raise ValueError("The original physical recording is not currently connected")
            start = next((item for item in self.events if item["cursor"] == start_cursor), None)
            if (not start or start["type"] != "recording.started" or start["source"] != "device"
                    or start["session_id"] != sid or start["connection_epoch"] != start_epoch
                    or start_epoch > epoch or not 0 <= now - start["observed_at"] <= 3600):
                raise ValueError("The original recording start is no longer confirmed")
            if any(item["cursor"] > start_cursor and item["session_id"] == sid
                    and item["type"] in ("recording.started", "recording.stopped") for item in self.events):
                raise ValueError("The recording ended or its session identity was reused")
            if self.active:
                if (self.active.get("session_id") == sid and self.active.get("continuity_lease_id") == lease_id
                        and self.active.get("start_cursor") == start_cursor):
                    return {"ok": True, "session_id": sid, "connection_epoch": epoch, "cursor": self.cursor}
                if not (start_epoch == epoch and self.active.get("session_id") == sid
                        and self.active.get("source") == "device"
                        and "continuity_lease_id" not in self.active):
                    raise ValueError("Another recording observation is already active")
                # An HTTP observation gap may leave the BLE owner uninterrupted.
                # Its exact active identity and fresh energy remain authoritative.
            elif start_epoch == epoch:
                raise ValueError("The same-connection recording is no longer actively observed")
            self.active = {"session_id": sid, "source": "device", "continuity_lease_id": lease_id,
                           "start_cursor": start_cursor}
            if start_epoch < epoch:
                # A BLE gap requires new speech and a fresh contiguous silence run.
                self.audio_activity = None
            return {"ok": True, "session_id": sid, "connection_epoch": epoch, "cursor": self.cursor}

    def validate_silence_stop(self, device, boot_id, epoch, sid, silence_seconds, lease_id, not_after):
        """Called again immediately before BLE write, after command settling."""
        with self.lock:
            audio = self.audio_activity
            now = self.clock()
            if lease_id in self.revoked_leases or not 0 < not_after - now <= 5:
                raise ValueError("The silence-stop permit expired or was revoked")
            if (device is not self.device or self.boot_id != boot_id or self.connection_epoch != epoch
                    or not self.connected or not self.is_connected(device)
                    or self.state != "RECORDING" or not self.active
                    or self.active["session_id"] != sid or self.active["source"] != "device"
                    or self.active.get("continuity_lease_id", lease_id) != lease_id
                    or getattr(device, "_pinespeak_rtc_active", False)):
                raise ValueError("The physical recording changed; silence stop was not sent")
            if (not audio or audio["session_id"] != sid or audio["connection_epoch"] != epoch
                    or not audio["voice_seen"] or audio["quiet_since"] is None
                    or now - audio["observed_at"] > .8 or now - audio["observed_at"] < 0
                    or now - audio["quiet_since"] < silence_seconds):
                raise ValueError("Fresh silence is no longer confirmed; stop was not sent")

    def revoke(self, lease_id):
        with self.lock:
            now = self.clock()
            self.revoked_leases = {key: deadline for key, deadline in self.revoked_leases.items() if deadline > now}
            self.revoked_leases[lease_id] = now + 30
            # Lease starts are globally exclusive; this bound also prevents an
            # unlimited metadata cache if a local caller sends many revokes.
            while len(self.revoked_leases) > 1024:
                del self.revoked_leases[min(self.revoked_leases, key=self.revoked_leases.get)]

    def confirm_silence_stop(self, device, boot_id, epoch, sid, result):
        """An exact STOP acknowledgement can cover a dropped state notification."""
        data = result.get("data", {}) if isinstance(result, dict) else {}
        if not isinstance(result, dict) or result.get("ok") is not True or not isinstance(data, dict) or data.get("session") != sid:
            raise ValueError("The Clip did not acknowledge the expected physical recording")
        with self.lock:
            if device is not self.device or self.boot_id != boot_id or self.connection_epoch != epoch:
                return
            if not any(event["type"] == "recording.stopped" and event["session_id"] == sid
                       and event["connection_epoch"] == epoch for event in self.events):
                self.append("recording.stopped", sid, "device", data.get("duration"))
            if self.active and self.active["session_id"] == sid:
                self.active = None
                self.state = "IDLE"
                self.audio_activity = None

    def command_started(self, device, command):
        with self.lock:
            if device is not self.device:
                return None
            self.connection(device, self.is_connected(device))
            text = str(command).strip().upper()
            self.command_token += 1
            token = self.command_token
            if text == "AT+START" or text.startswith("AT+START="):
                self.commands[token] = {"start": True, "until": self.clock() + 60}
                while len(self.commands) > 128:
                    self.commands.popitem(last=False)
            # Include the command text only internally; the endpoint never returns it.
            return (token, text, self.cursor)

    def command_finished(self, device, ticket, result=None, failed=False):
        if ticket is None:
            return
        with self.lock:
            if device is not self.device:
                return
            token, text, before_cursor = ticket
            if text == "AT+START" or text.startswith("AT+START="):
                data = result.get("data", {}) if isinstance(result, dict) else {}
                sid = self.session(data.get("session") if isinstance(data, dict) else None)
                if sid:
                    self.command_sessions[sid] = True
                    self.command_sessions.move_to_end(sid)
                    while len(self.command_sessions) > 128:
                        self.command_sessions.popitem(last=False)
                    self.commands.pop(token, None)
                elif isinstance(result, dict) and result.get("ok") is False:
                    self.commands.pop(token, None)
                # An uncertain/lost START reply retains bounded suppression,
                # so a late local command event cannot become dictation.
            if text == "AT+GSTAT" and isinstance(result, dict) and isinstance(result.get("data"), dict):
                # The SDK asks for the name once, while it connects. When that fails it files every later recording
                # under "Unknown_Device", and no computer gets those words. Every status tells the name as well.
                name = result["data"].get("device")
                if isinstance(name, str) and name.strip() and getattr(device, "_device_name", None) in (None, "", "Unknown_Device"):
                    device._device_name = name.strip()
            if text == "AT+GSTAT" and self.cursor == before_cursor and isinstance(result, dict) and result.get("ok"):
                data = result.get("data")
                if isinstance(data, dict) and data.get("state") in self.STATES:
                    state, sid = data["state"], self.session(data.get("session"))
                    if state in ("RECORDING", "PAUSED") and not sid and self.active:
                        return  # as in receive(): not named yet, but still that recording
                    self.state, self.session_id = state, sid
                    if self.active and (sid != self.active["session_id"] or state not in ("RECORDING", "PAUSED")):
                        # A missing stop event is not reconstructed from polling.
                        self.active = None

    def snapshot(self, after=0):
        self.attach(self.get_existing())
        with self.lock:
            oldest = self.events[0]["cursor"] if self.events else self.cursor + 1
            return {"ok": True, "boot_id": self.boot_id, "cursor": self.cursor,
                    "oldest_cursor": oldest, "gap": after > self.cursor or after < oldest - 1,
                    "connected": self.connected, "connection_epoch": self.connection_epoch,
                    "state": self.state, "session_id": self.session_id,
                    "events": [dict(event) for event in self.events if event["cursor"] > after],
                    "errors": self.errors, "last_error": self.last_error,
                    "silence_stop_supported": callable(getattr(self.device, "_pinespeak_stop_physical", None)),
                    "audio_activity": dict(self.audio_activity) if self.audio_activity else None,
                    "audio_activity_interval_seconds": .2, "audio_activity_window_seconds": .1,
                    "continuity_resume_supported": True,
                    "history_gesture_protocol_supported": True,
                    "history_gesture_supported": self.history_gesture_supported}


class SilenceStop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    boot_id: str = Field(min_length=1, max_length=80)
    connection_epoch: int = Field(ge=0)
    session_id: str = Field(pattern=r"^[0-9]{14}$")
    silence_seconds: float = Field(ge=.02, le=4, allow_inf_nan=False)
    lease_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    not_after: float = Field(allow_inf_nan=False)


class ResumeObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    boot_id: str = Field(min_length=1, max_length=80)
    connection_epoch: int = Field(ge=0, strict=True)
    session_id: str = Field(pattern=r"^[0-9]{14}$")
    start_cursor: int = Field(ge=1, strict=True)
    start_connection_epoch: int = Field(ge=0, strict=True)
    lease_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    not_after: float = Field(allow_inf_nan=False)


class ExpectMusic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after: float | None = Field(None, ge=.3, le=10, allow_inf_nan=False)
    seconds: float = Field(60, gt=0, le=120, allow_inf_nan=False)


class RevokeLease(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lease_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def install(app, get_existing):
    observer = ButtonEvents(get_existing)
    @app.get("/api/button-events")
    async def button_events(after: int = Query(0, ge=0)):
        return observer.snapshot(after)
    @app.post("/api/button-events/stop-on-silence")
    async def stop_on_silence(req: SilenceStop):
        device = get_existing()  # Never connect or acquire another device here.
        if device is None or not callable(getattr(device, "_pinespeak_stop_physical", None)):
            raise HTTPException(409, "Physical silence stop is unavailable")
        try:
            result = await device._pinespeak_stop_physical(
                req.boot_id, req.connection_epoch, req.session_id, req.silence_seconds, req.lease_id, req.not_after)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(503, "The existing Clip connection could not confirm silence stop") from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise HTTPException(409, "The Clip did not confirm silence stop")
        return {"ok": True, "session_id": req.session_id}
    @app.post("/api/button-events/music")
    async def expect_music(req: ExpectMusic):
        observer.expect_music(req.after, req.seconds)
        return {"ok": True}
    @app.post("/api/button-events/reconnect")
    async def reconnect():
        """The next status request lets go of the pendant and connects to it anew. Only marked here: that request holds the
        service's own lock. Disconnecting from here as well crossed a connection being made, and left one without answers."""
        device = get_existing()
        if device is None or not hasattr(device, "_unsynced"):
            return {"ok": True, "reconnecting": False}
        if observer.snapshot(0).get("state") in ("RECORDING", "PAUSED"):
            raise HTTPException(409, "The Clip is recording")
        device._unsynced = True
        return {"ok": True, "reconnecting": True}
    @app.post("/api/button-events/resume-observation")
    async def resume_observation(req: ResumeObservation):
        device = get_existing()  # Metadata only: never connect or send a command.
        try:
            return observer.resume_observation(device, req.boot_id, req.connection_epoch, req.session_id,
                req.start_cursor, req.start_connection_epoch, req.lease_id, req.not_after)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    @app.post("/api/button-events/revoke")
    async def revoke_lease(req: RevokeLease):
        observer.revoke(req.lease_id)
        return {"ok": True}
    return observer
