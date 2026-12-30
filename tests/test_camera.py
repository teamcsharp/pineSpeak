"""Films for a page: cut to length, with their sound, always an MP4 under 20 MB."""
import json
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import uvicorn
from fastapi.testclient import TestClient

from pinelink import pinelink_service as link
from pinespeak import camera
from pinespeak.api import BASE, create_app
from test_service import auth, config  # noqa: F401 (config is a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")
CAM, WRITER, READER = BASE + "/notebook/camera", auth("write-test-token"), auth("read-test-token")


def made(path, *arguments):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *map(str, arguments), str(path)], check=True, stdin=subprocess.DEVNULL)
    return path.read_bytes()


def look(path, data):
    path.write_bytes(data)
    seen = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_name,width,height", "-of", "json", str(path)], check=True, capture_output=True).stdout)
    return float(seen["format"]["duration"]), [s["codec_name"] for s in seen["streams"]], seen["streams"][0]


def begins(path):
    """When the sound sets in."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", "1000", "-f", "s16le", "-"], check=True, capture_output=True).stdout
    return next((n / 1000 for n in range(len(raw) // 2) if abs(int.from_bytes(raw[2 * n:2 * n + 2], "little", signed=True)) > 1000), None)


@pytest.fixture
def web(config):
    with TestClient(create_app(config, start_worker=False, mount_mcp=False)) as client:
        yield client


def test_a_recording_is_cut_and_keeps_its_sound(web, tmp_path):
    film = made(tmp_path / "a.webm", "-f", "lavfi", "-i", "testsrc=s=641x361:r=15:d=4", "-f", "lavfi", "-i", "sine=d=4", "-c:v", "libvpx", "-deadline", "realtime", "-c:a", "libopus")
    cut = lambda headers=WRITER, body=film, **more: web.post(CAM + "/cut", params={"film": len(film), **more}, content=body, headers=headers)
    assert cut(READER).status_code == 403
    answer = cut(start=1, end=2.5)
    assert answer.status_code == 200 and answer.headers["content-type"] == "video/mp4"
    seconds, kinds, picture = look(tmp_path / "out.mp4", answer.content)
    assert abs(seconds - 1.5) < .15 and kinds == ["h264", "aac"] and picture["width"] % 2 == picture["height"] % 2 == 0
    assert look(tmp_path / "out.mp4", cut(volume=0).content)[1] == ["h264"]
    assert cut(start=3, end=2).status_code == 422
    assert cut(body=film[:50]).status_code == 400
    # Only recordings are read: never a list that names other files.
    text = b"#EXTM3U\nfile:///etc/passwd\n"
    assert web.post(CAM + "/cut", params={"film": len(text)}, content=text, headers=WRITER).status_code == 422


def test_a_separate_sound_lines_up_with_the_end_of_the_film(web, tmp_path):
    film = made(tmp_path / "a.mp4", "-f", "lavfi", "-i", "testsrc=s=320x180:r=15:d=5", "-pix_fmt", "yuv420p")
    # The microphone began 1 s after the film; its tone sets in 1 s later, so 2 s into the film.
    sound = made(tmp_path / "s.webm", "-f", "lavfi", "-i", "sine=d=4", "-af", "volume=0:enable='lt(t,1)'", "-c:a", "libopus")
    for start, there in ((0, 2), (1.5, .5)):
        answer = web.post(CAM + "/cut", params={"film": len(film), "start": start}, content=film + sound, headers=WRITER)
        assert answer.status_code == 200, answer.text
        assert abs(look(tmp_path / "out.mp4", answer.content)[0] - (5 - start)) < .2
        assert abs(begins(tmp_path / "out.mp4") - there) < .12


def test_it_always_stays_under_the_limit(web, tmp_path, monkeypatch):
    film = made(tmp_path / "a.mp4", "-f", "lavfi", "-i", "nullsrc=s=640x360:r=30:d=4,geq=random(1)*255:128:128", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p")
    monkeypatch.setattr(camera, "LARGEST", 700_000)
    assert len(film) > 5_000_000
    answer = web.post(CAM + "/cut", params={"film": len(film)}, content=film, headers=WRITER)
    assert answer.status_code == 422 or len(answer.content) < 700_000


def stream_through_pinelink(app, gone):
    """Pictures arrive one by one through PineLink, and closing the window closes the camera."""
    port = socket.create_server(("127.0.0.1", 0))
    number = port.getsockname()[1]
    port.close()
    spark = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=number, log_level="error"))
    threading.Thread(target=spark.run, daemon=True).start()
    while not spark.started:
        time.sleep(.02)
    client = link.SparkClient(f"http://127.0.0.1:{number}", "read-test-token", BASE)
    for _ in range(3):  # one connection serves all of these
        assert client.fetch("GET", "/notebook/camera/frame")[:2] == (200, b"picture")
    assert len(client._spare) == 1
    client._spare[0][2].sock.shutdown(socket.SHUT_RDWR)  # Spark closed it meanwhile
    assert client.fetch("GET", "/notebook/camera/frame")[0] == 200 and client.fetch("GET", "/notebook/none")[0] == 404
    resp = client.stream("GET", "/notebook/camera/live", None, {"X-Pine-Live": "1"})
    began, seen = time.monotonic(), b""
    while seen.count(b"picture") < 5:
        seen += resp.read1(1 << 16)
    assert time.monotonic() - began < 2
    resp.connection.close()
    resp.close()
    assert gone.wait(8), "the camera is still being read"
    spark.should_exit = True


def test_pinecam_is_asked_with_its_key_and_tells_when_it_is_away(config, tmp_path):
    asked, gone = [], threading.Event()

    class Cam(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers.get("Authorization")))
            if "live" in self.path:
                self.send_response(200)
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b"--pinecam\r\nContent-Type: image/jpeg\r\nContent-Length: 7\r\n\r\npicture\r\n")
                        time.sleep(.03)
                except OSError:
                    gone.set()
                return
            self.send_response(200 if "frame" in self.path or "clip" in self.path else 503)
            self.end_headers()
            self.wfile.write(b"picture" if "frame" in self.path else b"film")

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Cam)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (tmp_path / "pinecam_feed_key").write_text("secret\n")
    config.pinecam_url, config.pinecam_status_dir = f"http://127.0.0.1:{server.server_port}", str(tmp_path)
    with TestClient(create_app(config, start_worker=False, mount_mcp=False)) as web:
        assert web.get(CAM + "/frame").status_code == 401
        assert web.get(CAM + "/frame", headers=READER).content == b"picture"
        assert web.get(CAM + "/clip?seconds=3", headers=READER).content == b"film"
        assert web.get(CAM + "/clip?seconds=90", headers=READER).status_code == 422
        assert asked == [("/frame.jpg", "Bearer secret"), ("/clip.mp4?seconds=3", "Bearer secret")]
        assert web.get(CAM + "/live", headers=READER).status_code == 426  # an older PineLink would wait for its end
        stream_through_pinelink(web.app, gone)
        server.shutdown()
        server.server_close()
        away = web.get(CAM + "/frame", headers=READER)
        assert away.status_code == 503 and "secret" not in away.text and "PineCam" in away.json()["detail"]
