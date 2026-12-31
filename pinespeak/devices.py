"""The notebook's status bar: what each device is doing, its log, and a rolling record of everything PineSpeak does.

Nothing here opens a connection to Nabu or PineVoice: a second caller can end a conversation. Home Assistant holds
their connections, so Spark's own connection table says whether they are there."""
import asyncio
import json
import logging
import re
import subprocess
import time
import uuid
from collections import deque
from pathlib import Path

import httpx

from .commands import CommandError

KEEP_LINES = 2000
_POLLING = re.compile(r'HTTP/1\.[01]"? (?:2\d\d|304)\b|"HTTP/1\.[01] (?:2\d\d|304) |Processing request of type')
_SECRET = re.compile(r"(?i)(bearer\s+|(?:api[_-]?key|key|token|password|passwd|secret|psk)[\"']?\s*[=:]\s*[\"']?)[^\s\"'&,;]{4,}")
UNITS = {"pendant": ("respeaker",), "pinebox": ("pinebox-lifeboat", "pinebox-host-courier", "voice-director"),
         "pinecam": ("pinecam-feed", "pinecam-tablet-wifi", "pinelink"), "gbox": ("gbox",), "speech": ("whisper",)}
NAMES = {"pendant": "Pendant", "nabu": "Nabu", "pinevoice": "PineVoice", "pinebox": "Pine Box", "pinecam": "PineCam",
         "gbox": "gBox", "speech": "Speech recognition"}


def tidy(text):
    return _SECRET.sub(r"\1***", str(text))[:600]


class Ring(logging.Handler):
    """The service's own log lines, without the constant polling."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.lines, self.count, self.boot = deque(maxlen=KEEP_LINES), 0, uuid.uuid4().hex[:8]

    def emit(self, record):
        try:
            text = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                text += f" ({type(record.exc_info[1]).__name__}: {record.exc_info[1]})"
            if record.name in ("uvicorn.access", "httpx") or _POLLING.search(text):
                return
            self.count += 1
            self.lines.append((self.count, record.created, record.levelno >= logging.WARNING, tidy(text)))
        except Exception:
            self.handleError(record)


ring = Ring()


def listen():
    for name in ("", "uvicorn.error"):
        log = logging.getLogger(name)
        if ring not in log.handlers:
            log.addHandler(ring)


_JOBS = {"sync": "Recording from the pendant", "discover": "Check for new recordings", "transcribe": "Transcription", "offload": "Pendant clean-up"}
_STATES = {"queued": "queued", "synchronizing": "started", "preprocessing": "preparing the audio", "transcribing": "turning speech into words", "completed": "finished",
           "awaiting_retry": "will be tried again", "waiting_for_device": "waiting for the pendant", "resumed": "resumed", "failed": "failed",
           "cancelled": "cancelled", "recovered": "picked up after a restart"}
_EVENTS = {"device.connected": "Pendant connected", "device.disconnected": "Pendant disconnected", "device.session_deleted": "Recording removed from the pendant; Spark's copy stays",
           "device.delete_unconfirmed": "The pendant did not confirm a removal", "recording.available": "New recording saved on Spark",
           "recording.changed": "A recording changed", "recording.deleted": "Recording deleted for good", "capture.deleted": "Dictation deleted",
           "recording.trashed": "Recording moved to Trash", "recording.restored": "Recording restored", "entry.updated": "Words edited",
           "transcript.imported": "Words imported"}


def describe(db, name, data):
    """One readable line for an event: (device, text, went wrong), or None when it says nothing new."""
    bad = name.endswith((".failed", ".delete_unconfirmed")) or bool(data.get("error"))
    if name.startswith("job."):
        row = db.execute("SELECT kind FROM jobs WHERE id=?", (data.get("job_id"),)).fetchone()
        kind = row["kind"] if row else data.get("kind")
        text = _JOBS.get(kind, "Work") + " " + _STATES.get(name[4:], name[4:].replace("_", " "))
        return ("speech" if kind == "transcribe" else "pendant", text + (": " + tidy(data["error"]) if data.get("error") else ""), bad)
    if name == "recording.verification":
        return ("pendant", "Recording failed its check: " + tidy(data["error"]), True) if data.get("error") else None
    pid = "recording:" + str(data.get("entry_id") or data.get("recording_id")) if name.startswith("transcription") else \
        "capture:" + str(data.get("capture_id") or data.get("history_id") or data.get("id")).removeprefix("capture:") if name == "capture.history_saved" else None
    if pid:
        row = db.execute("SELECT text,source FROM prompts WHERE id=?", (pid,)).fetchone()
        said = " ".join((row["text"] if row else "").split())
        source = row["source"] if row else ""
        return ("nabu" if "nabu" in source else "pendant" if pid[0] == "r" or source == "watch" else "app", "Heard" + (': "' + said[:90] + ("\u2026" if len(said) > 90 else "") + '"' if said else " something"), False)
    if name == "nabu.mode_changed":
        return "nabu", "Dictation mode " + ("on" if data.get("mode") == "dictation" else "off"), False
    if name == "command.finished":
        return ("gbox" if data.get("target") == "gbox" else "pinebox" if data.get("target") in ("pinebox", "radio", "repair") else "app",
                f"Command \"{data.get('command')}\" {data.get('state')}" + (f": {data['why']}" if data.get("why") else ""), data.get("state") == "failed")
    return ("pendant" if name.startswith(("device.", "recording.")) else "app", _EVENTS.get(name, name.replace(".", " ").replace("_", " ").capitalize()), bad)


def activity(store, cursor="", limit=300, device=None):
    """What happened after the cursor, oldest first. An empty or outdated cursor gives the last `limit` lines."""
    match = re.fullmatch(r"(\d+)\.([0-9a-f]{8})\.(\d+)", cursor or "")
    event, boot, line = (int(match[1]), match[2], int(match[3])) if match else (0, "", 0)
    if boot != ring.boot:
        line = 0
    out = []
    with store.connection() as db:
        rows = db.execute("SELECT id,event,payload,created_at FROM events WHERE id>? ORDER BY id DESC LIMIT ?", (event, limit if device is None else limit * 6)).fetchall()
        for row in reversed(rows):
            try:
                told = describe(db, row["event"], json.loads(row["payload"]))
            except (ValueError, TypeError, AttributeError):
                told = None
            if told and device in (None, told[0]):
                out.append({"at": row["created_at"], "from": told[0], "text": told[1], "bad": told[2]})
        last = db.execute("SELECT coalesce(max(id),0) FROM events").fetchone()[0]
    count = ring.count
    if device is None:
        out += [{"at": at, "from": "spark", "text": text, "bad": bad} for n, at, bad, text in list(ring.lines) if line < n <= count]
    out.sort(key=lambda i: i["at"])
    return {"items": out[-limit:], "cursor": f"{max(last, event)}.{ring.boot}.{count}"}


RUNNING = ("synchronizing", "preprocessing", "transcribing")


def syncing(store, now=None):
    """The recordings now being fetched and written down, or the latest ones that were, as one batch.

    Coming home with several recordings makes a copy job for each and then a transcription for each.
    Jobs that wait for the pendant to come back in range are not going on.
    """
    now = now or time.time()
    with store.connection() as db:
        jobs = db.execute("""SELECT j.kind,j.state,j.created_at,j.updated_at,j.available_at,j.recording_id,coalesce(j.session_id,r.session_id,j.id) AS one
            FROM jobs j LEFT JOIN recordings r ON r.id=j.recording_id
            WHERE j.updated_at>? OR j.state NOT IN ('completed','failed','cancelled') ORDER BY j.created_at""", (now - 43200,)).fetchall()
        looking, waiting, each = False, 0, {}
        for j in jobs:
            going = j["state"] in RUNNING or j["state"] in ("queued", "awaiting_retry") and j["available_at"] <= now + 60
            if j["kind"] == "discover":
                looking = looking or going
                continue
            if j["state"] == "waiting_for_device":
                waiting += 1
            if j["state"] == "cancelled" or not going and j["state"] not in ("completed", "failed"):
                continue
            end = now if going else j["updated_at"]
            one = each.setdefault(j["one"], {"start": j["created_at"], "end": end, "stage": "", "recording": None})
            one["end"] = max(one["end"], end)
            one["start"] = max(min(one["start"], j["created_at"]), one["end"] - 1800)  # it may have waited all day
            one["recording"] = j["recording_id"] or one["recording"]
            one["stage"] = ("writing" if j["kind"] == "transcribe" else "copying") if going else "failed" if j["state"] == "failed" else "done"
        batch = []
        for one in sorted(each.values(), key=lambda o: -o["end"]):
            if batch and one["end"] < min(o["start"] for o in batch) - 20:
                break
            batch.append(one)
        count = lambda stage: sum(o["stage"] == stage for o in batch)
        going = count("copying") + count("writing")
        found = [o["recording"] for o in batch if o["stage"] == "done" and o["recording"]]
        pages = [r["id"] for r in db.execute("SELECT id FROM prompts WHERE removed_at IS NULL AND id IN (" + ",".join("?" * len(found)) + ") ORDER BY spoken_at,seq",
                                             ["recording:" + r for r in found])]
    return {"stage": "copying" if count("copying") else "writing" if going else "looking" if looking else "done" if batch else "", "total": len(batch), "done": count("done"),
            "failed": count("failed"), "waiting": waiting, "pages": pages, "batch": str(min((o["start"] for o in batch), default="")),
            "ago": round(now - max(o["end"] for o in batch), 1) if batch else None}


def held_open(host, port, table=Path("/proc/net/tcp")):
    """Whether a program on this computer has an open connection to host:port. None when that cannot be read."""
    want = "".join(f"{int(p):02X}" for p in reversed(host.split("."))) + f":{port:04X}"
    try:
        rows = table.read_text().splitlines()[1:]
    except OSError:
        return None
    return any(r.split()[2] == want and r.split()[3] == "01" for r in rows)


def _ago(at):
    s = max(0, time.time() - at)
    return "just now" if s < 60 else f"{int(s // 60)} min ago" if s < 3600 else f"{int(s // 3600)} h ago" if s < 172800 else f"{int(s // 86400)} days ago"


class Devices:
    def __init__(self, store, worker, nabu, center, config):
        self.store, self.worker, self.nabu, self.center, self.config = store, worker, nabu, center, config
        self._seen, self._at, self._lock, self._restart = None, 0.0, asyncio.Lock(), None

    async def list(self, fresh=False):
        async with self._lock:
            if self._seen is None or fresh or time.monotonic() - self._at > 5:
                async with httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
                    checks = [self._pendant(client), self._voice(client), self._pinebox(client), self._pinecam(client), self._gbox(client), self._speech()]
                    found = await asyncio.gather(*checks, return_exceptions=True)
                out = []
                for ids, got in zip((("pendant",), ("nabu", "pinevoice"), ("pinebox",), ("pinecam",), ("gbox",), ("speech",)), found):
                    out += [self._item(i, "unknown", "Could not be checked") for i in ids] if isinstance(got, BaseException) else got
                self._seen, self._at = out, time.monotonic()
            return self._seen

    @staticmethod
    def _item(did, state, summary, facts=(), actions=()):
        """state: on, busy, part (works partly), off or unknown."""
        return {"id": did, "name": NAMES[did], "state": state, "summary": summary, "facts": [[k, str(v)] for k, v in facts if v not in (None, "")],
                "actions": [{"id": "check", "name": "Check now"}, *actions]}

    async def _pendant(self, client):
        now = self.worker.presence()
        more = {}
        if now["connected"]:
            try:
                more = (await client.get(self.config.clip_url + "/api/status")).json().get("data") or {}
            except (httpx.HTTPError, ValueError, AttributeError):
                pass
        doing = str(more.get("state") or "").capitalize()
        auto = now["automation"]
        waiting = sum((auto.get("pending") or {}).values()) if isinstance(auto, dict) else 0
        summary = "Connected" if now["connected"] else "Looking for it" if now["checking"] else "Not connected"
        battery = more.get("battery")
        return [self._item("pendant", "on" if now["connected"] else "busy" if now["checking"] else "off",
                           summary + (f", battery {battery}%" if battery is not None else ""),
                           [("Doing", doing), ("Battery", f"{battery}%" + (", charging" if more.get("charging") else "") if battery is not None else None),
                            ("Free space", f"{more['free_space']} MB" if more.get("free_space") is not None else None),
                            ("Recordings waiting", waiting or None), ("Last seen", _ago(now["last_seen"]) if now["last_seen"] else "not since PineSpeak started"),
                            ("Last problem", tidy(now["error"]) if now["error"] and not now["connected"] else None)],
                           [{"id": "reconnect", "name": "Reconnect"}, {"id": "sync", "name": "Fetch new recordings"}])]

    async def _voice(self, client):
        try:
            assistant = (await client.get("http://127.0.0.1:8123/manifest.json")).status_code < 500
        except httpx.HTTPError:
            assistant = False
        restart = [{"id": "reconnect", "name": "Reconnect", "confirm": "This restarts Home Assistant, which holds the connection. Nabu, PineVoice and everything else in Home Assistant stop answering for about a minute."}] if self._lifeboat() else []
        mode, out = self.nabu.status(), []
        for did in ("nabu", "pinevoice"):
            host, port = self.config.voice_devices[did]
            there = held_open(host, port) if assistant else False
            state = "unknown" if there is None else "on" if there else "off"
            summary = {"on": "Connected", "off": "Not connected" if assistant else "Home Assistant is not running", "unknown": "Could not be checked"}[state]
            facts, actions = [("Address", host), ("Home Assistant", "Running" if assistant else "Not running")], list(restart)
            if did == "nabu":
                on = mode["mode"] == "dictation"
                summary += ", dictation on" if on and state == "on" else ""
                facts += [("Double press", "Types on your PC" if on else "Talks to the assistant"), ("Types on", mode["active_pc_name"]),
                          ("Last dictation", _ago(mode["last_dictation_at"]) if mode["last_dictation_at"] else None)]
                actions.insert(0, {"id": "assistant", "name": "Turn dictation off"} if on else {"id": "dictation", "name": "Turn dictation on"})
            out.append(self._item(did, state, summary, facts, actions))
        return out

    def _lifeboat(self):
        target = self.center.targets().get("pinebox") or {}
        return target if target.get("lifeboat_url") and target.get("token_file") else None

    async def _pinebox(self, client):
        url = (self.center.targets().get("pinebox") or {}).get("url") or self.config.pinebox_url
        boat, parts = self._lifeboat(), {}
        try:
            up = (await client.get(url.rstrip("/") + "/healthz")).status_code == 200
        except httpx.HTTPError:
            up = False
        if boat:
            try:
                parts = (await client.get(boat["lifeboat_url"].rstrip("/") + "/status")).json()
            except (httpx.HTTPError, ValueError):
                pass
        down = [k for k, v in (parts.get("ports") or {}).items() if not v]
        return [self._item("pinebox", "off" if not up else "part" if down else "on", "Not answering" if not up else "Running, without " + ", ".join(down) if down else "Running",
                           [("Station", "Answering" if up else "Not answering"), ("Recovery helper", ("Ready" if parts else "Not answering") if boat else None),
                            ("Not running", ", ".join(down)), ("Free memory", f"{parts['mem_avail_gb']} GB" if parts.get("mem_avail_gb") is not None else None)],
                           [{"id": "reconnect", "name": "Restart the station", "confirm": "This restarts the Pine Box station program. The broadcast stops until it is back."}] if boat else [])]

    async def _pinecam(self, client):
        try:
            feed = (await client.get(self.config.pinecam_url + "/health")).status_code == 200
        except httpx.HTTPError:
            feed = False
        seen = link = None
        folder = Path(self.config.pinecam_status_dir)
        try:
            seen = float(json.loads((folder / "pinelink_battery.json").read_text())["live_seen_at"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            link = json.loads((folder / "pinelink_relay.json").read_text())["link"].get("why")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        live = seen is not None and time.time() - seen < 45
        state = "on" if feed and live else "part" if live else "unknown" if seen is None and feed else "off"
        return [self._item("pinecam", state, {"on": "Live", "part": "Camera is live, its feed is not running", "unknown": "Feed running; camera not known", "off": "No picture"}[state],
                           [("Last picture", _ago(seen) if seen else None), ("Feed", "Running" if feed else "Not running"), ("Radio link", tidy(link) if link else None),
                            ("Reconnecting", "It keeps trying by itself" if state == "off" else None)])]

    async def _gbox(self, client):
        target = self.center.targets().get("gbox")
        if not target:
            return [self._item("gbox", "unknown", "Not set up on Spark")]
        try:
            await client.get(re.match(r"https?://[^/]+", target["url"])[0] + "/health")  # any answer will do; no key is sent
            up = True
        except httpx.HTTPError:
            up = False
        return [self._item("gbox", "on" if up else "off", "Running" if up else "Not answering")]

    async def _speech(self):
        try:
            health = await asyncio.wait_for(self.worker.whisper.health(), 2.5)
            up = health.get("status") == "ok"
        except Exception:
            up = False
        return [self._item("speech", "on" if up else "off", "Ready" if up else "Not answering", [("Model", self.config.model), ("Runs on", "Spark")])]

    async def act(self, did, action):
        """Do one of the things `list` offered. Returns what to tell the person."""
        offered = next((i["actions"] for i in await self.list() if i["id"] == did), None)
        if offered is None or action not in {a["id"] for a in offered}:
            raise KeyError(did)
        said = "Checked"
        if did == "pendant":
            self.worker.next_presence = 0
            self.worker.wake_device()
            said = "Looking for the pendant"
            if action == "sync":
                self.store.enqueue("discover", "discover:" + uuid.uuid4().hex, payload={"recent_only": True}, priority=10)
                said = "Fetching new recordings"
        elif action in ("dictation", "assistant"):
            self.nabu.set_mode(action)
            said = "Dictation is " + ("on" if action == "dictation" else "off")
        elif action == "reconnect":
            name = "spark-agent" if did == "pinebox" else "homeassistant"
            boat = self._lifeboat()
            key = self.center._headers(boat)["Authorization"].removeprefix("Bearer ")
            if self._restart and not self._restart.done():
                raise CommandError("A restart is already under way")
            self._restart = asyncio.create_task(self._restarting(boat["lifeboat_url"].rstrip("/") + "/restart/" + name, key, NAMES[did]))
            said = ("Pine Box" if did == "pinebox" else "Home Assistant") + " is restarting"
        if action != "check":
            logging.getLogger("pinespeak.devices").info("%s: %s", NAMES[did], said)
        await self.list(fresh=True)
        return said

    async def _restarting(self, url, key, name):
        log = logging.getLogger("pinespeak.devices")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=4), trust_env=False) as client:
                answer = await client.post(url, headers={"X-Lifeboat-Key": key})
            if answer.is_error:
                log.warning("%s: the recovery helper refused to restart it (HTTP %s)", name, answer.status_code)
            else:
                log.info("%s: restarted", name)
        except httpx.HTTPError as exc:
            log.warning("%s: no answer about the restart (%s)", name, type(exc).__name__)

    def log(self, did, lines=300):
        """What this device did, from PineSpeak's record and from the programs that look after it."""
        if did not in NAMES:
            raise KeyError(did)
        out = activity(self.store, limit=lines, device=did)["items"]
        note = None
        if did in UNITS:
            command = ["journalctl", "--no-pager", "-q", "-o", "json", "--output-fields=MESSAGE,PRIORITY,_SYSTEMD_UNIT,UNIT", "-n", str(min(6000, lines * 12))]
            for unit in UNITS[did]:
                command += ["-u", unit + ".service"]
            try:
                raw = subprocess.run(command, capture_output=True, timeout=8).stdout.decode("utf-8", "replace")
            except (OSError, subprocess.SubprocessError):
                raw, note = "", "The program's own log could not be read"
            for row in raw.splitlines():
                try:
                    row = json.loads(row)
                    text = row["MESSAGE"]
                    text = bytes(text).decode("utf-8", "replace") if isinstance(text, list) else str(text)
                    if text.strip() and not _POLLING.search(text):
                        out.append({"at": int(row["__REALTIME_TIMESTAMP"]) / 1e6, "from": (row.get("_SYSTEMD_UNIT") if row.get("_SYSTEMD_UNIT") != "init.scope" else row.get("UNIT") or "").removesuffix(".service"),
                                    "text": tidy(re.sub(r"\x1b\[[0-9;]*m", "", text)), "bad": int(row.get("PRIORITY", 6)) <= 4})
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
        out.sort(key=lambda i: i["at"])
        return {"items": out[-lines:], "note": note}
