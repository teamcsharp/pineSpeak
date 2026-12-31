"""Videos of other sites: which links are one, what they are called, and a copy of them to play or keep.

yt-dlp does the work. It knows the addresses of some 1800 sites, which is asked without going online. A site is only
visited for a link that is on an open page, or that somebody chose. Copies are kept for a while in the data folder.
"""
import asyncio
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

KEEP_BYTES, KEEP_DAYS, LONGEST = 20 * 1024 ** 3, 30, 4 * 3600
SCHEMA = "CREATE TABLE IF NOT EXISTS web_videos(url TEXT PRIMARY KEY,site TEXT NOT NULL,title TEXT NOT NULL,seconds REAL,picture BLOB,problem TEXT,at REAL NOT NULL)"
_LISTS = re.compile(r"(?:playlist|user|channel|search|tab|home|feed|favou?rites?|album|artist|series|season|show|category|tag|collection|list|livestream|DRM|generic)s?$", re.I)
_TUBE = re.compile(r"^https?://(?:www\.|m\.|music\.)?(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|embed/|live/|v/))([\w-]{11})(?![\w-])", re.I)
NONE = "There is no video at this address"
WHATS = {"video": ["-f", "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b", "-S", "res:1080,vcodec:h264,acodec:aac", "--merge-output-format", "mp4", "--remux-video", "mkv>mp4/webm>mp4/ts>mp4/mov>mp4"],
         "sound": ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "0"]}


class VideoError(ValueError):
    """Why it did not work, in words for a person."""


def clean(url):
    """The address without what only says where it was found."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise VideoError("That is not the address of a web page")
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not re.match(r"utm_|fbclid$|gclid$|igsh", k)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))


def outside(url):
    """Only addresses on the internet are visited, nothing in the house."""
    host = urlsplit(url).hostname
    try:
        found = {a[4][0] for a in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except OSError:
        raise VideoError(f"{host} was not found")
    if not found or not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        raise VideoError("Only videos on the internet can be fetched")


# What no newer yt-dlp and no second try changes.
_FINAL = re.compile(r"DRM|private video|video unavailable|been removed|been deleted|does not exist|HTTP Error 404|geo.?restrict|not available in your (?:country|location)|sign in|log ?in|cookies|members-only|account", re.I)


def why(said):
    """yt-dlp's own last words, short enough to show."""
    line = next((x for x in reversed(said.splitlines()) if x.startswith("ERROR")), "")
    line = re.sub(r"^ERROR:\s*(?:\[[^\]]+\]\s*)?(?:[\w-]+:\s*)?", "", line).split(" (caused by")[0].split("; please report")[0].strip()
    if re.search(r"Unsupported URL|No video|no media|There's no video", line, re.I):
        return NONE
    if re.search(r"DRM", line):
        return "This video is protected against copying"
    if "not a bot" in line:
        return "YouTube does not hand it out at the moment. Try again later"
    if re.search(r"sign in|log ?in|cookies|members-only|account", line, re.I):
        return "This site only hands it out to somebody who is signed in there"
    return line[:300] or "The site did not hand the video out"


class Videos:
    def __init__(self, store, folder, program=None, inside=False):
        self.store, self.folder, self.inside = store, Path(folder), inside  # `inside`: tests fetch from this computer
        self.program = program or [sys.executable, "-m", "yt_dlp"]
        self.tools, self._updating = self.folder.parent / "tools" / "yt-dlp", asyncio.Lock()
        self.jobs, self.tasks, self._sites, self._lock = {}, set(), None, threading.Lock()
        self._asking, self._getting, self._asked = asyncio.Semaphore(3), asyncio.Semaphore(2), {}
        with store.connection() as db:
            db.execute(SCHEMA)

    # ---- which links
    def site(self, url):
        """The site a link's video is on, by its address alone. None when no site is known for it."""
        with self._lock:
            if self._sites is None:
                try:
                    from yt_dlp.extractor import gen_extractor_classes
                    self._sites = [c for c in gen_extractor_classes() if not _LISTS.search(getattr(c, "IE_NAME", "") or c.__name__)]
                except ImportError:
                    self._sites = []
        for c in self._sites:
            try:
                if c.suitable(url):
                    return str(getattr(c, "IE_NAME", "") or c.__name__).split(":")[0][:60]
            except Exception:
                continue
        return None

    def known(self, links):
        out = {}
        for link in links:
            try:
                url = clean(link)
            except ValueError:
                out[link] = None
                continue
            row = self._row(url)
            if row and row["problem"] == NONE and time.time() - row["at"] < 86400:
                out[link] = None
            elif row and not row["problem"]:
                out[link] = {"site": row["site"], "title": row["title"], "seconds": row["seconds"]}
            else:
                site = self.site(url)
                out[link] = site and {"site": site, "title": "", "seconds": None}
        return out

    def _row(self, url):
        with self.store.connection() as db:
            return db.execute("SELECT * FROM web_videos WHERE url=?", (url,)).fetchone()

    # ---- what it is
    async def about(self, link):
        """Its title, length and picture. The site is asked once."""
        url = clean(link)
        lock = self._asked.setdefault(url, asyncio.Lock())
        try:
            async with lock:
                row = await asyncio.to_thread(self._row, url)
                if row is None or row["problem"] and time.time() - row["at"] > 300:
                    async with self._asking:
                        row = await self._ask(url)
        finally:
            if not lock.locked():
                self._asked.pop(url, None)
        if row["problem"]:
            raise VideoError(row["problem"])
        return row

    async def _ask(self, url):
        site, title, seconds, picture, problem, tube = self.site(url) or urlsplit(url).hostname.removeprefix("www."), "", None, None, None, _TUBE.match(url)
        try:
            if not self.inside:
                await asyncio.to_thread(outside, url)
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as web:
                pictures = []
                if tube:  # answered at once, without yt-dlp
                    r = await web.get("https://www.youtube.com/oembed", params={"format": "json", "url": "https://www.youtube.com/watch?v=" + tube[1]})
                    if r.status_code == 200:
                        title = str(r.json().get("title") or "")
                    pictures = [f"https://i.ytimg.com/vi/{tube[1]}/{n}.jpg" for n in ("maxresdefault", "mqdefault")]
                else:
                    code, said, wrong = await self._surely(["--dump-single-json", "--skip-download", url], 60)
                    if code:
                        raise VideoError(why(wrong))
                    about = json.loads(said)
                    if about.get("_type") == "playlist":
                        about = next((e for e in about.get("entries") or [] if e), None) or {}
                    if not about.get("formats") and not about.get("url"):
                        raise VideoError(NONE)
                    title, seconds = str(about.get("title") or ""), about.get("duration")
                    pictures = [about["thumbnail"]] if about.get("thumbnail") else []
                for address in pictures:
                    try:
                        if not self.inside:
                            await asyncio.to_thread(outside, address)
                        r = await web.get(address)
                        if r.status_code == 200 and (picture := await self._small(r.content)):
                            break
                    except (httpx.HTTPError, VideoError):
                        continue
        except VideoError as exc:
            problem = str(exc)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, OSError) as exc:
            problem = "The site did not answer" if isinstance(exc, (httpx.HTTPError, OSError)) else "The site did not hand the video out"
        values = (url, site, " ".join(title.split())[:300], seconds if isinstance(seconds, (int, float)) else None, picture, problem, time.time())

        def keep():
            with self.store.connection() as db:
                db.execute("INSERT OR REPLACE INTO web_videos VALUES(?,?,?,?,?,?,?)", values)
        await asyncio.to_thread(keep)
        return await asyncio.to_thread(self._row, url)

    async def _small(self, raw):
        """A JPEG of any picture, at most 640 wide."""
        p = await asyncio.create_subprocess_exec("ffmpeg", "-v", "error", "-protocol_whitelist", "pipe", "-i", "pipe:0", "-frames:v", "1", "-vf", "scale='min(640,iw)':-2", "-q:v", "4", "-f", "mjpeg", "pipe:1",
                                                 stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(p.communicate(raw[:20_000_000]), 20)
            return out if out[:2] == b"\xff\xd8" else None
        except (asyncio.TimeoutError, OSError):
            p.kill()
            return None

    # ---- the newest yt-dlp. Sites change all the time, and it follows them within days.
    def _using(self):
        """The folder with the version that is used, or None for the one PineSpeak was installed with."""
        try:
            path = self.tools / (self.tools / "current").read_text("utf-8").strip()
            return path if (path / "yt_dlp").is_dir() else None
        except OSError:
            return None

    def _env(self, path=None):
        path = path or self._using()
        return {**os.environ, **({"PYTHONPATH": str(path)} if path else {}), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

    async def _say(self, command, seconds, env=None):
        p = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env)
        try:
            out, _ = await asyncio.wait_for(p.communicate(), seconds)
        except asyncio.TimeoutError:
            return None
        finally:
            if p.returncode is None:
                p.kill()
        return out.decode("utf-8", "replace").strip() if p.returncode == 0 else None

    async def version(self, path=None):
        return await self._say([*self.program, "--version"], 30, self._env(path))

    async def update(self, early=False, every=6 * 3600):
        """Install the newest version beside the one in use, and change over once it runs. `early`: also what is not released yet.

        True when there is another version than before."""
        async with self._updating:
            mark = self.tools / ("checked-early" if early else "checked")
            try:
                if time.time() - mark.stat().st_mtime < every:
                    return False
            except OSError:
                pass
            self.tools.mkdir(parents=True, exist_ok=True)
            mark.touch()
            new, had = self.tools / f"v{int(time.time() * 1000)}", await self.version()
            await self._say([sys.executable, "-m", "pip", "install", "-q", "--no-input", "--disable-pip-version-check", "--no-cache-dir", "--only-binary", ":all:", *(["--pre"] if early else []),
                             "--target", str(new), "yt-dlp[default,curl-cffi]"], 240, {**os.environ, "HOME": str(self.tools)})
            now = await self.version(new) if (new / "yt_dlp").is_dir() else None
            if not now or now == had and self._using():
                await asyncio.to_thread(shutil.rmtree, new, True)
                return False
            old = self._using()
            part = self.tools / "current.part"
            part.write_text(new.name, "utf-8")
            part.replace(self.tools / "current")
            for p in self.tools.glob("v*"):  # the last one stays: something may still be fetching with it
                if p.is_dir() and p not in (new, old):
                    await asyncio.to_thread(shutil.rmtree, p, True)
            print(f"yt-dlp {had} -> {now}", flush=True)
            return now != had

    def _fresh(self):
        """Look for a newer one once a day, without anybody waiting for it."""
        async def go():
            try:
                await self.update(every=86400)
            except Exception as exc:
                print("yt-dlp was not updated:", type(exc).__name__, flush=True)
        task = asyncio.create_task(go())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _surely(self, more, seconds, line=None, tell=lambda text: None):
        """Do whatever gets it: again, with a newer yt-dlp, with the coming one, as a browser would, and by YouTube's other doors."""
        used = self._using()
        code, said, wrong = await self._run(more, seconds, line)
        if not code:
            return code, said, wrong
        tube, first, tries = _TUBE.match(more[-1]), wrong, []
        if not _FINAL.search(wrong) or tube and re.search(r"not a bot|unavailable", wrong):  # an old version says that as well
            tell("Updating the downloader")
            if await self.update() or self._using() != used:  # it can have been renewed meanwhile
                tries.append([])
            for turn in (False, True):
                if turn:
                    if re.search(r"Unsupported URL|There's no video", wrong) or not await self.update(early=True):
                        break
                    tries.append([])
                while tries:
                    tell("Trying again")
                    code, said, wrong = await self._run([*tries.pop(0), *more], seconds, line)
                    if not code:
                        return code, said, wrong
            ways = [["--impersonate", "chrome"]] if re.search(r"403|429|Cloudflare|impersonat", first + wrong) else []
            if tube:
                ways += [["--extractor-args", "youtube:player_client=" + c] for c in ("android_vr", "web_safari", "tv,ios")]
            for way in ways:
                tell("Trying another way")
                code, said, other = await self._run([*way, *more], seconds, line)
                if not code:
                    return code, said, other
        return code or 1, said, first

    def _command(self, more):
        return [*self.program, "--ignore-config", "--no-playlist", "--playlist-items", "1", "--no-cache-dir", "--no-warnings", "--js-runtimes", "node", "--socket-timeout", "20", "--retries", "5",
                "--extractor-retries", "3", *more[:-1], "--", more[-1]]

    async def _run(self, more, seconds, line=None):
        """(exit code, what it said, what went wrong). A site that hangs up is asked a second time."""
        for turn in (1, 2):
            p = await asyncio.create_subprocess_exec(*self._command(more), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=64 << 20, env=self._env())

            async def listen():
                said = []
                async for raw in p.stdout:
                    text = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line:
                        line(text)
                    else:
                        said.append(text)
                return "\n".join(said)
            try:
                said, wrong, code = await asyncio.wait_for(asyncio.gather(listen(), p.stderr.read(), p.wait()), seconds)
            except asyncio.TimeoutError:
                raise VideoError("The site took too long")
            finally:
                if p.returncode is None:
                    p.kill()
            wrong = wrong.decode("utf-8", "replace")
            if not code or turn == 2 or not re.search(r"Connection (?:aborted|reset)|timed out|TransportError|HTTP Error 5\d\d", wrong):
                return code, said, wrong
            await asyncio.sleep(1.5)

    # ---- a copy of it
    def get(self, link, what="video"):
        """Begin to fetch it, or say how far it is. The same link and kind is one job."""
        url = clean(link)
        key = hashlib.sha256(f"{what}|{url}".encode()).hexdigest()[:32]
        job = self.jobs.get(key)
        if job and (job["state"] == "getting" or job["state"] == "done" and Path(job["path"]).is_file()):
            return job
        had = next((p for p in self.folder.glob(key + ".*") if p.suffix != ".part"), None) if self.folder.is_dir() else None
        row = self._row(url)
        job = self.jobs[key] = {"id": key, "url": url, "what": what, "state": "getting", "part": 0, "title": row["title"] if row else "", "path": "", "error": "", "step": ""}
        if had:
            job.update(state="done", part=100, path=str(had))
            return job
        task = asyncio.create_task(self._get(job))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        for old in list(self.jobs)[:-200]:
            if self.jobs[old]["state"] != "getting":
                del self.jobs[old]
        return job

    async def _get(self, job):
        work, made, begun = self.folder / ("work-" + job["id"]), [], [0]

        def line(text):
            kind, _, rest = text.partition(" ")
            if kind == "P":
                try:
                    part = float(rest.strip().rstrip("%"))
                except ValueError:
                    return
                job["step"] = ""
                if part < begun[0] - 50:  # the sound comes after the picture
                    begun.append(0)
                begun[0] = part
                job["part"] = max(job["part"], round(part * .9 if len(begun) == 1 else 90 + part * .09))
            elif kind == "T" and rest and rest != "NA":
                job["title"] = rest[:300]
            elif kind == "F":
                made.append(rest)
        try:
            async with self._getting:
                if not self.inside:
                    await asyncio.to_thread(outside, job["url"])
                await asyncio.to_thread(self._tidy)
                work.mkdir(parents=True, exist_ok=True)
                self._fresh()
                code, _, wrong = await self._surely([*WHATS[job["what"]], "--match-filters", f"!is_live & duration<=?{LONGEST}", "--max-filesize", "4G", "--no-mtime", "--newline", "--progress", "--progress-template",
                                                  "download:P %(progress._percent_str)s", "--print", "before_dl:T %(title)s", "--print", "after_move:F %(filepath)s", "-o", str(work / "v.%(ext)s"), job["url"]], 3600, line, lambda text: job.update(step=text))
                if code or not made or not Path(made[-1]).is_file():
                    raise VideoError(why(wrong) if code else "It is live, longer than 4 hours, or larger than 4 GB")
                got = Path(made[-1])
                path = self.folder / (job["id"] + got.suffix.lower())
                got.replace(path)
                job.update(state="done", part=100, path=str(path))
        except VideoError as exc:
            job.update(state="failed", error=str(exc))
        except asyncio.CancelledError:
            job.update(state="failed", error="PineSpeak was restarted. Try again")
            raise
        except Exception as exc:
            job.update(state="failed", error="The video could not be kept (" + type(exc).__name__ + ")")
        finally:
            for p in work.glob("*") if work.is_dir() else ():
                p.unlink(missing_ok=True)
            if work.is_dir():
                work.rmdir()

    def _tidy(self):
        """The copies that were not used for longest go first. What is on a page is a file of its own."""
        self.folder.mkdir(parents=True, exist_ok=True)
        files = sorted((p for p in self.folder.iterdir() if p.is_file()), key=lambda p: -p.stat().st_mtime)
        size = 0
        for p in files:
            size += p.stat().st_size
            if size > KEEP_BYTES or time.time() - p.stat().st_mtime > KEEP_DAYS * 86400:
                p.unlink(missing_ok=True)

    @staticmethod
    def name(job):
        title = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", job["title"])
        title = " ".join(title.split()).strip(" .")[:150] or urlsplit(job["url"]).hostname
        return title + Path(job["path"]).suffix

    @staticmethod
    def shown(job):
        out = {k: job[k] for k in ("id", "what", "state", "part", "title", "error", "step")}
        return {**out, "name": Videos.name(job), "size": Path(job["path"]).stat().st_size} if job["state"] == "done" else out
