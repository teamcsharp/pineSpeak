"""What changed in the pendant's firmware, one entry for each version ever built, and in PineSpeak itself.

Every build in runtime/firmware-build is noticed and recorded by itself: its package, its memory, the exact
change of the code and, where the avatar was redrawn, his pictures. docs/firmware holds the same for the
versions so far, with the notes that explain them (<version>.md). The words of requests are never written
there, only their ids; they are read from the library when the page is shown.
"""
import base64
import difflib
import hashlib
import json
import re
import subprocess
import tempfile
import threading
import time
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

import httpx

from . import archive

ROOT = Path(__file__).resolve().parents[1]
NUMBER = re.compile(r"^\d+\.\d+\.\d+$")
APP = "applications/clip"
_SKIP = {"build", "tests", "docs", "__pycache__", ".git"}
_CODE = {".c", ".h", ".inc", ".conf", ".txt", ".overlay", ".dts", ".dtsi", ".yaml", ".yml", ""}
_ABOUT = re.compile(r"pendant|firmware|hardware button|glyphy|the clip\b", re.I)
_LOOK_AGAIN = 600


def key(version):
    return tuple(int(n) for n in version.split("."))


def version_of(source):
    """The version in a source folder's VERSION file, or None."""
    try:
        found = dict(re.findall(r"^(\w+)\s*=\s*(\d+)", (Path(source) / APP / "VERSION").read_text(), re.M))
        return ".".join(found[k] for k in ("VERSION_MAJOR", "VERSION_MINOR", "PATCHLEVEL"))
    except (OSError, KeyError):
        return None


def _files(source):
    got = {}
    for top in (APP, "drivers", "include"):
        for path in sorted((Path(source) / top).rglob("*")):
            name = path.relative_to(source)
            if path.is_file() and path.suffix in _CODE and not _SKIP & set(name.parts) and path.stat().st_size < 2_000_000:
                got[name.as_posix()] = path
    return got


def difference(old, new):
    """The change between two source folders: ([{path, added, removed, new}], unified diff)."""
    a, b, changed, text = _files(old), _files(new), [], []
    for name in sorted(a.keys() | b.keys()):
        before, after = (p.read_text(errors="replace").splitlines() if p else [] for p in (a.get(name), b.get(name)))
        if before == after:
            continue
        lines = list(difflib.unified_diff(before, after, "a/" + name if name in a else "/dev/null",
                                          "b/" + name if name in b else "/dev/null", lineterm=""))
        changed.append({"path": name, "new": name not in a, "added": sum(x.startswith("+") for x in lines[2:]),
                        "removed": sum(x.startswith("-") for x in lines[2:])})
        text += lines
    return changed, "\n".join(text) + ("\n" if text else "")


def memory(build):
    """How full the pendant's flash and RAM are, from the newest build log that says so."""
    for log in sorted(Path(build).glob("build*.log"), key=lambda p: p.stat().st_mtime, reverse=True):
        found = re.findall(r"FLASH:\s+(\d+) B\s+(957952) B.*?\n\s+RAM:\s+(\d+) B\s+(\d+) KB", log.read_text(errors="replace"))
        if found:
            flash, room, ram, ram_room = map(int, found[-1])
            return {"flash": flash, "flash_of": room, "ram": ram, "ram_of": ram_room * 1024}
    return {}


def package(path):
    with zipfile.ZipFile(path) as z:
        entry = next(f for f in json.loads(z.read("manifest.json"))["files"] if "version_MCUBOOT" in f)
    return {"package": Path(path).name, "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
            "package_size": Path(path).stat().st_size, "app_size": entry["size"],
            "built": datetime.fromtimestamp(int(entry["modtime"])).isoformat(timespec="minutes")}


_MOODS = ("Pleased", "Thinking", "Angry", "Anxious", "Rushing", "Rolling", "Glum", "Listening", "Working", "Asleep")
_HARNESS = """#include <stdio.h>
#include <string.h>
#include "glyphy.h"
static uint8_t buf[528];
static void out(const char *n,int f){printf("%s|%d|",n,f);for(int i=0;i<528;i++)printf("%02x",buf[i]);puts("");memset(buf,0,528);}
int main(void){static const char *const moods[]={MOODS};static const int loud[]={0,20,45,80,95,60,30,10};
for(int m=0;m<10;m++)for(int s=0;s<24;s++){glyphy_draw(buf,(enum glyphy_mood)m,s,m==7?loud[s%8]:0,false);out(moods[m],s);}
#ifdef BATTERY
for(int s=0;s<24;s++){glyphy_battery(buf,s*100/23,true,true,s);out("Battery",s);}
for(int s=0;s<24;s++){glyphy_peek(buf,s*125,s>15);out("Syncing",s);}
#endif
return 0;}"""


def pictures(source):
    """The avatar as this version draws him, from its own code run on this computer. {name: {step, count, z}}"""
    code = Path(source) / APP
    if not (code / "src/glyphy.c").is_file():
        return {}
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "main.c").write_text(_HARNESS.replace("MOODS", ",".join(f'"{m}"' for m in _MOODS)))
        flags = ["-DBATTERY"] if "glyphy_battery" in (code / "include/glyphy.h").read_text() else []
        try:
            subprocess.run(["cc", "-O1", *flags, f"-I{code / 'include'}", f"{tmp}/main.c", str(code / "src/glyphy.c"), "-lm", "-o", f"{tmp}/draw"],
                           check=True, capture_output=True, timeout=60)
            said = subprocess.run([f"{tmp}/draw"], check=True, capture_output=True, timeout=20, text=True).stdout
        except (OSError, subprocess.SubprocessError):
            return {}  # drawn differently now: the change itself is still recorded
    frames = {}
    for line in said.splitlines():
        name, _, dots = line.split("|")
        frames.setdefault(name, []).append(bytes.fromhex(dots))
    return {n: {"step": 125, "count": len(f), "z": base64.b64encode(zlib.compress(b"".join(f), 9)).decode()} for n, f in frames.items()}


def record(folder, base=None, name=None):
    """Everything a build says about itself: (facts, diff, pictures)."""
    folder = Path(folder)
    source = folder / "src"
    facts = {"version": version_of(source), "source": f"runtime/firmware-build/{folder.name}/src", **package(folder / "build/dfu_application.zip"), **memory(folder)}
    changed, diff = difference(base, source) if base else ([], "")
    if base:
        facts |= {"base": version_of(base), "files": changed}
    drawn = pictures(source) if not base or any(f["path"].endswith("glyphy.c") for f in changed) else {}
    return facts, diff, drawn


def notes(text):
    """A note file: 'key: value' lines between two '---', then Markdown."""
    head, body = {}, text
    if text.startswith("---\n") and "\n---\n" in text[4:]:
        top, body = text[4:].split("\n---\n", 1)
        for line in top.splitlines():
            k, _, v = line.partition(":")
            if k.strip() == "typed":  # "typed: 2026-12-29T05:04 the words", for what was written instead of said
                at, _, words = v.strip().partition(" ")
                head.setdefault("typed", []).append({"at": at, "text": words})
            else:
                head[k.strip()] = v.strip()
    return head, body.strip()


class FirmwareLog:
    def __init__(self, store, data, clip_url, root=ROOT):
        self.store, self.data, self.clip_url = store, Path(data), clip_url
        self.written, self.builds = Path(root) / "docs/firmware", Path(root) / "runtime/firmware-build"
        self.root, self.lock, self.running, self.asked, self.log = Path(root), threading.Lock(), None, 0, (None, [])

    # ---- the versions

    def scan(self):
        """Record every build that is not known yet, or was built again. Returns the versions recorded."""
        new = []
        with self.lock:
            here = [(version_of(p / "src"), p) for p in (self.builds.iterdir() if self.builds.is_dir() else []) if (p / "build/dfu_application.zip").is_file()]
            here = sorted(((v, p) for v, p in here if v), key=lambda x: key(x[0]))
            for at, (version, folder) in enumerate(here):
                built = (folder / "build/dfu_application.zip").stat().st_mtime
                if (self.written / f"{version}.json").is_file() or time.time() - built < 60:
                    continue  # written down already, or still being put together
                mine = self.data / f"{version}.json"
                if mine.is_file() and json.loads(mine.read_text()).get("seen") == built:
                    continue
                try:
                    facts, diff, drawn = record(folder, here[at - 1][1] / "src" if at else None)
                except (OSError, ValueError, KeyError, StopIteration, zipfile.BadZipFile):
                    continue
                self.data.mkdir(parents=True, exist_ok=True)
                (self.data / f"{version}.patch").write_text(diff)
                (self.data / f"{version}.screens.json").write_text(json.dumps(drawn))
                mine.write_text(json.dumps(facts | {"seen": built}))
                new.append(version)
        return new

    def _file(self, name):
        return next((p for p in (self.written / name, self.data / name) if p.is_file()), None)

    def _all(self):
        names = {p.stem for d in (self.written, self.data) if d.is_dir() for p in d.glob("*.json") if NUMBER.match(p.stem)}
        return sorted(names, key=key, reverse=True)

    def _one(self, version):
        facts = json.loads(self._file(f"{version}.json").read_text(encoding="utf-8"))
        facts.pop("seen", None)
        note = self._file(f"{version}.md")
        head, body = notes(note.read_text(encoding="utf-8")) if note else ({}, "")
        seen = self._installed().get(version)
        return facts | {"title": head.get("title") or "Not described yet", "installed": head.get("installed") or seen, "described": bool(body)}, head, body

    def _installed(self):
        try:
            return json.loads((self.data / "installed").read_text())
        except (OSError, ValueError):
            return {}

    async def look(self):
        """Ask the pendant which version it runs, now and then, and never while it is recording."""
        if time.time() - self.asked < _LOOK_AGAIN:
            return
        self.asked = time.time()
        try:
            async with httpx.AsyncClient(base_url=self.clip_url, timeout=5, trust_env=False) as client:
                state = (await client.get("/api/status")).json().get("data") or {}
                if state.get("state") != "IDLE":
                    self.asked = 0
                    return
                version = str((await client.get("/api/version")).json().get("firmware") or "")
        except (httpx.HTTPError, ValueError, AttributeError):
            self.asked = time.time() - _LOOK_AGAIN + 30
            return
        if NUMBER.match(version):
            self.running, seen = version, self._installed()
            if version not in seen:
                self.data.mkdir(parents=True, exist_ok=True)
                (self.data / "installed").write_text(json.dumps(seen | {version: datetime.now().isoformat(timespec="minutes")}))

    def _on_pendant(self, items):
        """The version that is on it: as it said itself, or else the one installed last."""
        return self.running or max((i for i in items if i["installed"]), key=lambda i: i["installed"], default={"version": None})["version"]

    def view(self):
        items = [self._one(v)[0] for v in self._all()]
        on = self._on_pendant(items)
        return {"running": on, "items": [{k: i.get(k) for k in ("version", "title", "built", "installed", "described")} for i in items]}

    def entry(self, version):
        if not NUMBER.match(version) or not self._file(f"{version}.json"):
            return None
        facts, head, body = self._one(version)
        drawn = self._file(f"{version}.screens.json")
        older = [v for v in self._all() if key(v) < key(version)]
        ids = head.get("requests", "").split()
        about = self._file("how.md")
        said = self._requests(ids) if facts["described"] else self._between(self._one(older[0])[0]["built"] if older else None, facts["built"])
        return facts | {"notes": body, "screens": json.loads(drawn.read_text(encoding="utf-8")) if drawn else {}, "requests": said,
                        "typed": head.get("typed", []), "how": about.read_text(encoding="utf-8") if about else "", "matched": not facts["described"], "patch": bool(self._file(f"{version}.patch")), "running": self.view()["running"] == version}

    def patch(self, version):
        path = self._file(f"{version}.patch") if NUMBER.match(version) else None
        return path.read_text(encoding="utf-8") if path else None

    # ---- the requests behind them, from the library

    @staticmethod
    def _said(item):
        return {k: item[k] for k in ("id", "source", "title", "text", "spoken_at", "audio")}

    def _requests(self, ids):
        with self.store.connection() as db:
            return [self._said(i) for i in (archive.get(db, pid) for pid in ids) if i and not i["removed"]]

    def _between(self, start, end):
        """For a version nobody has described: what was said about the pendant since the one before."""
        a, b = (datetime.fromisoformat(t).timestamp() if t else 0 for t in (start, end))
        with self.store.connection() as db:
            rows = db.execute("SELECT id,text FROM prompts WHERE removed_at IS NULL AND source!='note' AND spoken_at>? AND spoken_at<=? ORDER BY spoken_at", (a, b)).fetchall()
        return self._requests([r["id"] for r in rows if _ABOUT.search(r["text"] or "")][-40:])

    # ---- PineSpeak itself, from its own history of changes

    def _git(self, *args):
        return subprocess.run(["git", "-c", f"safe.directory={self.root}", "-C", str(self.root), *args], check=True, capture_output=True,
                              timeout=20, encoding="utf-8", errors="replace").stdout

    def changes(self):
        """Every update of PineSpeak, by day, newest first."""
        try:
            head = self._git("rev-parse", "HEAD").strip()
            if self.log[0] != head:
                days = {}
                for part in self._git("log", "--no-merges", "--format=%x1e%h%x1f%ct%x1f%s%x1f%b%x1f", "--shortstat").split("\x1e")[1:]:
                    commit, at, title, body, stat = part.split("\x1f")
                    count = lambda word: int((re.search(rf"(\d+) {word}", stat) or [0, 0])[1])
                    body = re.sub(r"^(Co-Authored-By|Signed-off-by):.*$", "", body, flags=re.M | re.I).strip()
                    days.setdefault(datetime.fromtimestamp(int(at)).date().isoformat(), []).append(
                        {"id": commit, "at": int(at), "title": title, "body": body, "files": count("file"), "added": count("insertion"), "removed": count("deletion")})
                self.log = head, [{"day": d, "items": sorted(i, key=lambda c: -c["at"])} for d, i in sorted(days.items(), reverse=True)]
        except (OSError, subprocess.SubprocessError, ValueError):
            return []
        return self.log[1]

    def day(self, day):
        found = next((d for d in self.changes() if d["day"] == day), None)
        if not found:
            return None
        with self.store.connection() as db:
            said = archive.listing(db, limit=300, order="oldest", day=day, project="pinespeak")
        return found | {"requests": [self._said(i) for i in (said["items"] if isinstance(said, dict) else said) if i["source"] != "note"]}
