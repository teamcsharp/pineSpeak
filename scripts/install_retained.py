"""Deploy PineSpeak with the established scheduler retained and device writes disabled."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pinespeak.media import atomic_json
def run(*args):
    subprocess.run(args,check=True)
runtime=ROOT/"runtime";runtime.mkdir(exist_ok=True,mode=0o700);runtime.chmod(0o700)
data=ROOT/"data";data.mkdir(exist_ok=True,mode=0o700);data.chmod(0o700)
if subprocess.run(["systemctl","is-active","pinespeak.service"],capture_output=True,text=True).stdout.strip()=="active":
    raise RuntimeError("PineSpeak is already active; use documented upgrade procedure")
with socket.socket() as probe:
    probe.bind(("0.0.0.0",8179))
atomic_json(runtime/"config.json",{"scheduler":False,"legacy_scheduler":True,"device_operations":False})
clients=runtime/"clients.json"
existing=json.loads(clients.read_text()) if clients.exists() else {}
if "operator" not in existing:
    run(str(ROOT/".venv/bin/pinespeak"),"client","operator","--scopes","read,write")
if "spark-reader" not in existing:
    run(str(ROOT/".venv/bin/pinespeak"),"client","spark-reader")
run(str(ROOT/".venv/bin/pinespeak"),"import")
unit=(ROOT/"services/pinespeak.service").read_text()
unit=unit.replace("Conflicts=respeaker-sync.service\n","")
target=runtime/"pinespeak-retained.service";target.write_text(unit)
run("sudo","-n","install","-m","644",str(target),"/etc/systemd/system/pinespeak.service")
run("sudo","-n","systemctl","daemon-reload")
run("sudo","-n","systemctl","enable","--now","pinespeak.service")
for _ in range(30):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8179/healthz",timeout=2) as r:
            if json.load(r).get("status")=="ok":
                print("PineSpeak is healthy. Existing ReSpeaker, Whisper and sync services remain untouched.")
                break
    except Exception:
        pass
    time.sleep(1)
else:
    raise RuntimeError("New PineSpeak service failed health check; inspect journalctl -u pinespeak")
