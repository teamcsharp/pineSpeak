"""Restore a recorded deployment without deleting recordings, transcripts or the database."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser()
parser.add_argument("manifest",nargs="?",default=str(ROOT/"runtime/last-deployment.json"))
parser.add_argument("--deployment-failure",action="store_true")
args=parser.parse_args()
manifest=json.loads(Path(args.manifest).read_text())
def run(*cmd):
    subprocess.run(cmd,check=True)
# Refuse to overwrite modifications made after deployment.
clip_changed=False
for name,item in manifest["files"].items():
    path=Path(name)
    if path.exists() and item.get("after"):
        now=hashlib.sha256(path.read_bytes()).hexdigest()
        before=hashlib.sha256(Path(item["backup"]).read_bytes()).hexdigest() if item.get("backup") else None
        if "/reSpeaker_Clip/" in name and now==item["after"] and now!=before:
            clip_changed=True
        if now not in (item["after"],before):
            raise RuntimeError("File changed since deployment; review manually: "+name)
subprocess.run(["sudo","-n","systemctl","stop","pinespeak.service"],check=False)
if manifest["pinespeak_enabled"]!="enabled":
    subprocess.run(["sudo","-n","systemctl","disable","pinespeak.service"],check=False)
for name,item in manifest["files"].items():
    if item["existed"]:
        if name.startswith("/etc/systemd/"):
            run("sudo","-n","install","-o","root","-g","root","-m","644",item["backup"],name)
        else:
            Path(name).write_bytes(Path(item["backup"]).read_bytes())
    else:
        run("sudo","-n","rm","-f","--",name)
run("sudo","-n","systemctl","daemon-reload")
# Restoring Python source requires the existing Clip process to reload it.
if clip_changed:
    run("sudo","-n","systemctl","restart","respeaker.service")
if manifest["pinespeak_active"]=="active":
    run("sudo","-n","systemctl","start","pinespeak.service")
if manifest["old_sync_enabled"]=="enabled":
    run("sudo","-n","systemctl","enable","respeaker-sync.service")
if manifest["old_sync_active"]=="active":
    run("sudo","-n","systemctl","start","respeaker-sync.service")
print("Restored recorded service and integration state; PineSpeak data retained.")
