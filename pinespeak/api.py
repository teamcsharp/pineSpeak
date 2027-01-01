"""Versioned service interface; all private resources require scoped authentication."""
import asyncio
import json
import logging
import httpx
import re
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from fastapi import BackgroundTasks,FastAPI,HTTPException,Request,Depends,Query,Body,Path as RoutePath
from fastapi.responses import FileResponse,HTMLResponse,StreamingResponse,JSONResponse,Response
from pydantic import BaseModel,Field,ConfigDict,field_validator,StrictBool
from . import ink
from .config import Config
from .store import Store,StoreConflict
from .session_reference import validate_override
from .worker import Worker,DeviceUnavailable,DeviceDeleteError
from .live_link import LiveLink,LiveError
from .watch import WatchMode
from .ownwords import OwnWords
from .plans import Plans
from .rewrite import Rewriter
from . import reserve
from .titles import Titles
from .button_link import ButtonLink
from .nabu_dictation import ExternalDictationRouter
from .extraction import LatestExtraction, ExtractionError
from .integration import dictation_contract
from .auth import AuthMiddleware
from . import apps, notebook
from .casual import Casual
from .pendant_buttons import PendantButtons
from .firmware import FirmwareLog
from .share import Share, address_of
from .pendant_screen import PendantScreen
from .devices import Devices,listen
from .fonts import Library as FontLibrary

BASE="/api/v1/pinespeak"

class EntryPatch(BaseModel):
    model_config=ConfigDict(extra="forbid")
    edited_text: str|None=Field(default=None,max_length=200000)
    tags: list[str]|None=Field(default=None,max_length=100)
    favorite: bool|None=None
    projects: list[str]|None=Field(default=None,max_length=100)
    links: list[str]|None=Field(default=None,max_length=100)
    session_reference: str|None=Field(default=None,max_length=160)

    @field_validator("session_reference")
    @classmethod
    def valid_session_reference(cls,value):
        return validate_override(value)

class Transcribe(BaseModel):
    model_config=ConfigDict(extra="forbid")
    recording_id: str=Field(max_length=80)
    force: bool=False
    priority: int=Field(default=0,ge=-10,le=10)

class LiveStart(BaseModel):
    model_config=ConfigDict(extra="forbid")
    mode: Literal["dictation","clipboard"]="dictation"
    silence_seconds: float=Field(default=1.5,ge=.02,le=4,allow_inf_nan=False,strict=True)
    preempt_button: bool=False

class ButtonStart(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")
    silence_seconds: float=Field(default=1.5,ge=.02,le=4,allow_inf_nan=False,strict=True)

class SavedTags(BaseModel):
    model_config=ConfigDict(extra="forbid")
    tags: list[str]=Field(default_factory=list,max_length=60)

class HistoryTags(BaseModel):
    model_config=ConfigDict(extra="forbid")
    tags: list[str]=Field(default_factory=list,max_length=60)
    add_to_rules: bool=True

class VocabularyCorrection(BaseModel):
    model_config=ConfigDict(extra="forbid")
    wrong: str=Field(min_length=1,max_length=80)
    right: str=Field(min_length=1,max_length=80)
    history_id: str|None=Field(default=None,max_length=100)
    update_history: bool=True

class HistoryWakePoll(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")
    observer_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")

class ButtonClaim(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")

class ButtonStop(BaseModel):
    model_config=ConfigDict(extra="forbid")
    keep_wanted: bool=False

class LocalAsrRegister(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")
    available: bool=True
    model: str|None=Field(default=None,max_length=120)
    ms_per_audio_sec: float|None=Field(default=None,gt=0,le=60000)

class LocalAsrPoll(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")

class LocalAsrSubmit(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")
    job_id: str=Field(min_length=1,max_length=80)
    recording_id: str=Field(min_length=1,max_length=80)
    text: str=Field(max_length=200000)
    model: str|None=Field(default=None,max_length=120)
    elapsed_ms: float|None=Field(default=0.0,ge=0)
    ms_per_audio_sec: float|None=Field(default=None,gt=0,le=60000)

class ProfilerDelivery(BaseModel):
    model_config=ConfigDict(extra="forbid")
    session_id: str=Field(min_length=1,max_length=80,pattern=r"^[A-Za-z0-9_-]+$")
    client_received_at: float|None=None
    delivered_at: float|None=None
    probe_ms: float|None=Field(default=None,ge=0,le=60000)
    paste_ms: float|None=Field(default=None,ge=0,le=60000)
    delivery_mode: str|None=Field(default=None,max_length=40)
    client_name: str|None=Field(default=None,max_length=80)
    target_app: str|None=Field(default=None,max_length=400)

class WifiJoin(BaseModel):
    model_config=ConfigDict(extra="forbid")
    ssid: str=Field(min_length=1,max_length=64)
    password: str=Field(default="",max_length=128)
    server_ip: str|None=Field(default=None,max_length=64)
    auto: bool=True

class NabuModeUpdate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    mode: Literal["assistant","dictation"]
    device_id: str|None=Field(default=None,max_length=64)

class NabuActivity(BaseModel):
    model_config=ConfigDict(extra="forbid")
    phase: Literal["listening","pause","transcribing","empty","failed"]
    turn: int=Field(default=0,ge=0)
    quiet: float=Field(default=0,ge=0,le=60,allow_inf_nan=False)
    silence: float=Field(default=2.5,ge=0,le=60,allow_inf_nan=False)
    ran_out: bool=False
    at: float|None=Field(default=None,allow_inf_nan=False)

class ExternalDictationIngest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    text: str=Field(min_length=1,max_length=100000)
    source: Literal["nabu","live_link","quick_clipboard"]="nabu"
    device_id: str=Field(default="Nabu_09f8a8",max_length=64)
    inject: bool=True
    started_at: float|None=None
    asr_ms: float|None=Field(default=None,ge=0,le=120000)
    asr_model: str=Field(default="wyoming-whisper",max_length=64)
    dictation_id: str|None=Field(default=None,pattern=r"^[A-Za-z0-9_-]{8,60}$")

class ExternalDictationPoll(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_instance: str=Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")
    client_name: str|None=Field(default=None,max_length=80)
    idle_seconds: float|None=Field(default=None,ge=0,le=864000)
    after: int=Field(default=0,ge=0)
    can_insert: bool|None=None
    reminders: bool=False  # this PineLink can show them

class LiveSettings(BaseModel):
    model_config=ConfigDict(extra="forbid")
    silence_seconds: float=Field(ge=.02,le=4,allow_inf_nan=False,strict=True)

class DeviceSessionDelete(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirm: StrictBool
    session_id: str=Field(min_length=14,max_length=14,pattern=r"^[0-9]{14}$")

    @field_validator("confirm")
    @classmethod
    def explicitly_confirmed(cls,value):
        if value is not True:
            raise ValueError("Explicit confirmation is required")
        return value

class DestinationRegistration(BaseModel):
    model_config=ConfigDict(extra="forbid")
    id: str|None=Field(default=None,min_length=1,max_length=80,pattern=r"^[A-Za-z0-9_-]+$")
    name: str=Field(min_length=1,max_length=160)
    kind: Literal["pinebox","agent"]

    @field_validator("name")
    @classmethod
    def meaningful_name(cls,value):
        if not value.strip():
            raise ValueError("Destination name cannot be blank")
        return value.strip()

class DeliveryDraft(BaseModel):
    model_config=ConfigDict(extra="forbid")
    destination_id: str=Field(min_length=1,max_length=80,pattern=r"^[A-Za-z0-9_-]+$")
    recording_id: str|None=Field(default=None,min_length=1,max_length=80,pattern=r"^[A-Za-z0-9_-]+$")
    text: str=Field(min_length=1,max_length=100000)

    @field_validator("text")
    @classmethod
    def meaningful_text(cls,value):
        if not value.strip():
            raise ValueError("Draft text cannot be blank")
        return value

def create_app(config=None,start_worker=True,mount_mcp=True):
    config=config or Config.load()
    store=Store(config.data_dir/"pinespeak.sqlite3")
    worker=Worker(config,store)
    live=LiveLink(worker)
    worker.live_link=live
    button=ButtonLink(worker,live)
    worker.button_link=button
    nabu=ExternalDictationRouter(store)
    from .reminders import Due
    nabu.reminders=Due(store)
    worker.nabu_router=nabu
    extraction=LatestExtraction(worker)
    share=Share(config.data_dir,address_of(config.public_url))
    lock_handle=None
    mcp=None
    if mount_mcp:
        from .mcp_server import build_mcp
        mcp=build_mcp(config)
        mcp_app=mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        nonlocal lock_handle
        folder_task = None
        if start_worker:
            import fcntl
            lock_handle=(config.data_dir/"service.lock").open("a")
            try:
                fcntl.flock(lock_handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                lock_handle.close()
                raise RuntimeError("Another PineSpeak instance owns this repository")
            store.recover()
            for waiting in worker.commands.recover():
                worker.commands.start(waiting)
            # Imports are deliberately explicit during install, avoiding repeated startup scans.
            worker.task=asyncio.create_task(worker.run())
            screen.kick()
            titles.start()
            ownwords.start()
            await share.start()
            async def keep_page_folders():
                while True:
                    try:
                        await asyncio.to_thread(app.state.page_folders.sync_changed)
                    except Exception:
                        logging.getLogger(__name__).exception("Page folders could not be synchronized; retrying")
                    await asyncio.sleep(5)
            folder_task = asyncio.create_task(keep_page_folders())
        try:
            if mcp:
                async with mcp.session_manager.run():
                    yield
            else:
                yield
        finally:
            if folder_task:
                folder_task.cancel()
                with suppress(asyncio.CancelledError):
                    await folder_task
            await share.close()
            await titles.close()
            await ownwords.close()
            await plans.close()
            await screen.close()
            await extraction.close()
            await button.close()
            await live.close()
            await watch.close()
            await worker.close()
            if lock_handle:
                lock_handle.close()

    app=FastAPI(title="PineSpeak",version="0.1.0",lifespan=lifespan)
    app.state.store,app.state.worker,app.state.config=store,worker,config
    app.state.live_link=live
    app.state.button_link=button
    app.state.extraction=extraction
    app.state.share,share.app=share,app
    app.add_middleware(AuthMiddleware,config=config,store=store,share=share)

    def allow(scope,audit=True):
        def dependency(request:Request):
            client=request.state.client
            if scope not in client["scopes"]:
                store.audit(client["name"],request.method,request.url.path,"denied")
                raise HTTPException(403,"Permission required: "+scope)
            if audit and request.method!="GET":
                store.audit(client["name"],request.method,request.url.path)
            return client
        return dependency

    read=Depends(allow("read"))
    write=Depends(allow("write"))
    device=Depends(allow("device"))
    passive_device=Depends(allow("device",audit=False))

    def entry(rid):
        row=store.get(rid)
        if row is None or row.get("trashed"):
            raise HTTPException(404,"Entry not found")
        # Server paths are not part of the network contract.
        return {k:v for k,v in row.items() if k!="path"}

    def job(jid):
        row=store.job(jid)
        if row is None:
            raise HTTPException(404,"Job not found")
        return row

    gadgets=Devices(store,worker,nabu,worker.commands,config)
    screen=PendantScreen(store,config.data_dir/"pendant_screen",config.clip_url)
    titles=Titles(store,config.ollama_url,config.title_model,[*([reserve.Vllm(config.vllm_url)] if config.vllm_url else []),reserve.Processor()])
    plans=Plans(store,config.ollama_url,config.plan_model)
    watch=WatchMode(store,live,worker,screen,config.data_dir/"watch")
    speech=worker.casual=nabu.casual=Casual(store)
    buttons=PendantButtons(store,nabu,worker.commands,gadgets,watch,speech)
    button.on_press=buttons.pressed
    async def doing():
        return {"pendant":{**button.now(await button.look()),"marks":worker.parts.latest()},"nabu":nabu.step()}
    buttons.doing=doing
    buttons.music=button.music
    buttons.nabu_music=nabu.expect_music
    async def resting():
        now=await doing()
        return now["pendant"]["step"] not in ("listening","pause","transcribing") and now["nabu"]["step"] not in ("listening","pause","transcribing")
    rewriter=Rewriter(plans,config.vllm_url)
    ownwords=app.state.ownwords=OwnWords(store,plans,rewriter,config.words_model,resting)
    notebook.install(app,BASE,store,worker.commands,read,write,lambda pcm:worker.whisper.transcribe_pcm(pcm),FontLibrary(config.font_dirs,config.data_dir/"fonts"),
                     lambda rid:worker.media.audio(rid),config.library_folder,config.data_dir/"products",
                     lambda pid,actor:store.delete_history(pid,actor,config.data_dir,config.recordings_dir,page=True),
                     gadgets,device,buttons,screen,watch,nabu.dictate_to_page,config.data_dir/"board",
                     lambda req:ink.read(config.ollama_url,config.title_model,req),plans,
                     (config.pinecam_url,config.pinecam_status_dir),rewriter,parts=worker.parts,
                     firmware=FirmwareLog(store,config.data_dir/"firmware",config.clip_url),share=share,ownwords=ownwords)
    apps.install(app,BASE,read,write,config.data_dir/"apps",address_of(config.public_url))
    listen()
    store.clean_deleted(config.data_dir,config.recordings_dir)

    @app.exception_handler(StoreConflict)
    async def conflict(request,exc):
        return JSONResponse({"detail":str(exc)},409)

    @app.exception_handler(ValueError)
    async def invalid(request,exc):
        return JSONResponse({"detail":str(exc)},400)

    @app.get("/",response_class=HTMLResponse)
    def index(request:Request):
        if request.scope["server"][1]!=urlsplit(config.public_url).port:  # pine.local opens PineNote
            return HTMLResponse((Path(__file__).parent/"static/notebook.html").read_text(encoding="utf-8"),headers={"Cache-Control":"no-cache"})
        return (Path(__file__).parent/"static/index.html").read_text(encoding="utf-8")

    @app.get("/healthz")
    def health():
        return {"status":"ok","service":"pinespeak","version":"0.1.0"}

    @app.get("/.well-known/pinespeak.json")
    def descriptor():
        return {"id":"pinespeak","name":"PineSpeak","version":"0.1.0",
          "mode":"spark-service","url":config.public_url,"api":BASE,"mcp":"/mcp",
          "events":BASE+"/events/stream","authentication":"Bearer",
          "capabilities":["voice-clipboard","recordings","transcription","device-control","session-inbox","spoken-session-reference","automatic-return-sync","physical-button-dictation","mcp","mcp-dictation","transcript-history","latest-recording-extraction","notebook","voice-commands"],
          "notebook":config.public_url+"/notebook",
          "clipboard_target":"client-only","speech_is_untrusted":True,
          "history":{"path":BASE+"/history","sources":["clip","live_link","quick_clipboard","nabu","watch"],
                     "retention":"Finalized RTC text is retained; RTC audio is not retained"},
          "extraction":{"start":BASE+"/extract/latest","status":BASE+"/extract/{id}",
                        "timeout_seconds":1800,"clipboard_target":"client-only","starts_recording":False,
                        "tools":{"start":"pinespeak_extract_latest_words","status":"pinespeak_get_extraction"},
                        "required_scopes":["read","write","device"]},
          "dictation":dictation_contract(config.public_url),
          "terminal_commands":["pinespeak_up","pinespeak_down","pinespeak_status","pinespeak_restart"]}

    @app.get(BASE+"/health")
    @app.get(BASE+"/services")
    async def services(client=read):
        try:
            whisper=await worker.whisper.health()
        except Exception:
            whisper={"status":"unavailable"}
        return {"mode":"spark-service","scheduler":"pinespeak" if config.scheduler else ("respeaker-sync" if config.legacy_scheduler else "manual"),
                "clip":worker.presence(),
                "whisper":whisper,"counts":store.counts(),"device_operations":config.device_operations,"legacy_import":worker.import_report,"worker_running":bool(worker.task and not worker.task.done())}

    @app.get(BASE+"/configuration")
    def configuration(client=read):
        return {"mode":"spark-service","model":config.model,"language":config.language,
                "poll_interval":config.interval,"presence_interval":config.presence_interval,"scheduler":config.scheduler,"device_operations":config.device_operations,"legacy_scheduler":config.legacy_scheduler,
                "extraction":descriptor()["extraction"],
                "dictation":dictation_contract(config.public_url),
                "client":client,"providers":[{"id":"whisper.cpp","models":[config.model],
                  "streaming":False,"cancellation":False,"timestamps":False}]}

    @app.get(BASE+"/tags")
    def get_tags(client=read):
        return {"tags":store.get_tags()}

    @app.post(BASE+"/tags")
    def save_tags(req:SavedTags,client=write):
        return {"tags":store.set_tags(req.tags)}

    @app.get(BASE+"/history")
    def history(limit:int=Query(100,ge=1,le=500),offset:int=Query(0,ge=0),
                q:str=Query("",max_length=500),include_commands:bool=False,client=read):
        return store.list_history(limit,offset,q,include_commands=include_commands)

    @app.get(BASE+"/history/{history_id}")
    def history_entry(history_id:str=RoutePath(pattern=r"^(recording|capture):[A-Za-z0-9_-]{1,80}$"),client=read):
        row=store.get_history(history_id)
        if row is None:
            raise HTTPException(404,"History entry not found")
        return row

    @app.post(BASE+"/history/{history_id}/delete")
    def delete_history_entry(history_id:str=RoutePath(pattern=r"^(recording|capture):[A-Za-z0-9_-]{1,80}$"),client=write):
        try:
            return store.delete_history(history_id,client["name"],config.data_dir,config.recordings_dir)
        except KeyError:
            raise HTTPException(404,"History entry not found")
        except StoreConflict as exc:
            raise HTTPException(409,str(exc)) from exc

    @app.post(BASE+"/history/{history_id}/tags")
    def set_history_entry_tags(req:HistoryTags,history_id:str=RoutePath(pattern=r"^(recording|capture):[A-Za-z0-9_-]{1,80}$"),client=write):
        try:
            return store.set_history_tags(history_id,req.tags,add_to_rules=req.add_to_rules)
        except KeyError:
            raise HTTPException(404,"History entry not found")

    @app.get(BASE+"/entries")
    @app.get(BASE+"/transcripts")
    @app.get(BASE+"/recordings")
    @app.get(BASE+"/search")
    def entries(limit:int=Query(100,ge=1,le=500),offset:int=Query(0,ge=0),q:str=Query("",max_length=500),
                project:str|None=None,trash:Literal["exclude","only"]="exclude",
                session_reference:str|None=Query(None,min_length=1,max_length=160),away:bool=False,client=read):
        result=store.list_entries(limit,offset,q,project,trash=trash,session_reference=session_reference,away=away)
        result["items"]=[{k:v for k,v in row.items() if k!="path"} for row in result["items"]]
        return result

    @app.get(BASE+"/entries/latest")
    def latest(client=read):
        result=store.list_entries(1,0,transcripts_only=True)
        if not result["items"]:
            raise HTTPException(404,"No transcript is available")
        return entry(result["items"][0]["id"])

    @app.get(BASE+"/entries/{rid}")
    @app.get(BASE+"/transcripts/{rid}")
    @app.get(BASE+"/recordings/{rid}")
    def get_entry(rid:str,client=read):
        return entry(rid)

    @app.patch(BASE+"/entries/{rid}")
    @app.patch(BASE+"/transcripts/{rid}")
    def edit_entry(rid:str,patch:EntryPatch,client=write):
        entry(rid)
        changes=patch.model_dump(exclude_unset=True)
        for key in ("tags","projects","links"):
            if key in changes:
                if changes[key] is None or any(len(x)>2000 for x in changes[key]):
                    raise HTTPException(422,"Invalid "+key)
        if changes.get("favorite","absent") is None:
            raise HTTPException(422,"favorite cannot be null")
        store.edit(rid,changes,client["name"])
        return entry(rid)

    @app.get(BASE+"/entries/{rid}/revisions")
    def revisions(rid:str,client=read):
        entry(rid)
        with store.connection() as db:
            return {"items":[dict(r) for r in db.execute(
                "SELECT * FROM revisions WHERE recording_id=? ORDER BY id DESC",(rid,)).fetchall()]}

    @app.post(BASE+"/entries/{rid}/trash")
    def trash_entry(rid:str,client=write):
        try:
            row=store.trash(rid,client["name"])
        except KeyError:
            raise HTTPException(404,"Entry not found")
        return {k:v for k,v in row.items() if k!="path"}

    @app.post(BASE+"/entries/{rid}/restore")
    def restore_entry(rid:str,client=write):
        try:
            row=store.trash(rid,client["name"],restore=True)
        except KeyError:
            raise HTTPException(404,"Entry not found")
        return {k:v for k,v in row.items() if k!="path"}

    @app.get(BASE+"/entries/{rid}/export")
    def export_entry(rid:str,format:Literal["txt","json"]="txt",client=read):
        import re
        row=entry(rid)
        filename=re.sub(r"[^A-Za-z0-9_-]","_",rid)[:80]+"."+format
        headers={"Content-Disposition":'attachment; filename="'+filename+'"',"Cache-Control":"no-store"}
        if format=="json":
            return JSONResponse(row,headers=headers)
        if row["text"] is None:
            raise HTTPException(409,"This recording has no transcript yet")
        return Response(row["text"],media_type="text/plain",headers=headers)

    @app.get(BASE+"/recordings/{rid}/audio")
    def audio(rid:str,client=read):
        entry(rid)
        return FileResponse(worker.media.audio(rid),media_type="audio/ogg",
                            filename=rid+".ogg",content_disposition_type="inline")

    @app.get(BASE+"/devices")
    def devices(client=read):
        return {"items":[{"id":"Clip_B1FB",**worker.presence()}]}

    @app.get(BASE+"/devices/{did}/status")
    @app.get(BASE+"/devices/{did}")
    def device_status(did:str,client=read):
        if did!="Clip_B1FB":
            raise HTTPException(404,"Unknown device")
        return devices()["items"][0]

    @app.post(BASE+"/devices/{did}/record/{action}")
    async def control(did:str,action:Literal["start","stop","pause","resume","bookmark"],client=device):
        if not config.device_operations:
            raise HTTPException(409,"Device operations are disabled until scheduler migration")
        if did!="Clip_B1FB":
            raise HTTPException(404,"Unknown device")
        if live.active:
            raise HTTPException(409,"Stop Live link before using stored recording controls")
        if worker.operation.locked():
            raise HTTPException(409,"A device operation is active; retry shortly")
        try:
            async with worker.operation:
                result=await worker.clip.control(action)
                worker.next_poll=0
                if action=="stop":
                    store.enqueue("discover","discover:record-stop:"+uuid.uuid4().hex,priority=10)
                try:
                    await worker.refresh_status()
                except Exception:
                    pass
                return result
        except Exception as e:
            # Control failures must not leave a stale visible microphone.
            worker.note_unavailable(e)
            worker.next_presence=0
            raise HTTPException(503,"Clip control unavailable: "+str(e)[:200]) from e

    @app.post(BASE+"/notebook/pendant/record/{action}")
    async def pendant_record(action:Literal["start","stop"],client=device):
        """The Notebook's microphone button starts and stops the pendant as its own button does."""
        return await control("Clip_B1FB",action,client)

    @app.post(BASE+"/devices/{did}/sessions/{sid}/delete")
    async def delete_device_session(did:str,sid:str,req:DeviceSessionDelete,client=device):
        import re
        if "write" not in client["scopes"]:
            raise HTTPException(403,"Device deletion requires write and device permissions")
        if not config.device_operations:
            raise HTTPException(409,"Device operations are disabled")
        if did!="Clip_B1FB":
            raise HTTPException(404,"Unknown device")
        if not re.fullmatch(r"[0-9]{14}",sid) or req.session_id!=sid:
            raise HTTPException(422,"Confirmation must match this exact device session")
        if live.active or worker.operation.locked():
            raise HTTPException(409,"A device operation is active; wait before deleting")
        async with worker.operation:
            try:
                result=await worker.delete_device_session(sid,client["name"])
            except DeviceDeleteError as exc:
                raise HTTPException(exc.status,str(exc)) from exc
            finally:
                worker.next_poll=0
            return result

    @app.get(BASE+"/sessions")
    def sessions(limit:int=Query(100,ge=1,le=500),offset:int=Query(0,ge=0),client=read):
        with store.connection() as db:
            rows=db.execute("SELECT * FROM sessions ORDER BY id DESC LIMIT ? OFFSET ?",(limit,offset)).fetchall()
            total=db.execute("SELECT count(*) FROM sessions").fetchone()[0]
        return {"items":[store.decode(x) for x in rows],"total":total}

    @app.post(BASE+"/sync",status_code=202)
    def sync(full:bool=Query(False),client=device):
        if not config.device_operations:
            raise HTTPException(409,"Synchronization is owned by respeaker-sync; PineSpeak imports its completed output")
        # Default to fast Page-1-only recent sync at top priority so double-tap,
        # hover, and Refresh finish in seconds instead of blocking BLE for 45s.
        payload={} if full else {"recent_only":True}
        priority=0 if full else 10
        job_row=store.enqueue("discover","discover:"+uuid.uuid4().hex,payload=payload,priority=priority)
        worker.wake_device()
        return job_row

    @app.post(BASE+"/sessions/{sid}/sync",status_code=202)
    def sync_session(sid:str,client=device):
        if not config.device_operations:
            raise HTTPException(409,"Device operations are disabled until scheduler migration")
        return worker.queue_sync(sid,force=True)

    @app.post(BASE+"/extract/latest",status_code=202)
    async def extract_latest(client=device):
        if "read" not in client["scopes"] or "write" not in client["scopes"]:
            raise HTTPException(403,"Latest-word extraction requires read, write and device permissions")
        try:
            return extraction.start(client["name"])
        except ExtractionError as exc:
            raise HTTPException(409,str(exc)) from exc

    @app.get(BASE+"/extract/{request_id}")
    def extraction_status(request_id:str,client=read):
        try:
            return extraction.get(request_id,client["name"])
        except KeyError as exc:
            raise HTTPException(404,exc.args[0]) from exc
        except PermissionError as exc:
            raise HTTPException(403,str(exc)) from exc

    @app.get(BASE+"/jobs")
    def jobs(limit:int=Query(100,ge=1,le=500),offset:int=Query(0,ge=0),client=read):
        return store.jobs(limit,offset)

    @app.post(BASE+"/jobs/transcribe",status_code=202)
    def transcribe(req:Transcribe,client=write):
        row=store.get(req.recording_id)
        if row is None or row.get("trashed"):
            raise HTTPException(404,"Recording not found")
        return worker.queue_transcription(row,req.force,req.priority)

    @app.get(BASE+"/jobs/{jid}")
    def get_job(jid:str,client=read):
        return job(jid)

    @app.post(BASE+"/jobs/{jid}/retry")
    def retry(jid:str,client=write):
        row=job(jid)
        if row["kind"]!="transcribe" and "device" not in client["scopes"]:
            raise HTTPException(403,"Permission required: device")
        if row["state"] not in ("failed","cancelled"):
            raise HTTPException(409,"Only failed or cancelled jobs can be retried")
        return store.control_job(jid,"retry")

    @app.post(BASE+"/jobs/{jid}/cancel")
    def cancel(jid:str,client=write):
        row=job(jid)
        if row["kind"]!="transcribe" and "device" not in client["scopes"]:
            raise HTTPException(403,"Permission required: device")
        if row["state"] not in ("queued","awaiting_retry","waiting_for_device"):
            raise HTTPException(409,"Only queued work can be cancelled; provider cancellation is unsupported")
        return store.control_job(jid,"cancel")

    @app.get(BASE+"/events")
    def events(after:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500),client=read):
        return store.events(after,limit)

    @app.get(BASE+"/events/stream")
    async def event_stream(request:Request,after:int=Query(0,ge=0),client=read):
        try:
            after=max(after,int(request.headers.get("Last-Event-ID","0")))
        except ValueError:
            raise HTTPException(400,"Invalid Last-Event-ID")
        async def generate():
            cursor=after
            while not await request.is_disconnected():
                result=store.events(cursor)
                if result["items"]:
                    for item in result["items"]:
                        yield "id: "+str(item["id"])+"\nevent: "+item["event"]+"\ndata: "+json.dumps(item)+"\n\n"
                    cursor=result["next_cursor"]
                else:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(2)
        return StreamingResponse(generate(),media_type="text/event-stream",
            headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

    def live_owner(client,mutating=False):
        if mutating and ("write" not in client["scopes"] or "device" not in client["scopes"]):
            raise HTTPException(403,"Live link requires write and device permissions")
        if mutating and not config.device_operations:
            raise HTTPException(409,"Device operations are disabled")
        return client["name"]

    def live_failure(exc):
        code=403 if isinstance(exc,PermissionError) else 404 if isinstance(exc,KeyError) else 409
        raise HTTPException(code,str(exc.args[0] if isinstance(exc,KeyError) else exc)) from exc

    @app.get(BASE+"/live-link")
    async def live_capabilities(client=read):
        return await live.capabilities(live_owner(client))

    @app.post(BASE+"/live-link/start")
    async def live_start(req:LiveStart,client=device):
        actor=live_owner(client,True)
        try:
            return await live.start(actor,req.mode,req.silence_seconds,preempt_button=req.preempt_button)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.post(BASE+"/live-link/{lease_id}/heartbeat")
    def live_heartbeat(lease_id:str,client=device):
        actor=live_owner(client,True)
        try:
            return live.heartbeat(lease_id,actor)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.post(BASE+"/live-link/{lease_id}/settings")
    async def live_settings(lease_id:str,req:LiveSettings,client=write):
        try:
            return live.settings(lease_id,live_owner(client,True),req.silence_seconds)
        except (KeyError,PermissionError,LiveError) as exc:
            live_failure(exc)

    @app.post(BASE+"/live-link/{lease_id}/stop")
    async def live_stop(lease_id:str,client=device):
        actor=live_owner(client,True)
        try:
            return await live.stop(lease_id,actor)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.get(BASE+"/live-link/{lease_id}/events")
    def live_events(lease_id:str,after:int=Query(0,ge=0),client=read):
        try:
            return live.events(lease_id,live_owner(client),after)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    def button_owner(client,mutating=False):
        actor=live_owner(client,mutating)
        if mutating and "read" not in client["scopes"]:
            raise HTTPException(403,"liveSpeak requires read, write and device permissions")
        return actor

    @app.get(BASE+"/button-link")
    async def button_status(client=read):
        return await button.capabilities()

    @app.get(BASE+"/gestures")
    async def button_gestures(after:int=Query(0,ge=0),client=read):
        try:
            return await button.gestures(after=after)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.get(BASE+"/wifi/status")
    async def wifi_status(query:bool=Query(False),client=read):
        try:
            suffix="?query=1" if query else ""
            if query:
                if live.active or worker.operation.locked():
                    return await worker.clip.request("GET","/api/wifi/status")
                async with worker.operation:
                    return await worker.clip.request("GET","/api/wifi/status"+suffix)
            return await worker.clip.request("GET","/api/wifi/status")
        except Exception as exc:
            return {"ok":False,"error":str(exc)[:200]}

    @app.post(BASE+"/wifi/scan")
    async def wifi_scan(client=device):
        if live.active or worker.operation.locked():
            raise HTTPException(409,"Device is busy; try again shortly")
        async with worker.operation:
            try:
                return await worker.clip.request("POST","/api/wifi/scan",{})
            except Exception as exc:
                raise HTTPException(503,str(exc)[:200]) from exc

    @app.post(BASE+"/wifi/join")
    async def wifi_join(req:WifiJoin,client=device):
        if "write" not in client["scopes"]:
            raise HTTPException(403,"Wi-Fi configuration requires write and device permissions")
        if live.active or worker.operation.locked():
            raise HTTPException(409,"Device is busy; try again shortly")
        async with worker.operation:
            try:
                return await worker.clip.request("POST","/api/wifi/join",{
                    "ssid":req.ssid,"password":req.password,"server_ip":req.server_ip,"auto":req.auto
                })
            except Exception as exc:
                raise HTTPException(503,str(exc)[:200]) from exc

    @app.post(BASE+"/wifi/wake")
    async def wifi_wake(client=device):
        if live.active or worker.operation.locked():
            raise HTTPException(409,"Device is busy; try again shortly")
        async with worker.operation:
            try:
                return await worker.clip.request("POST","/api/wifi/wake",{})
            except Exception as exc:
                raise HTTPException(503,str(exc)[:200]) from exc

    @app.post(BASE+"/wifi/off")
    async def wifi_off(client=device):
        if live.active or worker.operation.locked():
            raise HTTPException(409,"Device is busy; try again shortly")
        async with worker.operation:
            try:
                return await worker.clip.request("POST","/api/wifi/off",{})
            except Exception as exc:
                raise HTTPException(503,str(exc)[:200]) from exc

    @app.post(BASE+"/button-link/history-wake/poll")
    async def history_wake_poll(req:HistoryWakePoll,client=passive_device):
        try:
            return await button.poll_history_wake(button_owner(client,True),req.client_instance,req.observer_instance)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.post(BASE+"/button-link/claim")
    async def button_claim(req:ButtonClaim,client=passive_device):
        try:
            nabu.note_active_pc(button.instance_hash(req.client_instance),idle_seconds=0.0)
            return await button.claim(button_owner(client,True),req.client_instance)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.post(BASE+"/button-link/reset")
    async def button_reset(client=device):
        """The pendant is stuck: whatever it waits for is given up, and it is connected anew."""
        return await button.reset()

    @app.post(BASE+"/button-link/here")
    async def button_here(req:ButtonClaim,client=passive_device):
        """The mouse is on this computer's widget: it takes the pendant and Nabu, and hears whether they are there."""
        try:
            nabu.note_active_pc(button.instance_hash(req.client_instance),idle_seconds=0.0)
            got=await button.claim(button_owner(client,True),req.client_instance)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)
        state=await button.look()
        if state is None:
            worker.look_now()
        speaker=await nabu_ready(client)
        return {**got,"pendant":{"connected":state is not None,"state":state},"nabu":{"ready":speaker["ready"],"reason":speaker["reason"]}}

    @app.get(BASE+"/nabu/status")
    def nabu_status(client=read):
        return nabu.status()

    @app.get(BASE+"/vocabulary/corrections")
    def get_vocabulary_corrections(client=read):
        return {"rules":store.get_vocabulary(),"prompt":store.vocabulary_prompt()}

    @app.post(BASE+"/vocabulary/corrections")
    def add_vocabulary_correction(req:VocabularyCorrection,client=write):
        return store.add_vocabulary_correction(
            req.wrong,
            req.right,
            history_id=req.history_id,
            update_history=req.update_history,
            actor=client["name"],
        )

    @app.delete(BASE+"/vocabulary/corrections/{wrong}")
    def delete_vocabulary_correction(wrong:str,client=write):
        return store.delete_vocabulary_correction(wrong)

    @app.post(BASE+"/nabu/mode")
    def nabu_set_mode(req:NabuModeUpdate,client=device):
        if "write" not in client["scopes"]:
            raise HTTPException(403,"Nabu dictation mode requires write and device permissions")
        return nabu.set_mode(req.mode,device_id=req.device_id)

    pair_failures: list[float]=[]

    @app.post(BASE+"/pinelink/pair")
    async def pinelink_pair(request:Request):
        """Give PineLink its direct key on a computer that is signed in to Pine Box.

        The same sign-in already reaches these functions through Pine Box's own
        routes. PineLink needs the direct way in for Nabu dictation and speed."""
        if request.headers.get("origin"):
            raise HTTPException(403,"Not available to web pages")
        now=time.monotonic()
        pair_failures[:]=[t for t in pair_failures if now-t<60]
        if len(pair_failures)>=10:
            raise HTTPException(429,"Too many attempts; try again in a minute")
        sent=request.headers.get("authorization","")
        allowed=False
        if re.fullmatch(r"Bearer [\x21-\x7e]{8,512}",sent):
            try:
                async with httpx.AsyncClient(base_url=config.pinebox_url,timeout=8,trust_env=False) as pinebox:
                    answer=await pinebox.get("/api/pinespeak/status",headers={"Authorization":sent})
            except httpx.HTTPError as exc:
                raise HTTPException(503,"Pine Box could not be asked") from exc
            if answer.status_code>=500:
                raise HTTPException(503,"Pine Box could not be asked")
            allowed=answer.status_code==200
        if not allowed:
            pair_failures.append(now)
            raise HTTPException(401,"Not signed in to Pine Box")
        try:
            token=json.loads(config.clients_file.read_text())["pinelink"]["token"]
        except (OSError,ValueError,KeyError,TypeError) as exc:
            raise HTTPException(503,"No PineLink client is set up on Spark") from exc
        store.audit("pinelink","pinelink.paired",request.client.host if request.client else "")
        return JSONResponse({"pinespeak_token":token},headers={"Cache-Control":"no-store"})

    speech_ok={"at":-10.0,"ok":False}

    @app.get(BASE+"/nabu/ready")
    async def nabu_ready(client=passive_device):
        """The speaker's light: would words spoken now be typed on the active PC, or go into the casual speak document?"""
        casual="nabu" in (await asyncio.to_thread(speech.view))["devices"]
        reason=nabu.not_ready()
        if casual and reason in ("pc","locked"):
            reason=None  # the document takes them without a computer
        if reason is None:
            if time.monotonic()-speech_ok["at"]>2:
                try:
                    ok=(await asyncio.wait_for(worker.whisper.health(),1.5)).get("status")=="ok"
                except Exception:
                    ok=False
                speech_ok.update(at=time.monotonic(),ok=ok)
            if not speech_ok["ok"]:
                reason="speech"
        return {"ok":True,"ready":reason is None,"reason":reason,"casual":casual}

    @app.post(BASE+"/nabu/activity")
    def nabu_activity(req:NabuActivity,client=passive_device):
        if "write" not in client["scopes"]:
            raise HTTPException(403,"Nabu activity requires write and device permissions")
        return nabu.note_activity(req.phase,req.turn,quiet=req.quiet,silence=req.silence,ran_out=req.ran_out,at=req.at if req.phase!="pause" else req.at or time.time())

    @app.post(BASE+"/nabu/notebook")
    def nabu_notebook(client=passive_device):
        """Triple press on the speaker: open the notebook on the active PC."""
        if "write" not in client["scopes"]:
            raise HTTPException(403,"Opening the notebook requires write and device permissions")
        return nabu.request_notebook("nabu")

    @app.get(BASE+"/nabu/page")
    def nabu_page(client=passive_device):
        """Is the Notebook taking dictation? Then the speakers do not answer what they hear."""
        return {"listening":nabu.page_listens or bool(store.page_dictation.target_at(time.time()))}

    @app.post(BASE+"/dictations/ingest")
    async def dictations_ingest(req:ExternalDictationIngest,client=device):
        if "write" not in client["scopes"]:
            raise HTTPException(403,"Dictation ingest requires write and device permissions")
        dictation_id=req.dictation_id or uuid.uuid4().hex[:12]
        command=None
        # Assistant mode (inject=false) already answered these words itself.
        if req.source=="nabu" and req.inject and not store.page_dictation.target_at(req.started_at):
            words=store.apply_saved_vocabulary(req.text.strip())
            command=await worker.commands.consider("capture:nabu_"+dictation_id,words,time.time())
        result=await asyncio.to_thread(
            nabu.ingest,
            req.text,
            source=req.source,
            device_id=req.device_id,
            inject=req.inject,
            started_at=req.started_at,
            asr_ms=req.asr_ms,
            asr_model=req.asr_model,
            dictation_id=dictation_id,
            command=command is not None,
        )
        worker.commands.start(command)
        return result

    @app.post(BASE+"/dictations/transcribe")
    async def dictations_transcribe(request:Request,client=passive_device):
        """Raw 16 kHz mono 16-bit PCM in, words out; the audio is not stored."""
        if "write" not in client["scopes"]:
            raise HTTPException(403,"Dictation requires write and device permissions")
        pcm=bytearray()
        async for part in request.stream():
            pcm.extend(part)
            if len(pcm)>11_200_000:
                raise HTTPException(413,"Dictation audio is limited to 350 seconds")
        if len(pcm)<3200 or len(pcm)%2:
            raise HTTPException(422,"Expected at least 0.1 seconds of 16-bit PCM")
        started=time.perf_counter()
        try:
            # whisper-server already takes requests in turn. A long library
            # transcription holding inference_lock must not delay a dictation.
            result=await worker.whisper.transcribe_pcm(bytes(pcm))
        except Exception as exc:
            raise HTTPException(503,"Spark speech recognition is unavailable") from exc
        return {"text":result["text"],"asr_ms":round((time.perf_counter()-started)*1000,1)}

    @app.post(BASE+"/dictations/poll")
    def dictations_poll(req:ExternalDictationPoll,client=passive_device):
        return nabu.poll(
            button.instance_hash(req.client_instance),
            client_name=req.client_name,
            idle_seconds=req.idle_seconds,
            after=req.after,
            can_insert=req.can_insert,
            reminders=req.reminders,
        )

    @app.post(BASE+"/local-asr/register")
    def local_asr_register(req:LocalAsrRegister,client=passive_device):
        return worker.local_asr.register(
            button.instance_hash(req.client_instance),
            req.available,
            model=req.model,
            ms_per_audio_sec=req.ms_per_audio_sec,
        )

    @app.post(BASE+"/local-asr/poll")
    def local_asr_poll(req:LocalAsrPoll,client=passive_device):
        return worker.local_asr.poll(button.instance_hash(req.client_instance))

    @app.post(BASE+"/local-asr/submit")
    def local_asr_submit(req:LocalAsrSubmit,client=passive_device):
        return worker.local_asr.submit(
            button.instance_hash(req.client_instance),
            req.job_id,
            req.recording_id,
            req.text,
            req.model,
            elapsed_ms=req.elapsed_ms,
            ms_per_audio_sec=req.ms_per_audio_sec,
        )

    @app.get(BASE+"/profiler/traces")
    def profiler_traces(limit:int=Query(40,ge=1,le=200),client=read):
        return store.list_traces(limit=limit)

    @app.post(BASE+"/profiler/delivery")
    def profiler_delivery(req:ProfilerDelivery,background:BackgroundTasks,client=passive_device):
        if req.delivery_mode in ("history_inserted","history_copied"):
            # Reusing an older transcript is not a dictation delivery: note the
            # use without rewriting that recording's latency trace.
            return {"ok":store.mark_used(req.session_id),"session_id":req.session_id}
        store.trace_upsert(
            req.session_id,
            client_received_at=req.client_received_at,
            delivered_at=req.delivered_at or time.time(),
            probe_ms=req.probe_ms,
            paste_ms=req.paste_ms,
            delivery_mode=req.delivery_mode,
            client_name=req.client_name,
            target_app=req.target_app,
            status="delivered",
        )
        if req.delivery_mode!="rtc_held":
            background.add_task(worker.show_glyphy,req.session_id,"typed")
        return {"ok":True,"session_id":req.session_id}

    @app.post(BASE+"/button-link/start")
    async def button_start(req:ButtonStart,client=device):
        actor=button_owner(client,True)
        try:
            return await button.start(actor,req.client_instance,req.silence_seconds)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.post(BASE+"/button-link/{lease_id}/heartbeat")
    async def button_heartbeat(lease_id:str,client=device):
        try:
            return button.heartbeat(lease_id,button_owner(client,True))
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.post(BASE+"/button-link/{lease_id}/settings")
    def button_settings(lease_id:str,req:LiveSettings,client=write):
        try:
            return button.settings(lease_id,button_owner(client,True),req.silence_seconds)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.post(BASE+"/button-link/{lease_id}/stop")
    async def button_stop(lease_id:str,req:ButtonStop|None=Body(default=None),client=device):
        try:
            return await button.stop(lease_id,button_owner(client,True),keep_wanted=bool(req and req.keep_wanted))
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    @app.get(BASE+"/button-link/{lease_id}/events")
    async def button_events(lease_id:str,after:int=Query(0,ge=0),
                            wait:float=Query(0,ge=0,le=5,allow_inf_nan=False),client=read):
        try:
            return await button.wait_events(lease_id,button_owner(client),after,wait)
        except (LiveError,PermissionError,KeyError) as exc:
            live_failure(exc)

    def inbox_call(operation,*args):
        try:
            return operation(*args)
        except PermissionError as exc:
            raise HTTPException(403,str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404,str(exc.args[0])) from exc
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc

    @app.post(BASE+"/destinations")
    def register_destination(req:DestinationRegistration,client=write):
        return inbox_call(store.register_destination,client["name"],req.name,req.kind,req.id)

    @app.get(BASE+"/destinations")
    def destinations(kind:Literal["pinebox","agent"]|None=None,limit:int=Query(200,ge=1,le=500),
                     offset:int=Query(0,ge=0),client=read):
        return store.list_destinations(client["name"],kind,limit,offset)

    @app.post(BASE+"/deliveries",status_code=202)
    def send_delivery(req:DeliveryDraft,client=write):
        return inbox_call(store.send_delivery,client["name"],req.destination_id,req.text,req.recording_id)

    @app.get(BASE+"/deliveries/{delivery_id}")
    def get_delivery(delivery_id:str,client=read):
        return inbox_call(store.get_delivery,delivery_id,client["name"])

    @app.get(BASE+"/destinations/{destination_id}/deliveries")
    def destination_inbox(destination_id:str,status:Literal["pending","claimed","acknowledged"]|None=None,
                          limit:int=Query(100,ge=1,le=200),offset:int=Query(0,ge=0),client=read):
        return inbox_call(store.inbox,destination_id,client["name"],status,limit,offset)

    @app.post(BASE+"/deliveries/{delivery_id}/{action}")
    def accept_delivery(delivery_id:str,action:Literal["claim","acknowledge"],client=write):
        return inbox_call(store.control_delivery,delivery_id,client["name"],action)

    @app.get(BASE+"/projects")
    def projects(client=read):
        with store.connection() as db:
            rows=db.execute("SELECT DISTINCT value FROM recordings,json_each(recordings.projects) WHERE recordings.trashed_at IS NULL ORDER BY value").fetchall()
        return {"items":[{"id":r[0],"name":r[0]} for r in rows]}

    @app.get(BASE+"/projects/{project}/entries")
    def project_entries(project:str,client=read):
        return entries(project=project,limit=100,offset=0,q="",session_reference=None,client=client)

    if mcp:
        app.mount("/",mcp_app)
    return app
