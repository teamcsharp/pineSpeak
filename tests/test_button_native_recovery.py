"""Actual Python button-event producer -> actual native controller regression.

Only synthetic journals, temporary SQLite, fake focus and an in-memory clipboard
are used. No network, device commands, physical capture, or system clipboard.
"""
import asyncio
import json
import subprocess

import httpx
from pathlib import Path

from pinespeak.config import Config
from pinespeak.worker import Worker

from test_button_link import fixture, complete, SID, SID2

ROOT = Path(__file__).resolve().parents[1]
NODE = r"""
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs');
const {LiveLink}=require('./integrations/pinespeak-live-link.cjs');
(async()=>{
 const cases=JSON.parse(fs.readFileSync(0,'utf8')),results=[];
 for(const scenario of cases){
  let now=scenario.start.expires_at*1000-15000,focus='currently-focused-field',response=null;
  const clipboard=[],insertions=[],posts=[];
  const native={
   capability:()=>({supported:true,reason:''}),prepare:async()=>{},cancel:()=>{},
   probe:async()=>focus?{ok:true,editable:true,target:focus,point:{x:40,y:30}}:{ok:false},
   insert:async(target,text)=>{insertions.push({target,text});return {ok:true};}
  };
  const link=new LiveLink({
   get:async route=>{assert.ok(route.startsWith('/api/pinespeak/button-link/'+scenario.start.id+'/events?after='));assert.ok(response);return response;},
   post:async(route,body)=>{
    posts.push(route);
    if(route==='/api/pinespeak/button-link/start')return scenario.start;
    if(route.endsWith('/heartbeat'))return {closed:false,state:'armed'};
    if(route.endsWith('/stop'))return {closed:true,state:'closed'};
    throw Error('Unexpected synthetic POST '+route);
   },
   native,clipboard:{writeText:text=>clipboard.push(text)},
   clock:()=>now,schedule:()=>1,cancel:()=>{}
  });
  await link.setEnabled(true);
  for(const action of scenario.actions){
   response=action.page;
   if(Object.hasOwn(action,'focus'))focus=action.focus;
   now=Math.max(now,Number(response.server_time)*1000);
   await link.tick();
   assert.deepEqual(clipboard,action.expected,scenario.name+': '+action.name+' clipboard');
   assert.equal(insertions.length,0,scenario.name+': '+action.name+' must not infer a text field');
   if(action.expected_progress)assert.equal(link.status().progress,action.expected_progress);
  }
  results.push({name:scenario.name,clipboard_writes:clipboard.length,insertions:insertions.length,enabled:link.status().enabled});
  await link.stop();
 }
 console.log(JSON.stringify(results));
})().catch(error=>{console.error(error);process.exitCode=1;});
"""


def run_native(cases):
    result = subprocess.run(["node", "-e", NODE], input=json.dumps(cases),
                            text=True, capture_output=True, cwd=ROOT, timeout=20)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


async def build_recovered_then_next(tmp_path):
    link, live, journal, store = await fixture(tmp_path)
    try:
        start = await link.start("pinebox", "cross-boundary-computer")
        journal.add("recording.started")
        await link.poll(link.current)
        journal.add("recording.stopped")
        await link.poll(link.current)
        text = "Recovered exact words.\nNo field was pinned.\n"
        complete(store, SID, text)
        await link.poll(link.current)
        journal.connected = False
        await link.poll(link.current)
        first = link.events(start["id"], "pinebox", 0)
        # This is precisely the original failure: the desktop never got a start.
        assert not any(e["event"] == "recording.started" for e in first["items"])
        finals = [e for e in first["items"] if e["event"] == "transcript.final"]
        assert finals
        # The established producer normalizes ASR whitespace. Native recovery
        # must preserve its exact final payload, not re-normalize it again.
        text = finals[-1]["payload"]["text"]
        assert text == "Recovered exact words.\nNo field was pinned."
        actions = [
            {"name": "first desktop poll after reset", "page": first, "expected": [text]},
            {"name": "duplicate identical response", "page": first, "expected": [text]},
        ]
        cursor = first["next_cursor"]
        journal.connected = True
        await link.poll(link.current)
        journal.connected = False
        await link.poll(link.current)
        replay = link.events(start["id"], "pinebox", cursor)
        assert any(e["event"] == "transcript.final" for e in replay["items"])
        actions.append({"name": "new-id reset replay", "page": replay, "expected": [text]})
        cursor = replay["next_cursor"]
        journal.connected = True
        await link.poll(link.current)
        journal.add("recording.started", SID2)
        await link.poll(link.current)
        journal.add("recording.stopped", SID2)
        await link.poll(link.current)
        next_text = "The next rapid recording still works."
        complete(store, SID2, next_text)
        await link.poll(link.current)
        next_page = link.events(start["id"], "pinebox", cursor)
        actions.append({"name": "next rapid capture", "page": next_page, "focus": None,
                        "expected": [text, next_text]})
        return {"name": "reset recovery and next capture", "start": start, "actions": actions}
    finally:
        await link.close()
        await live.close()


async def build_older_after_newer(tmp_path):
    link, live, journal, store = await fixture(tmp_path)
    try:
        start = await link.start("pinebox", "cross-boundary-computer")
        journal.add("recording.started")
        await link.poll(link.current)
        journal.add("recording.stopped")
        await link.poll(link.current)
        journal.connected = False
        await link.poll(link.current)
        first = link.events(start["id"], "pinebox", 0)
        assert not any(e["event"] == "transcript.final" for e in first["items"])
        cursor = first["next_cursor"]
        journal.connected = True
        await link.poll(link.current)
        journal.add("recording.started", SID2)
        await link.poll(link.current)
        journal.add("recording.stopped", SID2)
        await link.poll(link.current)
        text = "Newest spoken block must stay on the clipboard."
        complete(store, SID2, text)
        await link.poll(link.current)
        newer = link.events(start["id"], "pinebox", cursor)
        cursor = newer["next_cursor"]
        complete(store, SID, "Older processing finished later.")
        await link.poll(link.current)
        older = link.events(start["id"], "pinebox", cursor)
        assert any(e["event"] == "transcript.final" for e in older["items"])
        return {"name": "older recovery cannot overwrite newer", "start": start, "actions": [
            {"name": "old start lost before desktop saw it", "page": first, "expected": []},
            {"name": "newer capture completes first", "page": newer, "focus": None, "expected": [text]},
            {"name": "older final arrives later", "page": older, "expected": [text]},
        ]}
    finally:
        await link.close()
        await live.close()


async def build_outside_watch(tmp_path):
    link, live, journal, store = await fixture(tmp_path)
    try:
        journal.state = "RECORDING"
        journal.add("recording.started")
        start = await link.start("pinebox", "cross-boundary-computer")
        journal.add("recording.stopped")
        journal.state = "IDLE"
        await link.poll(link.current)
        complete(store, SID, "Outdoor words belong only in saved History.")
        await link.poll(link.current)
        page = link.events(start["id"], "pinebox", 0)
        assert not any(e["event"] == "transcript.final" for e in page["items"])
        return {"name": "pre-existing outdoor recording excluded", "start": start, "actions": [
            {"name": "unseen capture cannot recover", "page": page, "expected": []},
        ]}
    finally:
        await link.close()
        await live.close()


async def build_expired_proof(tmp_path):
    link, live, journal, store = await fixture(tmp_path)
    link.PROCESSING_SECONDS = .1
    try:
        start = await link.start("pinebox", "cross-boundary-computer")
        journal.add("recording.started")
        await link.poll(link.current)
        journal.add("recording.stopped")
        await link.poll(link.current)
        complete(store, SID, "Expired capture stays in saved History.")
        await link.poll(link.current)
        journal.connected = False
        await link.poll(link.current)
        await asyncio.sleep(.15)
        page = link.events(start["id"], "pinebox", 0)
        return {"name": "expired recovery window excluded", "start": start, "actions": [
            {"name": "expired queued transcript cannot recover", "page": page, "expected": []},
        ]}
    finally:
        await link.close()
        await live.close()



async def build_roaming_inventory(tmp_path,observed_start=False,resumed=False):
    link,live,journal,store=await fixture(tmp_path)
    config=Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",tmp_path/"clients.json",scheduler=True)
    worker=Worker(config,store)
    worker.live_link=live
    worker.button_link=link
    link.worker=worker
    live.worker=worker
    inventory=[]
    async def status():
        if not journal.connected:raise RuntimeError("Synthetic away")
        return {"state":journal.state}
    async def sessions():return [dict(item) for item in inventory]
    worker.clip.status=status
    worker.clip.sessions=sessions
    resume_requests=[]
    if resumed:
        original=journal.__call__
        async def transport(request):
            if request.method=="POST":
                if request.url.path.endswith("/revoke"):
                    return httpx.Response(200,json={"ok":True})
                assert request.url.path=="/api/button-events/resume-observation"
                resume_requests.append(json.loads(request.content))
                return httpx.Response(200,json={"ok":True,"session_id":SID,
                    "connection_epoch":journal.connection_epoch,"cursor":len(journal.events)})
            response=await original(request)
            return httpx.Response(200,json={**response.json(),"session_id":SID,
                                          "continuity_resume_supported":True})
        await link.client.aclose()
        link.client=httpx.AsyncClient(base_url="http://fixture",transport=httpx.MockTransport(transport))
    try:
        start=await link.start("pinebox","cross-boundary-computer")
        assert await worker.discover()
        await link.poll(link.current)
        baseline=link.events(start["id"],"pinebox",0)
        cursor=baseline["next_cursor"]
        actions=[{"name":"stable inventory baseline","page":baseline,"expected":[]}]
        if observed_start:
            journal.add("recording.started")
            journal.state="RECORDING"
            await link.poll(link.current)
            recording=link.events(start["id"],"pinebox",cursor)
            cursor=recording["next_cursor"]
            actions.append({"name":"observed physical start","page":recording,"expected":[]})
        journal.connected=False
        await link.poll(link.current)
        away=link.events(start["id"],"pinebox",cursor)
        cursor=away["next_cursor"]
        actions.append({"name":"capture crosses connection gap","page":away,"expected":[]})
        if resumed:
            journal.connected=True
            journal.connection_epoch+=1
            await link.poll(link.current)
            resumed_page=link.events(start["id"],"pinebox",cursor)
            cursor=resumed_page["next_cursor"]
            assert len(resume_requests)==1
            assert any(event["event"]=="capture.pending" and event["payload"].get("recording")
                       for event in resumed_page["items"])
            actions.append({"name":"same recording resumes on return","page":resumed_page,"expected":[]})
            journal.add("recording.stopped")
            journal.state="IDLE"
            await link.poll(link.current)
            stopped=link.events(start["id"],"pinebox",cursor)
            cursor=stopped["next_cursor"]
            actions.append({"name":"real stop after resumed observation","page":stopped,"expected":[]})
        # ASR can finish before the next proven inventory; it must be revisited
        # only for this active lease, with a single authoritative proof.
        item={"id":SID,"files":1,"size":10}
        inventory.append(item)
        store.session(SID,item,state="complete")
        text="Words retained across a roaming gap." if observed_start else "A whole offline block returns to this computer."
        complete(store,SID,text)
        await link.poll(link.current)
        waiting=link.events(start["id"],"pinebox",cursor)
        cursor=waiting["next_cursor"]
        assert not any(event["event"]=="transcript.final" for event in waiting["items"])
        actions.append({"name":"verified audio still waits for complete return inventory","page":waiting,"expected":[]})
        if not journal.connected:
            journal.connection_epoch+=1
        journal.connected=True
        journal.state="IDLE"
        assert await worker.discover()
        assert worker.inventory_receipt["sequence"]==2
        await link.poll(link.current)
        returned=link.events(start["id"],"pinebox",cursor)
        cursor=returned["next_cursor"]
        final=[event for event in returned["items"] if event["event"]=="transcript.final"]
        assert final and final[-1]["payload"]["clipboard_only"] is True
        expected_basis="observed_start" if observed_start else "inventory_delta"
        assert final[-1]["payload"]["continuity_capture"]["basis"]==expected_basis
        assert "observed_capture" not in final[-1]["payload"]
        actions.extend([
            {"name":"return inventory proves clipboard-only capture","page":returned,"expected":[text]},
            {"name":"duplicate roaming final","page":returned,"expected":[text]},
        ])
        journal.connected=False
        await link.poll(link.current)
        replay=link.events(start["id"],"pinebox",cursor)
        actions.append({"name":"another gap replays without duplicate copy","page":replay,"expected":[text]})
        return {"name":"roaming "+expected_basis+(" resumed" if resumed else ""),"start":start,"actions":actions}
    finally:
        await link.close()
        await live.close()
        await worker.close()



async def build_roaming_ordering(tmp_path,ambiguous=False):
    link,live,journal,store=await fixture(tmp_path)
    config=Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",tmp_path/"clients.json",scheduler=True)
    worker=Worker(config,store)
    worker.live_link=live
    worker.button_link=link
    link.worker=worker
    live.worker=worker
    inventory=[]
    async def status():return {"state":"IDLE"}
    async def sessions():return [dict(item) for item in inventory]
    worker.clip.status=status
    worker.clip.sessions=sessions
    sid3="00000000000073"
    try:
        start=await link.start("pinebox","cross-boundary-computer")
        assert await worker.discover()
        await link.poll(link.current)
        baseline=link.events(start["id"],"pinebox",0)
        cursor=baseline["next_cursor"]
        actions=[{"name":"known empty inventory","page":baseline,"expected":[],"focus":None}]
        if ambiguous:
            journal.add("recording.started",sid3)
            await link.poll(link.current)
            started=link.events(start["id"],"pinebox",cursor)
            cursor=started["next_cursor"]
            actions.append({"name":"one capture has a witnessed start","page":started,"expected":[]})
        journal.connected=False
        await link.poll(link.current)
        gap=link.events(start["id"],"pinebox",cursor)
        cursor=gap["next_cursor"]
        actions.append({"name":"offline gap","page":gap,"expected":[]})
        gap_order=link.current["gap_order_event_id"]
        journal.connected=True
        journal.connection_epoch+=1
        await link.poll(link.current)
        returned=link.events(start["id"],"pinebox",cursor)
        cursor=returned["next_cursor"]
        actions.append({"name":"connected before inventory finishes","page":returned,"expected":[]})
        newer_text="Keep these newer live words on the clipboard."
        owned_text="The observed-start capture remains owned."
        if not ambiguous:
            item={"id":SID2,"files":1,"size":10}
            inventory.append(item)
            store.session(SID2,item,state="complete")
            journal.add("recording.started",SID2)
            journal.add("recording.stopped",SID2)
            await link.poll(link.current)
            complete(store,SID2,newer_text)
            await link.poll(link.current)
            newer=link.events(start["id"],"pinebox",cursor)
            cursor=newer["next_cursor"]
            newer_final=next(event for event in newer["items"] if event["event"]=="transcript.final")
            assert newer_final["payload"]["observed_capture"]["start_event_id"]>gap_order
            actions.append({"name":"newer live capture copies first","page":newer,"expected":[newer_text]})
        for sid in ([SID,SID2,sid3] if ambiguous else [SID]):
            item={"id":sid,"files":1,"size":10}
            inventory.append(item)
            store.session(sid,item,state="complete")
            complete(store,sid,owned_text if sid==sid3 else "Offline words saved for explicit History copying.")
        assert await worker.discover()
        await link.poll(link.current)
        final_page=link.events(start["id"],"pinebox",cursor)
        cursor=final_page["next_cursor"]
        finals=[event for event in final_page["items"] if event["event"]=="transcript.final"]
        if ambiguous:
            assert [event["payload"]["session_id"] for event in finals]==[sid3]
            assert any(event["event"]=="watch.notice" and event["payload"]==
                       {"reason":"history_only_ambiguous_batch","count":2} for event in final_page["items"])
            assert all(store.get("r"+sid)["machine_text"] for sid in (SID,SID2,sid3))
            expected=[owned_text]
            actions.append({"name":"unknown batch stays History-only; known capture copies",
                            "page":final_page,"expected":expected})
        else:
            assert len(finals)==1 and finals[0]["payload"]["session_id"]==SID
            assert finals[0]["payload"]["continuity_capture"]["order_event_id"]==gap_order
            expected=[newer_text]
            actions.append({"name":"older offline discovery preserves newer clipboard",
                            "page":final_page,"expected":expected,"expected_progress":"Earlier recording saved"})
        assert await worker.discover()
        await link.poll(link.current)
        repeated=link.events(start["id"],"pinebox",cursor)
        assert not any(event["event"]=="transcript.final" for event in repeated["items"])
        actions.append({"name":"repeated inventory never recopies","page":repeated,"expected":expected})
        return {"name":"ambiguous offline batch" if ambiguous else "late offline clipboard order",
                "start":start,"actions":actions}
    finally:
        await link.close()
        await live.close()
        await worker.close()


def test_actual_inventory_order_preserves_newer_clipboard_and_ambiguous_history(tmp_path):
    async def build():
        return [
            await build_roaming_ordering(tmp_path/"late"),
            await build_roaming_ordering(tmp_path/"batch",ambiguous=True),
        ]
    result=run_native(asyncio.run(build()))
    assert [item["clipboard_writes"] for item in result]==[1,1]
    assert all(item["insertions"]==0 and item["enabled"] for item in result)

def test_actual_worker_inventory_and_button_pages_drive_roaming_native(tmp_path):
    async def build():
        return [
            await build_roaming_inventory(tmp_path/"observed",observed_start=True),
            await build_roaming_inventory(tmp_path/"offline"),
            await build_roaming_inventory(tmp_path/"resumed",observed_start=True,resumed=True),
        ]
    result=run_native(asyncio.run(build()))
    assert [item["clipboard_writes"] for item in result]==[1,1,1]
    assert all(item["insertions"]==0 for item in result)

def test_actual_backend_pages_drive_native_clipboard_recovery(tmp_path):
    async def build():
        return [
            await build_recovered_then_next(tmp_path / "recovery"),
            await build_older_after_newer(tmp_path / "ordering"),
            await build_outside_watch(tmp_path / "outdoor"),
            await build_expired_proof(tmp_path / "expired"),
        ]
    cases = asyncio.run(build())
    result = run_native(cases)
    assert [item["clipboard_writes"] for item in result] == [2, 1, 0, 0]
    assert all(item["insertions"] == 0 for item in result)
