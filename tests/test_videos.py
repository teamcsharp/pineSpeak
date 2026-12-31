"""Videos of other sites: which links are one, what they are, a copy to play or keep, and getting past what goes wrong."""
import asyncio
import sys
import time

import pytest

from pinespeak import videos
from pinespeak.store import Store

# A stand-in for yt-dlp: what it does depends on the address and on the version that is in use.
FAKE = r'''
import json, os, sys
from pathlib import Path
a, log = sys.argv[1:], Path(os.environ["FAKE_LOG"])
version = os.environ.get("PYTHONPATH", "old")[-3:]
if "--version" in a:
    print(version); raise SystemExit
url = a[-1]
with log.open("a") as f: f.write(json.dumps([version, a]) + "\n")
fail = lambda why: (print("ERROR: [x] 1: " + why, file=sys.stderr), sys.exit(1))
turn = sum(1 for _ in log.open())
if "novideo" in url: fail("Unsupported URL: " + url)
if "drm" in url: fail("The video is DRM protected")
if "reset" in url and turn == 1: fail("Connection reset by peer")
if "stale" in url and version == "old": fail("unable to download video data: HTTP Error 403: Forbidden")
if "browser" in url and "--impersonate" not in a: fail("HTTP Error 403: Forbidden")
if "--dump-single-json" in a:
    print(json.dumps({"title": "A  title", "duration": 12.5, "url": "x"})); raise SystemExit
print("P  40.0%"); print("P 100.0%"); print("P  50.0%")
print("T A / title: one")
out = Path(a[a.index("-o") + 1].replace("%(ext)s", "mp3" if "-x" in a else "mp4")); out.write_bytes(b"film"); print("F " + str(out))
'''


@pytest.fixture
def web(tmp_path, monkeypatch):
    (tmp_path / "fake.py").write_text(FAKE)
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    v = videos.Videos(Store(tmp_path / "p.db"), tmp_path / "data" / "videos", [sys.executable, str(tmp_path / "fake.py")], inside=True)

    async def no_update(early=False, every=0):
        return False
    v.update = no_update
    return v


def got(web, url, what="video"):
    async def go():
        job = web.get(url, what)
        assert web.get(url, what) is job  # asked again it is the same one
        await asyncio.gather(*web.tasks)
        return job
    return asyncio.run(go())


def runs(tmp_path):
    return (tmp_path / "log").read_text().count("\n")


def test_known_sites_without_going_online(web):
    pytest.importorskip("yt_dlp")
    links = ["https://www.nicovideo.jp/watch/sm533458?utm_source=chatgpt.com", "https://x.com/a/status/1234567890", "https://example.com/page", "https://www.youtube.com/@someone", "file:///etc/passwd", "https://user:pw@vimeo.com/1"]
    found = web.known(links)
    assert found[links[0]]["site"] == "niconico" and found[links[1]]["site"] == "twitter" and [found[x] for x in links[2:]] == [None] * 4


def test_its_title_is_asked_once_and_no_video_is_remembered(web, tmp_path):
    row = asyncio.run(web.about("https://site.test/v/1?utm_source=a"))
    assert (row["title"], row["seconds"]) == ("A title", 12.5)
    asyncio.run(web.about("https://site.test/v/1"))
    assert runs(tmp_path) == 1
    with pytest.raises(videos.VideoError, match="no video"):
        asyncio.run(web.about("https://site.test/novideo"))
    assert web.known(["https://site.test/v/1", "https://site.test/novideo"]) == {"https://site.test/v/1": {"site": "site.test", "title": "A title", "seconds": 12.5}, "https://site.test/novideo": None}


def test_a_copy_and_its_sound(web, tmp_path):
    job = got(web, "https://site.test/v/1")
    assert job["state"] == "done" and job["part"] == 100 and web.name(job) == "A title one.mp4" and web.shown(job)["size"] == 4
    assert web.name(got(web, "https://site.test/v/1", "sound")).endswith(".mp3")
    assert sorted(p.suffix for p in web.folder.iterdir()) == [".mp3", ".mp4"]  # nothing half done is left
    web.jobs.clear()  # after a restart it is still there
    assert got(web, "https://site.test/v/1")["state"] == "done" and runs(tmp_path) == 2


def test_it_does_what_it_takes(web, tmp_path):
    assert got(web, "https://site.test/reset")["state"] == "done"  # the site hung up once
    assert got(web, "https://site.test/browser")["state"] == "done"  # it wants a browser
    assert "copying" in got(web, "https://site.test/drm")["error"]


def test_a_newer_version_is_installed_and_used(web, tmp_path, monkeypatch):
    asked = []

    async def say(command, seconds, env=None):
        if "pip" in command:
            asked.append("--pre" in command)
            to = web.tools / command[command.index("--target") + 1]
            (to / "yt_dlp").mkdir(parents=True)
            return ""
        return (env or {}).get("PYTHONPATH", "old")[-3:]
    monkeypatch.setattr(web, "_say", say)
    monkeypatch.setattr(web, "update", lambda *a, **k: videos.Videos.update(web, *a, **k))
    job = got(web, "https://site.test/stale")
    assert job["state"] == "done" and asked == [False] and web._using().is_dir()
    assert not asyncio.run(web.update())  # looked just now
    assert asyncio.run(web.update(every=0)) and len(list(web.tools.glob("v*"))) == 2


def test_a_version_that_does_not_run_is_not_used(web, monkeypatch):
    async def say(command, seconds, env=None):
        if "pip" in command:
            (web.tools / command[command.index("--target") + 1] / "yt_dlp").mkdir(parents=True)
        return None if "PYTHONPATH" in (env or {}) or "pip" in command else "old"
    monkeypatch.setattr(web, "_say", say)
    assert not asyncio.run(videos.Videos.update(web)) and web._using() is None and not list(web.tools.glob("v*"))


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://10.89.1.246/x", "http://[::1]/x"])
def test_nothing_in_the_house_is_visited(web, url):
    web.inside = False
    assert "internet" in got(web, url)["error"]
    with pytest.raises(videos.VideoError):
        asyncio.run(web.about(url))


def test_old_copies_go(web, monkeypatch):
    web.folder.mkdir(parents=True)
    for n in range(3):
        (web.folder / f"{n}.mp4").write_bytes(b"x" * 10)
        time.sleep(.02)
    monkeypatch.setattr(videos, "KEEP_BYTES", 20)
    web._tidy()
    assert sorted(p.name for p in web.folder.iterdir()) == ["1.mp4", "2.mp4"]
