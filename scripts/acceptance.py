"""Live read-only interface checks plus a private synthetic inference pipeline."""
import asyncio
import dataclasses
import json
import subprocess
import tempfile
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from pinespeak.config import Config
from pinespeak.store import Store
from pinespeak.worker import Worker

ROOT=Path(__file__).resolve().parents[1]
token=(ROOT/"runtime/clients/spark-reader.token").read_text().strip()
base="http://127.0.0.1:8179"
headers={"Authorization":"Bearer "+token}
results={}
with httpx.Client(base_url=base,headers=headers,timeout=15,trust_env=False) as client:
    entries=client.get("/api/v1/pinespeak/entries").json()
    results["live_recordings"]=entries["total"]
    assert entries["total"]>=12
    rid=next(row["id"] for row in entries["items"] if row["audio_available"])
    r=client.get("/api/v1/pinespeak/recordings/"+rid+"/audio",headers={"Range":"bytes=0-15"})
    assert r.status_code==206 and len(r.content)==16
    results["live_range_audio"]="passed"
    with client.stream("GET","/api/v1/pinespeak/events/stream") as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith("id:"):
                results["live_sse"]="passed"
                break
    assert httpx.get(base+"/api/v1/pinespeak/entries",trust_env=False).status_code==401
    results["anonymous_access"]="denied"

code="""import sys,json,urllib.request
token=sys.stdin.read().strip()
req=urllib.request.Request('http://127.0.0.1:8179/api/v1/pinespeak/entries?limit=1',
    headers={'Authorization':'Bearer '+token})
with urllib.request.urlopen(req,timeout=10) as r:
 data=json.load(r)
 print(json.dumps({'consumer':'spark-agent','recordings':data['total'],'received_entry':bool(data['items'])}))
"""
consumer=json.loads(subprocess.check_output(["docker","exec","-i","spark-agent","python","-c",code],input=token.encode()))
assert consumer["received_entry"]
results["pinebox_consumer"]=consumer

async def protocol():
    async with streamablehttp_client("http://10.89.1.246:8179/mcp",headers=headers) as (r,w,_):
        async with ClientSession(r,w) as session:
            await session.initialize()
            tools=await session.list_tools()
            result=await session.call_tool("pinespeak_get_latest_entry",{})
            assert not result.isError
            await session.read_resource("pinespeak://entries/latest")
            blocked=await session.call_tool("pinespeak_sync_device",{})
            assert blocked.isError
            results["live_mcp"]={"tools":len(tools.tools),"read":"passed","device_scope":"denied"}
    # Exercise real FFmpeg -> existing Whisper -> atomic artifact -> durable completion.
    with tempfile.TemporaryDirectory(prefix="pinespeak-acceptance-") as tmp:
        tmp=Path(tmp)
        cfg=dataclasses.replace(Config.load(),data_dir=tmp/"data",recordings_dir=tmp/"audio",
            legacy_transcripts_dir=tmp/"legacy",scheduler=False,legacy_scheduler=False)
        audio=cfg.recordings_dir/"test-device"/"synthetic"/"synthetic.ogg"
        audio.parent.mkdir(parents=True)
        subprocess.run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i","anullsrc=r=16000:cl=mono",
                        "-t","1","-c:a","libopus",str(audio)],check=True)
        store=Store(cfg.data_dir/"test.sqlite")
        worker=Worker(cfg,store)
        try:
            info=await asyncio.to_thread(worker.media.inspect,audio)
            store.index(info)
            job=worker.queue_transcription(store.get(info["id"]))
            await worker.execute(store.claim())
            state=store.job(job["id"])["state"]
            assert state=="completed",store.job(job["id"])["error"]
            assert worker.media.artifact(job).exists()
            assert store.events()["items"][-1]["event"]=="transcription.completed"
            results["real_whisper_pipeline"]="completed in isolated temporary repository"
        finally:
            await worker.close()
asyncio.run(protocol())
(ROOT/"docs").mkdir(exist_ok=True)
(ROOT/"docs/acceptance-results.json").write_text(json.dumps(results,indent=2))
print(json.dumps(results,indent=2))
