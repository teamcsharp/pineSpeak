"""Nabu Voice PE / external dictation mode state, ingest, and active-PC routing."""
from __future__ import annotations

import math
import statistics
import threading
import time
import uuid
from collections import deque
from typing import Any

from .adapters import format_dialogue


class ExternalDictationRouter:
    """Routes Nabu (and other external voice box) dictations into history and the active PC.

    - Persists Nabu dictation mode ("assistant" | "dictation") in SQLite library_metadata.
    - Tracks recently active PineLink PCs by idle_seconds and explicit claims.
    - Atomically hands each fresh dictation to exactly ONE active PC for instant text-box
      injection (never double-pasting across multiple computers).
    """

    TTL_SECONDS = 20.0
    MAX_QUEUE = 64
    PC_STALE_SECONDS = 15.0
    FALLBACK_AGE_SECONDS = 1.5
    # PineLink asks about 25 times a second in dictation mode.
    READY_POLL_SECONDS = 3.0
    NOTEBOOK_SECONDS = 5.0

    def __init__(self, store) -> None:
        self.store = store
        self._lock = threading.Lock()
        self.mode = "assistant"
        self.device_id = "Nabu_09f8a8"
        self.mode_updated_at = 0.0
        self.dictation_count = 0
        self.last_dictation_at: float | None = None
        # Time based: PineLink remembers the last number it saw, so counting
        # from zero again after a restart made it skip new dictations.
        self.cursor = int(time.time() * 1000)
        self.queue: deque[dict[str, Any]] = deque(maxlen=self.MAX_QUEUE)
        self.active_pc_hash: str | None = None
        self.active_pc_name: str | None = None
        self.active_pc_at: float = 0.0
        self.seen_pcs: dict[str, dict[str, Any]] = {}
        # What the speaker is doing right now, for the on-screen bubble.
        self.activity: dict[str, Any] = {"seq": 0, "phase": None, "at": 0.0}
        self._activity_turn = 0
        self._activity_done_turn = -1
        self._pause: dict[str, float] | None = None  # the speaker is silent since then, and how long that may last
        self._step_at = 0.0
        self._ran_out = False
        self._music = (None, 0.0)  # so far into a silence the computer plays music; true until
        self._takes = (0.0, 2.0, 1.0)
        # A triple press waiting for the active PC to open the notebook.
        self._notebook: dict[str, Any] | None = None
        self._notebook_seen: deque[str] = deque(maxlen=64)
        self._close_history_at = 0.0
        self.reminders = None  # reminders.Due, set by the API
        self.casual = None  # casual.Casual, set by the API
        self._page_until = 0.0  # the Notebook is taking dictation until then
        self._load_persisted_mode()

    def dictate_to_page(self, on: bool) -> None:
        """The Notebook takes what the speakers hear. It says so again every few seconds."""
        self._page_until = time.monotonic() + 12 if on else 0.0

    @property
    def page_listens(self) -> bool:
        return time.monotonic() < self._page_until

    def note_activity(self, phase: str, turn: int = 0, *, quiet: float = 0.0, silence: float = 2.5, ran_out: bool = False, at: float | None = None) -> dict[str, Any]:
        """Record a step of a dictation. A late step of a finished turn is ignored."""
        now = time.time()
        with self._lock:
            music = self._music[0] if now < self._music[1] else None
            if turn < self._activity_turn or turn <= self._activity_done_turn:
                return {"ok": True, "accepted": False, "music": music}
            if at is not None:  # a pause within the dictation: two of these can overtake each other on the way
                if turn == self._activity_turn and self.activity["phase"] == "listening" and at > self._step_at:
                    self._step_at = at
                    self._pause = {"since": min(now, at) - quiet, "silence": silence} if phase == "pause" else None
                    return {"ok": True, "accepted": True, "music": music}
                return {"ok": True, "accepted": False, "music": music}
            self._activity_turn, self._pause, self._ran_out = turn, None, ran_out
            if phase in ("empty", "failed"):
                self._activity_done_turn = turn
            # Time based, so numbers keep rising across a restart.
            self.activity = {"seq": max(self.activity["seq"] + 1, int(now * 1000)), "phase": phase, "at": now}
        return {"ok": True, "accepted": True, "music": music}

    def expect_music(self, after: float | None) -> None:
        """The computer will play music from so far into a silence on: the speaker hears it, and it must not pass for speech."""
        with self._lock:
            self._music = (after, time.time() + 60 if after is not None else 0.0)

    def takes(self) -> tuple[float, float]:
        """Seconds from the end of listening until the words are there, and of writing them down: the middle of the last ones."""
        now = time.time()
        if now - self._takes[0] > 60:
            value = (now, 2.0, 1.0)
            try:
                with self.store.connection() as db:
                    rows = [tuple(r) for r in db.execute(
                        "SELECT delivered_at-recording_stopped_at,asr_spark_ms/1000.0 FROM dictation_traces WHERE session_id LIKE 'nabu%' "
                        "AND delivered_at>recording_stopped_at AND asr_spark_ms>0 ORDER BY rowid DESC LIMIT 40")]
                if len(rows) >= 5:
                    value = (now, statistics.median(r[0] for r in rows), statistics.median(r[1] for r in rows))
            except Exception:
                pass
            self._takes = value
        return self._takes[1], self._takes[2]

    def request_notebook(self, source: str, gesture_id: str | None = None) -> dict[str, Any]:
        """Open the notebook on the active PC. The same gesture never opens it twice."""
        with self._lock:
            if gesture_id:
                if gesture_id in self._notebook_seen:
                    return {"ok": True, "accepted": False}
                self._notebook_seen.append(gesture_id)
            self._notebook = {"source": source, "at": time.time()}
            return {"ok": True, "accepted": True, "target_pc": self.active_pc_name}

    def first_time(self, gesture_id: str) -> bool:
        """Whether this gesture is new. Asking marks it as handled."""
        with self._lock:
            if gesture_id in self._notebook_seen:
                return False
            self._notebook_seen.append(gesture_id)
            return True

    def close_history(self) -> None:
        """A third press does something else: put away the History its first two opened."""
        with self._lock:
            self._close_history_at = time.time()

    def _claim_close_locked(self, now: float, is_primary: bool) -> bool:
        if not is_primary or now - self._close_history_at > self.NOTEBOOK_SECONDS:
            return False
        self._close_history_at = 0.0
        return True

    def _claim_notebook_locked(self, now: float, is_primary: bool, is_best: bool) -> dict[str, Any] | None:
        asked = self._notebook
        if asked is None:
            return None
        age = now - asked["at"]
        if age > self.NOTEBOOK_SECONDS:
            self._notebook = None  # nobody was there; opening it later would be a surprise
            return None
        if not (is_primary or (is_best and age >= self.FALLBACK_AGE_SECONDS)):
            return None
        self._notebook = None
        return {"source": asked["source"]}

    def _load_persisted_mode(self) -> None:
        try:
            with self.store.connection() as db:
                row = db.execute(
                    "SELECT value FROM library_metadata WHERE key='nabu_dictation_mode'"
                ).fetchone()
            if row and row["value"] in ("assistant", "dictation"):
                self.mode = str(row["value"])
        except Exception:
            pass

    def _persist_mode(self, mode: str) -> None:
        try:
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO library_metadata(key,value) VALUES('nabu_dictation_mode',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (mode,),
                )
                self.store.event(
                    db,
                    "nabu.mode_changed",
                    {"mode": mode, "device_id": self.device_id},
                )
        except Exception:
            pass

    def set_mode(self, mode: str, device_id: str | None = None) -> dict[str, Any]:
        clean_mode = "dictation" if str(mode or "").strip().lower() == "dictation" else "assistant"
        now = time.time()
        with self._lock:
            self.mode = clean_mode
            if device_id and isinstance(device_id, str) and device_id.strip():
                self.device_id = device_id.strip()[:64]
            self.mode_updated_at = now
        self._persist_mode(clean_mode)
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "mode": self.mode,
                "dictation_active": self.mode == "dictation",
                "device_id": self.device_id,
                "updated_at": self.mode_updated_at or None,
                "dictation_count": self.dictation_count,
                "last_dictation_at": self.last_dictation_at,
                "active_pc_name": self.active_pc_name,
                "active_pc_at": self.active_pc_at or None,
            }

    def note_active_pc(
        self,
        client_hash: str,
        client_name: str | None = None,
        idle_seconds: float | None = None,
        can_insert: bool | None = None,
    ) -> None:
        if not client_hash:
            return
        now = time.time()
        valid_idle = (
            float(idle_seconds)
            if isinstance(idle_seconds, (int, float))
            and not isinstance(idle_seconds, bool)
            and math.isfinite(idle_seconds)
            and idle_seconds >= 0
            else None
        )
        with self._lock:
            self._prune_pcs_locked(now)
            prev = self.seen_pcs.get(client_hash) or {}
            name = (client_name or prev.get("name") or "")[:80] or None
            self.seen_pcs[client_hash] = {
                "name": name,
                "last_seen": now,
                "idle_seconds": valid_idle,
                "can_insert": prev.get("can_insert") if can_insert is None else can_insert,
            }
            if valid_idle is not None and valid_idle <= 3.0:
                self.active_pc_hash = client_hash
                self.active_pc_name = name or self.active_pc_name
                self.active_pc_at = now
            elif self.active_pc_hash is None:
                self.active_pc_hash = client_hash
                self.active_pc_name = name
                self.active_pc_at = now
            elif self.active_pc_hash == client_hash and name:
                self.active_pc_name = name

    def _prune_pcs_locked(self, now: float) -> None:
        stale = [k for k, v in self.seen_pcs.items() if (now - float(v.get("last_seen") or 0.0)) > 60.0]
        for k in stale:
            self.seen_pcs.pop(k, None)

    def _best_pc_locked(self, now: float) -> str | None:
        fresh = [
            (k, v)
            for k, v in self.seen_pcs.items()
            if (now - float(v.get("last_seen") or 0.0)) <= self.PC_STALE_SECONDS
        ]
        if not fresh:
            return None
        # Prefer the PC with the lowest reported idle time; break ties by most recent poll.
        fresh.sort(
            key=lambda kv: (
                kv[1]["idle_seconds"] if kv[1].get("idle_seconds") is not None else 999999.0,
                -float(kv[1].get("last_seen") or 0.0),
            )
        )
        return fresh[0][0]

    LONGEST_WRITING = 75.0

    def step(self) -> dict[str, Any]:
        """What Nabu is doing. Once its words are on their way it is done, although the bubble is only told of the words."""
        takes, writing = self.takes()
        with self._lock:
            now = time.time()
            phase, age, pause = self.activity["phase"], now - self.activity["at"], self._pause
            if phase in ("listening", "transcribing") and self._activity_done_turn >= self._activity_turn:
                phase = "inserted"
            elif phase == "transcribing" and age > self.LONGEST_WRITING:
                phase = "failed"  # no words came, and none will
            elif phase != "listening":
                pause = None
            quiet = now - pause["since"] if pause and phase == "listening" else None
            return {"step": "pause" if quiet is not None else phase, "age": round(age, 2), "ran_out": self._ran_out,
                    "quiet": None if quiet is None else round(quiet, 2),
                    "left": None if quiet is None else round(max(0.0, pause["silence"] - quiet), 2),
                    "takes": round(takes, 2), "soon": round(max(0.0, writing + .15 - age), 2) if phase == "transcribing" else None}

    def not_ready(self) -> str | None:
        """What would keep words spoken right now from being typed, or None."""
        now = time.time()
        with self._lock:
            if self.mode != "dictation":
                return "mode"
            pc = self.seen_pcs.get(self.active_pc_hash or "")
            if pc is None or now - pc["last_seen"] > self.PC_STALE_SECONDS:
                pc = self.seen_pcs.get(self._best_pc_locked(now) or "")
            if pc is None or now - pc["last_seen"] > self.READY_POLL_SECONDS:
                return "pc"
            return "locked" if pc.get("can_insert") is False else None

    def ingest(
        self,
        text: str,
        *,
        source: str = "nabu",
        device_id: str = "Nabu_09f8a8",
        inject: bool = True,
        started_at: float | None = None,
        asr_ms: float | None = None,
        asr_model: str = "wyoming-whisper",
        dictation_id: str | None = None,
        command: bool = False,
    ) -> dict[str, Any]:
        cleaned = str(text or "").strip()
        if not cleaned:
            return {"ok": False, "skipped": True, "reason": "empty_text"}
        if len(cleaned) > 100000:
            cleaned = cleaned[:100000]
        cleaned = format_dialogue(cleaned)
        if not cleaned:  # only a sound, such as "*sad music*"
            return {"ok": False, "skipped": True, "reason": "empty_text"}
        if hasattr(self.store, "apply_saved_vocabulary"):
            cleaned = self.store.apply_saved_vocabulary(cleaned)
        clean_source = source if source in ("nabu", "live_link", "quick_clipboard") else "nabu"
        clean_dev = (str(device_id or "Nabu_09f8a8").strip()[:64]) or "Nabu_09f8a8"
        now = time.time()
        start_ts = (
            float(started_at)
            if isinstance(started_at, (int, float)) and math.isfinite(started_at) and started_at > 0
            else now
        )
        capture_id = f"{clean_source}_{dictation_id or uuid.uuid4().hex[:12]}"
        if dictation_id and self.store.get_history(f"capture:{capture_id}"):
            # Its first confirmation was lost on the way back; never insert twice.
            return {"ok": True, "duplicate": True, "history_id": f"capture:{capture_id}", "session_id": capture_id}
        history_entry = self.store.save_capture(
            capture_id,
            clean_source,
            [(capture_id, cleaned)],
            complete=True,
            started_at=start_ts,
        )
        history_id = history_entry["id"] if isinstance(history_entry, dict) else f"capture:{capture_id}"
        asr_dur_s = (float(asr_ms) / 1000.0) if isinstance(asr_ms, (int, float)) and asr_ms >= 0 else None
        asr_start = (now - asr_dur_s) if asr_dur_s is not None else start_ts
        if hasattr(self.store, "trace_upsert"):
            self.store.trace_upsert(
                capture_id,
                recording_id=None,
                device_id=clean_dev,
                recording_started_at=start_ts,
                recording_stopped_at=asr_start,
                sync_queued_at=asr_start,
                sync_started_at=asr_start,
                sync_completed_at=asr_start,
                import_completed_at=asr_start,
                asr_queued_at=asr_start,
                asr_started_at=asr_start,
                asr_completed_at=now,
                asr_winner=str(asr_model or "wyoming-whisper")[:64],
                asr_spark_ms=round(float(asr_ms), 1) if asr_dur_s is not None else None,
                asr_chars=len(cleaned),
                transcript_preview=cleaned[:140],
                final_emitted_at=now,
                status="delivering" if inject and not command else "delivered",
            )

        with self._lock:
            self.dictation_count += 1
            self._activity_done_turn = self._activity_turn
            self.last_dictation_at = now
            if self.store.page_dictation.delivered(history_id):
                inject = False
                self.activity = {"seq": max(self.activity["seq"] + 1, int(now * 1000)), "phase": "inserted", "at": now}
            elif command:  # Spark carries it out; the bubble says so instead of "inserted"
                inject = False
                self.activity = {"seq": max(self.activity["seq"] + 1, int(now * 1000)), "phase": "command", "at": now}
            elif inject and not self.page_listens and self.casual and self.casual.take(f"capture:{capture_id}", cleaned):
                inject = False
                self.activity = {"seq": max(self.activity["seq"] + 1, int(now * 1000)), "phase": "casual", "at": now}
            elif inject and self.page_listens:  # the page puts the words in; typing them too would double them
                inject = False
                self.activity = {"seq": max(self.activity["seq"] + 1, int(now * 1000)), "phase": "inserted", "at": now}
            item_id = None
            target_pc = self.active_pc_name
            if inject:
                self.cursor += 1
                item_id = self.cursor
                self.queue.append(
                    {
                        "id": item_id,
                        "capture_id": capture_id,
                        "history_id": history_id,
                        "session_id": capture_id,
                        "source": clean_source,
                        "device_id": clean_dev,
                        "text": cleaned,
                        "created_at": now,
                        "expires_at": now + self.TTL_SECONDS,
                        "claimed_by": None,
                    }
                )
        return {
            "ok": True,
            "id": item_id,
            "capture_id": capture_id,
            "history_id": history_id,
            "session_id": capture_id,
            "source": clean_source,
            "device_id": clean_dev,
            "text": cleaned,
            "inject": bool(inject),
            "target_pc": target_pc,
        }

    def poll(
        self,
        client_hash: str,
        *,
        client_name: str | None = None,
        idle_seconds: float | None = None,
        after: int = 0,
        can_insert: bool | None = None,
        reminders: bool = False,
    ) -> dict[str, Any]:
        now = time.time()
        after_id = max(0, int(after or 0))
        self.note_active_pc(client_hash, client_name=client_name, idle_seconds=idle_seconds, can_insert=can_insert)
        claimed: list[dict[str, Any]] = []
        with self._lock:
            self._prune_pcs_locked(now)
            # Determine if this PC is the primary active PC right now
            active_alive = (
                self.active_pc_hash is not None
                and self.active_pc_hash in self.seen_pcs
                and (now - float(self.seen_pcs[self.active_pc_hash].get("last_seen") or 0.0)) <= self.PC_STALE_SECONDS
            )
            best_pc = self._best_pc_locked(now)
            is_primary = (
                self.active_pc_hash == client_hash
                or (not active_alive and (best_pc is None or best_pc == client_hash))
            )
            for item in self.queue:
                if item["id"] <= after_id:
                    continue
                if item["claimed_by"] is not None:
                    continue
                if now > item["expires_at"]:
                    continue
                age = now - item["created_at"]
                can_claim = is_primary or (
                    age >= self.FALLBACK_AGE_SECONDS and (best_pc is None or best_pc == client_hash)
                )
                if not can_claim:
                    continue
                item["claimed_by"] = client_hash
                claimed.append(
                    {
                        "id": item["id"],
                        "capture_id": item["capture_id"],
                        "history_id": item["history_id"],
                        "session_id": item["session_id"],
                        "source": item["source"],
                        "device_id": item["device_id"],
                        "text": item["text"],
                        "created_at": item["created_at"],
                    }
                )
            return {
                "ok": True,
                "nabu_mode": self.mode,
                "dictation_active": self.mode == "dictation",
                "active_pc": is_primary,
                "active_pc_name": self.active_pc_name,
                "next_cursor": self.cursor,
                "server_time": now,
                "items": claimed,
                "notebook": self._claim_notebook_locked(now, is_primary, best_pc == client_hash),
                "close_history": self._claim_close_locked(now, is_primary),
                "reminders": self.reminders.claim(idle_seconds) if reminders and is_primary and self.reminders else [],
                # Only the PC that will receive the words shows the bubble.
                "activity": {**self.activity, "age": round(now - self.activity["at"], 2)} if is_primary else None,
            }
