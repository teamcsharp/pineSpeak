"""Idempotent Spark deployment. Stops only the legacy scheduler; never installs models."""
import hashlib
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pinespeak.config import Config
from pinespeak.media import atomic_json
from prepare_sdk import prepare

def run(*args,**kw):
    return subprocess.run(args,check=True,**kw)

def state(unit,verb):
    return subprocess.run(["systemctl",verb,unit],capture_output=True,text=True).stdout.strip()

def health():
    with urllib.request.urlopen("http://127.0.0.1:8179/healthz",timeout=3) as r:
        return json.load(r).get("status")=="ok"

def main():
    def observe():
        with urllib.request.urlopen("http://127.0.0.1:5000/api/status",timeout=75) as response:
            result=json.load(response)
        if not result.get("ok"):
            raise RuntimeError("Clip status failed")
        return result.get("data",{})
    if not (ROOT/".venv/bin/pinespeak").exists():
        raise RuntimeError("Create the virtual environment and install .[test] first")
    for name in ("ffmpeg","ffprobe","systemctl"):
        if not shutil.which(name):
            raise RuntimeError("Missing prerequisite: "+name)
    for unit in ("respeaker.service","whisper.service"):
        if state(unit,"is-active")!="active":
            raise RuntimeError("Required existing service is not active: "+unit)
    previous=state("pinespeak.service","is-active")
    if previous!="active":
        with socket.socket() as probe:
            probe.bind(("0.0.0.0",8179))
    patches=prepare()
    # Observe current recording state before restarting its sole Bluetooth owner.
    status=observe()
    if status.get("sync") or ((status.get("state")!="IDLE" or status.get("recording"))):
        raise RuntimeError("Clip is busy or unavailable. Deployment has not changed live services; retry when idle.")
    runtime=ROOT/"runtime";runtime.mkdir(mode=0o700,exist_ok=True);runtime.chmod(0o700)
    data=ROOT/"data";data.mkdir(mode=0o700,exist_ok=True);data.chmod(0o700)
    config_file=runtime/"config.json"
    if not config_file.exists():
        atomic_json(config_file,{"scheduler":True})
    config=Config.load()
    clients=json.loads(config.clients_file.read_text()) if config.clients_file.exists() else {}
    if "operator" not in clients:
        run(str(ROOT/".venv/bin/pinespeak"),"client","operator","--scopes","read,write")
    if "spark-reader" not in clients:
        run(str(ROOT/".venv/bin/pinespeak"),"client","spark-reader")
    run(str(ROOT/".venv/bin/pinespeak"),"import")
    backup=runtime/"deployments"/str(time.time_ns());backup.mkdir(parents=True,mode=0o700)
    manifest={"backup_dir":str(backup),"old_sync_active":state("respeaker-sync.service","is-active"),
              "old_sync_enabled":state("respeaker-sync.service","is-enabled"),"files":{},
              "pinespeak_active":previous,"pinespeak_enabled":state("pinespeak.service","is-enabled")}
    def backup_file(path,content=None):
        path=Path(path);item={"existed":path.exists()}
        if path.exists():
            save=backup/(str(len(manifest["files"]))+"-"+path.name)
            shutil.copy2(path,save);item["backup"]=str(save)
        if content is not None:
            item["after"]=hashlib.sha256(content.encode()).hexdigest()
        manifest["files"][str(path)]=item
    for filename,patch in patches.items():
        if hashlib.sha256(Path(filename).read_bytes()).hexdigest()!=patch["before"]:
            raise RuntimeError("SDK changed while preparing deployment")
        backup_file(filename,Path(patch["staged"]).read_text())
    unit=Path("/etc/systemd/system/pinespeak.service")
    backup_file(unit,(ROOT/"services/pinespeak.service").read_text())
    override=Path("/etc/systemd/system/respeaker.service.d/pinespeak.conf")
    override_content="""[Service]
ExecStart=
ExecStart=/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests/.venv/bin/python -u tools/clip-web.py --host 127.0.0.1 --port 5000 --transport ble
"""
    backup_file(override,override_content)
    integration=(ROOT/"integrations/pine-client.html").read_text()
    ui_updates={}
    for tree in (Path("/home/ehm_eckx/PineStack"),Path("/home/ehm_eckx/pinevoice-stack/spark-agent")):
        for relative in ("desktop/renderer/index.html","frontend/pages/control_panel.html"):
            path=tree/relative
            if path.exists():
                content=path.read_text()
                start=content.find("<!-- PINESPEAK INTEGRATION START -->")
                if start>=0:
                    end=content.index("<!-- PINESPEAK INTEGRATION END -->",start)+len("<!-- PINESPEAK INTEGRATION END -->")
                    content=content[:start]+content[end:]
                if "</body>" not in content:
                    raise RuntimeError("Pine UI template changed")
                content=content.replace("</body>",integration+"\n</body>",1)
                backup_file(path,content);ui_updates[path]=content
    desired_config=json.loads(config_file.read_text())
    desired_config.update({"scheduler":True,"legacy_scheduler":False,"device_operations":True})
    desired_config_text=json.dumps(desired_config,ensure_ascii=False,indent=2)
    backup_file(config_file,desired_config_text)
    atomic_json(backup/"manifest.json",manifest)
    atomic_json(runtime/"last-deployment.json",manifest)
    try:
        # Once the old worker has stopped, no independent scheduler can overlap.
        run("sudo","-n","systemctl","stop","respeaker-sync.service")
        run("sudo","-n","systemctl","disable","respeaker-sync.service")
        if previous=="active":
            run("sudo","-n","systemctl","stop","pinespeak.service")
        # Recheck after stopping scheduler, before any Clip process restart.
        status=observe()
        if status.get("sync") or ((status.get("recording") or status.get("state")!="IDLE")):
            raise RuntimeError("Clip became busy; reverting scheduler change")
        for filename,patch in patches.items():
            Path(filename).write_bytes(Path(patch["staged"]).read_bytes())
        run("sudo","-n","install","-m","644",str(ROOT/"services/pinespeak.service"),str(unit))
        run("sudo","-n","mkdir","-p",str(override.parent))
        override_temp=backup/"pinespeak-clip.conf";override_temp.write_text(override_content)
        run("sudo","-n","install","-m","644",str(override_temp),str(override))
        run("sudo","-n","systemctl","daemon-reload")
        run("sudo","-n","systemctl","restart","respeaker.service")
        config_file.write_text(desired_config_text)
        run("sudo","-n","systemctl","enable","--now","pinespeak.service")
        for _ in range(30):
            try:
                if health():break
            except Exception:pass
            time.sleep(1)
        else:
            raise RuntimeError("PineSpeak did not become healthy")
        for path,content in ui_updates.items():
            path.write_text(content)
        descriptor=urllib.request.urlopen("http://127.0.0.1:8179/.well-known/pinespeak.json",timeout=5).read()
        (ROOT/"integrations/service.json").write_bytes(descriptor)
        print("PineSpeak deployed; source and service rollback manifest:",backup/"manifest.json")
    except BaseException:
        run(sys.executable,str(ROOT/"scripts/rollback.py"),str(backup/"manifest.json"),"--deployment-failure")
        raise

if __name__=="__main__":
    main()
