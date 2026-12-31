"""PineNote's own notebook on this Mac: no Spark, no pendant, nothing that leaves the computer.

Started by the app with the folder of the notebook. It answers on this Mac only, tells the app where, and ends with it.
"""
import json
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main():
    home = Path(sys.argv[1])
    home.mkdir(parents=True, exist_ok=True)
    import uvicorn
    from pinespeak.api import create_app
    from pinespeak.config import Config
    from pinespeak.share import _mark

    nowhere = "http://127.0.0.1:9"  # nothing answers there: these belong to a PineNet
    clients = home / "clients.json"
    if not clients.exists():
        clients.write_text("{}")
    door = socket.socket()
    door.bind(("127.0.0.1", 0))
    at = f"http://127.0.0.1:{door.getsockname()[1]}"
    config = Config(data_dir=home / "data", recordings_dir=home / "recordings", legacy_transcripts_dir=home / "transcripts", clients_file=clients,
                    clip_url=nowhere, whisper_url=nowhere, ollama_url=nowhere, pinebox_url=nowhere, pinecam_url=nowhere, pinecam_status_dir=str(home), public_url=at,
                    title_model="", plan_model="", words_model="", scheduler=False, device_operations=False, library_folder="", voice_devices={},
                    font_dirs=(Path("/Library/Fonts"), Path("/System/Library/Fonts/Supplemental")))
    for folder in (config.data_dir, config.recordings_dir, config.legacy_transcripts_dir):
        folder.mkdir(parents=True, exist_ok=True)
    app = create_app(config, start_worker=False, mount_mcp=False)
    # The app's window is the only device, let in with a key made anew at each start. The door to the network stays shut.
    share, key = app.state.share, secrets.token_urlsafe(32)
    share.kept = {"on": True, "devices": [{"id": "thismac", "name": "This Mac", "added": time.time(), "used": time.time(), "mark": _mark(key)}]}

    async def shut():
        share.error = "This notebook stays on this Mac"
    share.start = share._open = shut

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=2))

    def follow():  # the app holds the other end; when it is gone, so is this
        sys.stdin.buffer.read()
        server.should_exit = True
        time.sleep(6)
        os._exit(0)
    threading.Thread(target=follow, daemon=True).start()

    def tell():
        while not server.started:
            time.sleep(0.03)
        print(json.dumps({"at": at, "key": "thismac." + key}), flush=True)
    threading.Thread(target=tell, daemon=True).start()
    server.run(sockets=[door])


if __name__ == "__main__":
    main()
