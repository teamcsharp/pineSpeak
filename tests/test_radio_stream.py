import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pinespeak import commands


def test_the_radio_is_passed_on_as_it_plays_and_let_go(tmp_path):
    asked, gone, status = [], threading.Event(), [200]

    class Station(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers.get("Authorization")))
            self.send_response(status[0])
            self.end_headers()
            try:
                while status[0] == 200:
                    self.wfile.write(b"music" * 400)
                    if gone.wait(.02):
                        return
            except OSError:
                gone.set()

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Station)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (tmp_path / "key").write_text("secret\n")
    file = tmp_path / "targets.json"
    center = commands.CommandCenter(None, file)
    with pytest.raises(commands.CommandError, match="not set up"):
        asyncio.run(center.radio())
    file.write_text(json.dumps({"targets": [{"id": "pinebox", "url": f"http://127.0.0.1:{server.server_port}/", "token_file": str(tmp_path / "key")}]}))

    async def listen():
        feed, got = await center.radio(), b""
        async for part in feed:
            got += part
            if len(got) > 6000:
                break
        await feed.aclose()
        return got
    assert asyncio.run(listen()).startswith(b"musicmusic") and asked == [("/stream.mp3", "Bearer secret")]
    assert gone.wait(5), "the station is still being listened to"
    status[0] = 503
    with pytest.raises(commands.CommandError, match="not on the air"):
        asyncio.run(center.radio())
    server.shutdown()
    with pytest.raises(commands.CommandError):
        file.write_text(json.dumps({"targets": [{"id": "pinebox", "url": "http://127.0.0.1:1"}]}))
        asyncio.run(center.radio())
