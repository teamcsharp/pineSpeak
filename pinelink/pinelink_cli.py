"""PineLink CLI — Communicate with the local PineLink Windows service from any terminal or app."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("PINELINK_URL", "http://127.0.0.1:8189").rstrip("/")


def call(method: str, path: str, body: dict | None = None, timeout: float = 15.0) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"ok": False, "error": raw or str(exc)}
    except Exception as exc:
        return 0, {"ok": False, "error": f"PineLink service unreachable at {BASE_URL}: {exc}"}


# -- F5: everything is fetched and made again ---------------------------------
# The parts as Spark hands them out. The installed copy has them all in one folder.
PARTS = ("pinelink/pinelink_service.py", "pinelink/pinelink_cli.py", "pinelink/pinelink.cmd", "pinelink/local_ble.py", "pinelink/library_backup.py",
         "pinelink/blender_assets.py", "pinelink/profiler.html", "pinelink/PineLinkTray.cs", "pinelink/install-pinelink.ps1", "pinelink/pinespeak-window.cjs", "pinelink/pinespeak-window-preload.cjs", "pinelink/pinespeak-clipboard.cjs",
         "pinelink/pinespeak-widget-preload.cjs", "pinelink/pinespeak-widget.html", "pinelink/pinespeak-voice.html", "pinelink/pinespeak-menu.html",
         "pinespeak-local-asr.py", "pinespeak-live-input.cs")
NEEDED = ("pinelink/pinelink_service.py", "pinelink/pinelink_cli.py", "pinelink/install-pinelink.ps1", "pinelink/PineLinkTray.cs",
          "pinelink/pinespeak-window.cjs", "pinelink/pinespeak-window-preload.cjs", "pinelink/pinespeak-clipboard.cjs",
          "pinelink/pinespeak-widget-preload.cjs", "pinelink/pinespeak-widget.html", "pinespeak-local-asr.py", "pinespeak-live-input.cs")
# Its own installer knows how to restore the previous version. Do not require
# files that first appeared in the new version when deciding whether to try it.
RESTORE_NEEDED = ("pinelink/pinelink_service.py", "pinelink/pinelink_cli.py", "pinelink/install-pinelink.ps1",
                  "pinespeak-local-asr.py", "pinespeak-live-input.cs")


def dictating(doing: dict) -> bool:
    """Is somebody speaking, or are the words still on their way? A Nabu does not always say that it ended."""
    return ((doing.get("pendant") or {}).get("step") in ("listening", "pause", "transcribing")
            or (doing.get("nabu") or {}).get("step") in ("listening", "pause", "transcribing") and (doing["nabu"].get("age") or 0) < 75)


def handed_out(ask=call) -> dict[str, bytes]:
    """The parts straight from Spark."""
    code, got = ask("GET", "/notebook/api/notebook/parts?whole=true", None, 20.0)
    try:
        return {n: base64.b64decode(d) for n, d in got["data"].items() if n in PARTS} if code == 200 else {}
    except (KeyError, ValueError, AttributeError):
        return {}


def data_dir() -> Path:
    return Path(os.environ.get("PINELINK_DATA_DIR") or Path(os.environ.get("APPDATA") or Path.home()) / "PineLink")


class Rebuild:
    """Spark first, then this computer. PineLink is replaced on the way, so what happens is kept in a file for it to show."""

    def __init__(self, key: str, home: Path, installed: Path, sources: list[Path], ask=call, wait=time.sleep):
        self.home, self.installed, self.sources, self.ask, self.wait = home, installed, sources, ask, wait
        self.state = {"id": key, "at": time.time(), "lines": [], "done": False, "ok": False}

    def keep(self) -> None:
        self.state["at"] = time.time()
        new = self.home / "rebuild.new"
        for _ in range(20):  # PineLink may be reading it
            try:
                new.write_text(json.dumps(self.state), "utf-8")
                new.replace(self.home / "rebuild.json")
                return
            except OSError:
                time.sleep(0.05)

    def say(self, text: str, kind: str = "") -> None:
        self.state["lines"].append({"text": text, "kind": kind})
        self.keep()

    def spark(self) -> None:
        code, asked = self.ask("POST", "/notebook/api/notebook/rebuild", {})
        if code != 200:
            return self.say("Spark cannot renew itself yet: " + ("it needs the newest version once" if code in (404, 405) else "it did not answer"), "warn")
        self.say("Asked Spark to renew itself")
        shown, until = 0, time.monotonic() + 110
        while time.monotonic() < until:
            code, now = self.ask("GET", "/notebook/api/notebook/rebuild?id=" + asked["id"], None, 5.0)
            if code == 200:
                for line in now["lines"][shown:]:
                    self.say(line["text"], line["kind"])
                shown = max(shown, len(now["lines"]))
                if now["done"]:
                    return
            self.keep()  # still at it
            self.wait(0.5)
        self.say("Spark did not say that it finished", "warn")

    @staticmethod
    def read(folder: Path, flat: bool = False) -> dict[str, bytes]:
        parts = {}
        for name in PARTS:
            try:
                parts[name] = (folder / (Path(name).name if flat else name)).read_bytes()
            except OSError:
                pass
        return parts

    def newest(self) -> tuple[dict[str, bytes], bool]:
        for folder in self.sources:
            read = folder if callable(folder) else lambda: self.read(folder)
            parts = read()
            if not all(parts.get(n) for n in NEEDED):
                continue
            self.wait(0.8)  # Spark may be writing them right now
            try:
                compile(parts["pinelink/pinelink_service.py"], "pinelink_service.py", "exec")
                compile(parts["pinelink/pinelink_cli.py"], "pinelink_cli.py", "exec")
            except (SyntaxError, ValueError):
                continue
            if read() == parts:
                return parts, True
        return self.read(self.installed, True), False

    def stage(self, name: str, parts: dict[str, bytes]) -> Path:
        folder = self.home / "rebuild" / name
        shutil.rmtree(folder, ignore_errors=True)
        for part, data in parts.items():
            path = folder / part
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return folder / "pinelink" / "install-pinelink.ps1"

    def quiet(self, seconds: float = 900) -> bool:
        """Replacing PineLink takes it away for a moment, and the end of a dictation would be lost with it."""
        told, until = False, time.monotonic() + seconds
        while time.monotonic() < until:
            code, now = self.ask("GET", "/notebook/api/notebook/casual", None, 5.0)
            if code != 200 or not dictating(now.get("doing") or {}):
                return True
            if not told:
                self.say("Waiting until you finish speaking")
                told = True
            self.keep()
            self.wait(0.5)
        self.say("You are still dictating, so PineLink was left as it is. Press F5 again after that", "warn")
        return False

    def install(self, script: Path) -> bool:
        more = ["-Rebuild"] if b"$Rebuild" in script.read_bytes() else []
        try:
            done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), *more],
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=300, creationflags=0x08000000 if os.name == "nt" else 0)
            (self.home / "rebuild" / f"install-{script.parents[1].name}.log").write_bytes(done.stdout + done.stderr)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0 and self.answers("/health", 45)

    def answers(self, path: str, seconds: float) -> bool:
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if self.ask("GET", path, None, 5.0)[0] == 200:
                return True
            self.wait(0.4)
        return False

    def computer(self) -> bool:
        parts, fetched = self.newest()
        if not all(parts.get(n) for n in NEEDED):
            self.say("This computer does not have all parts, so PineLink was left as it is", "bad")
            return False
        before = self.read(self.installed, True)
        changed = sum(before.get(n) != d for n, d in parts.items())
        self.say(f"This computer fetched {len(parts)} parts from Spark, " + ("all as before" if not changed else "1 of them new" if changed == 1 else f"{changed} of them new")
                 if fetched else "Spark's folder cannot be reached, so this computer uses the parts it has", "good" if fetched and changed else "" if fetched else "warn")
        back = self.stage("previous", before)
        script = self.stage("next", parts)
        if not self.quiet():
            return False
        self.say("Building PineLink, the icon by the clock, the window and the widget")
        if self.install(script):
            self.say("PineLink was replaced and is running", "good")
            return True
        self.say("The new PineLink did not start", "bad")
        if all(before.get(n) for n in RESTORE_NEEDED) and self.install(back):
            self.say("The one from before was put back", "warn")
        return False

    def run(self) -> bool:
        self.keep()
        try:
            self.spark()
            self.state["ok"] = self.computer()
            if not self.answers("/notebook/api/notebook/days", 40):
                self.state["ok"] = False
                self.say("Spark is not answering yet", "bad")
        except Exception as exc:  # whatever happens, the window has to be told that it is over
            self.say(f"The rebuild stopped: {exc}", "bad")
        self.state["done"] = True
        self.keep()
        return self.state["ok"]


def share_dir() -> Path:
    return Path(os.environ.get("PINE_AGENT_ROOT") or r"\\10.89.1.246\ehm_eckx\pinevoice-stack\spark-agent") / "desktop"


class Waiting:
    """Whether Spark hands out other parts than the ones installed here. A part is read again only after it changed."""

    def __init__(self, installed: Path, share: Path, ask=None):
        self.ask = ask or (lambda: (404, {}))  # Spark's own sums of the parts; an older Spark has none
        self.installed, self.share, self.seen, self.last, self.sound = installed, share, {}, (), {}

    def _other(self, name: str) -> bool:
        new, old = self.share / name, self.installed / Path(name).name
        a = new.stat()
        b = old.stat() if old.is_file() else None
        mark = (a.st_mtime_ns, a.st_size, b and b.st_mtime_ns, b and b.st_size)
        if self.seen.get(name, (None,))[0] != mark:
            self.seen[name] = mark, b is None or a.st_size != b.st_size or new.read_bytes() != old.read_bytes()
        return self.seen[name][1]

    def _whole(self) -> bool:
        """The rebuild leaves parts alone that cannot run, so they are not an update either."""
        for name in ("pinelink/pinelink_service.py", "pinelink/pinelink_cli.py"):
            mark = self.seen[name][0]
            if self.sound.get(name, (None,))[0] != mark:
                try:
                    compile((self.share / name).read_bytes(), name, "exec")
                    good = True
                except (SyntaxError, ValueError):
                    good = False
                self.sound[name] = mark, good
            if not self.sound[name][1]:
                return False
        return True

    def look(self) -> int:
        """How many parts are new. They count once two looks in a row agree, as Spark may be writing them right now."""
        found = []
        code, got = self.ask()
        if code == 200 and isinstance(got.get("parts"), dict):
            for name, new in got["parts"].items():
                old = self.installed / Path(name).name
                if name in PARTS and (not old.is_file() or hashlib.sha256(old.read_bytes()).hexdigest() != new):
                    found.append((name, new))
            same, self.last = tuple(found) == self.last, tuple(found)
            return len(found) if same else 0
        if code not in (200, 404):  # not there, or renewing itself: the shared folder would not be better
            return 0
        try:
            for name in PARTS:
                try:
                    if self._other(name):
                        found.append((name, self.seen[name][0]))
                except FileNotFoundError:
                    if name in NEEDED:
                        return 0
            if found and not self._whole():
                found = []
        except OSError:  # Spark's folder cannot be reached: nothing could be fetched either
            found = []
        same, self.last = tuple(found) == self.last, tuple(found)
        return len(found) if same else 0


def rebuild(key: str) -> bool:
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return Rebuild(key, data_dir(), local / "PineLink", [handed_out, share_dir()]).run()


def usage() -> None:
    print(
        "PineLink CLI (http://127.0.0.1:8189)\n"
        "Usage:\n"
        "  pinelink health                Quick health check\n"
        "  pinelink status                Full service, local ASR, Spark & Clip status\n"
        "  pinelink models                List discovered local ASR models & providers\n"
        "  pinelink transcribe <file>     Transcribe a local audio file via warm Parakeet V3\n"
        "  pinelink history [query]       List latest transcripts (optionally filtered)\n"
        "  pinelink sync                  Trigger fast Page-1 Clip sync + transcription\n"
        "  pinelink enable                Arm standalone pendant Live Link\n"
        "  pinelink disable               Disarm standalone pendant Live Link\n"
        "  pinelink copy <history_id>     Copy transcript to Windows clipboard\n"
        "  pinelink insert <history_id>   Insert transcript into active Windows text box\n"
        "  pinelink rebuild               Fetch and make everything again: Spark, PineLink, window and widget\n"
        "  pinelink watch                 Stream live pendant & transcription events (SSE)\n"
    )


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        usage()
        return 0
    cmd = argv[0].lower()
    args = argv[1:]

    if cmd == "rebuild":
        if args:  # started by PineLink
            return 0 if rebuild(args[0]) else 1
        code, data = call("POST", "/notebook/api/local/rebuild", {})
        if code != 200:
            print(data.get("detail") or data.get("error"), file=sys.stderr)
            return 1
        shown = 0
        while True:
            code, now = call("GET", "/notebook/api/local/rebuild", None, 5.0)
            if code == 200:
                for line in now["lines"][shown:]:
                    print(line["text"], flush=True)
                shown = len(now["lines"])
                if now["done"] or time.time() - now["at"] > 330:
                    return 0 if now.get("ok") else 1
            time.sleep(0.5)

    if cmd == "health":
        code, data = call("GET", "/health")
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 else 1

    if cmd == "status":
        code, data = call("GET", "/status")
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 else 1

    if cmd == "models":
        code, data = call("GET", "/models")
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 else 1

    if cmd == "transcribe":
        if not args:
            print("Usage: pinelink transcribe <audio_file>", file=sys.stderr)
            return 2
        file_path = str(Path(args[0]).resolve())
        code, data = call("POST", "/transcribe", {"file_path": file_path}, timeout=60.0)
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd == "history":
        q = " ".join(args).strip()
        code, data = call("GET", "/history?limit=15&offset=0&q=" + urllib.parse.quote(q))
        if code != 200:
            print(json.dumps(data, indent=2, ensure_ascii=False))
            return 1
        items = data.get("items") or []
        print(f"Showing {len(items)} of {data.get('total', len(items))} entries:")
        for item in items:
            text = (item.get("text") or "Transcript pending").replace("\n", " ")[:110]
            print(f"  {item.get('id')}  {text}")
        return 0

    if cmd == "sync":
        code, data = call("POST", "/sync", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if 200 <= code < 300 else 1

    if cmd == "enable":
        code, data = call("POST", "/live-link/enable", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd == "disable":
        code, data = call("POST", "/live-link/disable", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd in ("copy", "insert"):
        if not args:
            print(f"Usage: pinelink {cmd} <history_id>", file=sys.stderr)
            return 2
        hid = urllib.parse.quote(args[0])
        code, data = call("POST", f"/history/{hid}/{cmd}", {})
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0 if code == 200 and data.get("ok") else 1

    if cmd == "watch":
        req = urllib.request.Request(BASE_URL + "/events", headers={"Accept": "text/event-stream"})
        try:
            with urllib.request.urlopen(req, timeout=None) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line:
                        print(line, flush=True)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print(f"Stream ended: {exc}", file=sys.stderr)
            return 1
        return 0

    usage()
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
