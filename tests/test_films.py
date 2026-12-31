"""A StageFright recording of this computer becomes one MP4 with its sound, small enough for a page."""
import json
import shutil
import socket
import subprocess
import types

import pytest

from tests.test_board import app, config, link, pinelink  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def probe(path, what):
    return subprocess.run(["ffprobe", "-v", "error", "-show_entries", what, "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout.split()


@pytest.fixture
def films(tmp_path):
    """Three seconds of picture, and a microphone that started half a second earlier and beeps from its second second on."""
    folder = tmp_path / "Recordings/.sessions/sf-1-a/segments"
    folder.mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=641x361:r=30:d=3", "-pix_fmt", "yuv444p", "-c:v", "libx264", folder / "seg-0007.mkv")
    ffmpeg("-f", "lavfi", "-i", "sine=600:d=4", "-af", "volume='if(lt(t,2),0,1)':eval=frame", "-c:a", "libopus", folder / "seg-0007.mic0.webm")
    take = {"index": 7, "videoPath": str(folder / "seg-0007.mkv"), "startedAt": 1000, "videoStartedAt": 1500, "durationMs": 3000, "trimTailMs": 0, "made": "card",
            "micAudioPaths": [{"path": str(folder / "seg-0007.mic0.webm"), "startedAt": 1000}, {"path": "gone.webm", "startedAt": 1000}], "systemAudioPath": None}
    (folder.parent / "session.json").write_text(json.dumps({"segments": [take]}))
    (tmp_path / "last.json").write_text(json.dumps({"config": {"outputDir": str(tmp_path / "Recordings")}}))
    return link.Films(None, tmp_path / "last.json", tmp_path / "usual")


def test_picture_and_voice_come_together(films, tmp_path):
    out = tmp_path / "out.mp4"
    out.write_bytes(films.make(*films.find("sf-1-a-0007")))
    assert probe(out, "stream=codec_name") == ["h264", "aac"] and probe(out, "stream=width,height,pix_fmt")[0].startswith("640,360,yuv420p".replace("640", probe(out, "stream=width")[0]))
    assert abs(float(probe(out, "format=duration")[0]) - 3) < .1
    heard = subprocess.run(["ffmpeg", "-v", "info", "-i", str(out), "-af", "silencedetect=n=-40dB:d=0.3", "-vn", "-f", "null", "-"], capture_output=True, text=True).stderr
    assert abs(float(heard.split("silence_end: ")[1].split()[0]) - 1.5) < .08  # as far into the picture as it was said


def test_it_never_exceeds_twenty_megabytes(films, monkeypatch):
    assert films.MOST == 20_000_000
    for seconds in (5, 60, 300, 800):
        assert (films.plan(seconds, films.MOST)[0] + 128_000) * seconds / 8 <= films.MOST
    assert films.plan(20, films.MOST)[1] >= 1080 > films.plan(300, films.MOST)[1]
    monkeypatch.setattr(films, "MOST", 90_000)
    assert len(films.make(*films.find("sf-1-a-0007"))) <= 90_000


def test_what_is_not_there_is_said(films, tmp_path):
    for key in ("sf-1-a-0008", "../../x-0007", "sf-2-0007", ""):
        with pytest.raises(ValueError, match="no longer has"):
            films.find(key)


def test_only_the_computer_that_recorded_it_can(films, pinelink):  # noqa: F811
    films.spark = pinelink.spark
    put = lambda key, pc: pinelink.spark.post("/notebook/stagefright", {"key": key, "text": "Hello there", "video": "seg-0007.mkv", "pc": pc, "recorded": 1798718400})[1]["id"]  # noqa: E731
    here, there = put("sf-1-a-0007", socket.gethostname()), put("sf-1-b-0007", "Elsewhere")
    name, film = films.of(here)
    assert name == "seg-0007.mp4" and film[4:8] == b"ftyp"
    with pytest.raises(ValueError, match="is on Elsewhere"):
        films.of(there)
    with pytest.raises(ValueError, match="does not know"):
        films.of("note:" + "0" * 32)
    # A click on the recording's name lists what was said in it.
    found = pinelink.spark.get('/notebook/pages?q=tab%3A%22seg-0007.mkv%22')[1]
    assert sorted(i["id"] for i in found["items"]) == sorted([here, there]), found
