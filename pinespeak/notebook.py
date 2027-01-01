"""Routes for the notebook window: days, pages, voice commands and what they did."""
import asyncio
import base64
import binascii
import hashlib
import html
import json
import re
import shutil
import tempfile
import uuid
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
import time
from urllib.parse import urlsplit
from fastapi import HTTPException, Path as RoutePath, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import archive, board, camera, clips, commands, devices, learning, models, names, news, pictures, product_icons, references, relay, rewrite, stagefright, versions
from . import ink as drawn
from . import words as spoken
from . import videos as web_videos
from . import fonts as font_library
from .casual import Casual
from .live_link import LiveError
from .share import COOKIE as SHARE_COOKIE, YEAR as SHARE_YEAR, NotAllowed as ShareNotAllowed
from .pendant_screen import FRAME, MAX_FRAMES, NotNow
from .store import StoreConflict

_COMMAND_ID = r"^[A-Za-z0-9_-]{1,40}$"
_BOOK_ID = r"^[0-9a-f]{32}$"
_PAGE_LIMIT = 3_000_000  # pictures are kept inside the page; PineLink passes on up to 4 MB
# What the computers install, by the name it has there, and where it lies here.
PARTS = {f"pinelink/{name}": f"pinelink/{place}{name}" for place, names in {
    "": ("pinelink_service.py", "pinelink_cli.py", "pinelink.cmd", "local_ble.py", "library_backup.py", "blender_assets.py", "profiler.html"),
    "windows/": ("PineLinkTray.cs", "install-pinelink.ps1"),
    "window/": ("pinespeak-window.cjs", "pinespeak-window-preload.cjs", "pinespeak-clipboard.cjs", "pinespeak-widget-preload.cjs", "pinespeak-widget.html",
                "pinespeak-voice.html", "pinespeak-menu.html")}.items() for name in names}
PARTS |= {name: f"integrations/{name}" for name in ("pinespeak-local-asr.py", "pinespeak-live-input.cs")}
View = Literal["all", "reminders", "ideas", "projects", "requests", "commands", "removed", "board", "failed", "updated", "stagefright", "short"]


class FileLook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seconds: float | None = Field(default=None, ge=0, le=360000, allow_inf_nan=False)
    crop: tuple[Annotated[float, Field(ge=0, le=1)], Annotated[float, Field(ge=0, le=1)], Annotated[float, Field(ge=.005, le=1)], Annotated[float, Field(ge=.005, le=1)]] | None = None


class PlanAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=3000)


class MakePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(pattern=archive.ID)]] = Field(min_length=1, max_length=2000)
    kind: Literal["document", "plan", "questions", "clean"]
    answers: list[PlanAnswer] = Field(default=[], max_length=20)


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int | None = None
    name: str = Field(min_length=1, max_length=60)
    rules: str = Field(min_length=1, max_length=4000)
    model: str = Field(default="", max_length=160)


class Templates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[Template] = Field(min_length=1, max_length=60)


class WriteWords(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=40)
    style: int
    first: int = Field(default=0, ge=0, le=10_000)


class Rewrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: int
    text: str | None = Field(default=None, max_length=100_000)  # only these words of the page


class Variant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int | None = None  # show this one, or keep a new one:
    name: str = Field(default="", max_length=80)
    page: str | None = Field(default=None, max_length=8_000_000)


class NewPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: str = Field(min_length=1, max_length=_PAGE_LIMIT)
    title: str | None = Field(default=None, max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=60)
    idea: bool = False
    board: bool = False
    book: str | None = Field(default=None, pattern=_BOOK_ID)
    parent: str | None = Field(default=None, pattern=archive.ID)


class PageFocus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,40}$")
    page: str | None = Field(default=None, pattern=archive.ID)
    sequence: int | None = Field(default=None, ge=1, le=9_007_199_254_740_991)
    claim: bool = True


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry: str = Field(pattern=archive.ID)
    shown: bool | None


BoardWords = Annotated[list[Annotated[str, Field(min_length=1, max_length=120)]], Field(max_length=200)]


class EntryWords(BaseModel):
    model_config = ConfigDict(extra="forbid")
    add: BoardWords = Field(default_factory=list)
    drop: BoardWords = Field(default_factory=list)
    restore: BoardWords = Field(default_factory=list)


class Matching(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level: Literal["exact", "balanced", "loose"]
    ignore: BoardWords


class MovePart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool
    start: int = Field(ge=0, le=8000)
    length: int = Field(ge=50, le=8000)
    x: int = Field(default=0, ge=-3000, le=3000)  # moved from its place, in thousandths of the size of the letters
    y: int = Field(default=0, ge=-3000, le=3000)


class MoveParts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    month: MovePart
    digits: MovePart
    ampm: MovePart
    line: MovePart
    day: MovePart
    spread: MovePart
    icons: MovePart = MovePart(on=True, start=2900, length=900)
    spoken: MovePart = MovePart(on=True, start=3500, length=1000)
    words: MovePart = MovePart(on=True, start=3800, length=1000)


FontName = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[\w .-]+$")]


class Transition(BaseModel):
    """How a page shows when it was made. Times are in milliseconds."""
    model_config = ConfigDict(extra="forbid")
    on: bool
    place: Literal["left", "right", "above"]
    size: int = Field(ge=60, le=160)
    colour: str = Field(pattern=r"^#[0-9a-f]{6}$")
    time_font: FontName
    day_font: FontName
    seconds: bool
    hour24: bool
    month: Literal["month", "date", "full"]
    motion: Literal["roll", "flip"]
    landing: Literal["soft", "snap", "even"]
    speed: int = Field(ge=25, le=300)
    parts: MoveParts


class Portrait(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: str = Field(min_length=1, max_length=400)
    icon: str = Field(min_length=40, max_length=200_000)


class ProgramIcon(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: str = Field(min_length=1, max_length=400)
    icon: str = Field(min_length=40, max_length=40_000)


class TransitionPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=archive.ID)
    on: bool | None


class Lettering(BaseModel):
    """The fonts of titles and text, and their sizes in pixels: of every page, or of the one named. What is left out is not changed from the usual."""
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, pattern=archive.ID)
    title_font: FontName | None = None
    title_size: int | None = Field(default=None, ge=12, le=160)
    body_font: FontName | None = None
    body_size: int | None = Field(default=None, ge=8, le=72)


_SIDE = r"^(now|(before:|proposal:)?\d{1,12})$"
Take = Literal["a", "b", "both"]


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: int = Field(ge=0, le=100000)
    take: Take = "a"
    html: str | None = Field(default=None, max_length=_PAGE_LIMIT)


class Compose(BaseModel):
    model_config = ConfigDict(extra="forbid")
    one: str = Field(default="now", pattern=_SIDE)
    two: str = Field(pattern=_SIDE)
    head: int
    picks: list[Pick] = Field(default_factory=list, max_length=20000)
    rest: Literal["a", "b"] = "a"


class Propose(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: str = Field(min_length=1, max_length=_PAGE_LIMIT)
    by: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=2000)
    base: int | None = None


class Settle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conflict: int
    take: Literal["mine", "theirs", "both"] = "mine"
    html: str | None = Field(default=None, max_length=_PAGE_LIMIT)


class Reconcile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: str = Field(default="", max_length=60000)
    one: str = Field(max_length=60000)
    two: str = Field(max_length=60000)


class PageChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: str | None = Field(default=None, max_length=_PAGE_LIMIT)
    title: str | None = Field(default=None, max_length=200)
    thumbnail: str | None = Field(default=None, pattern=board.ID)
    tags: list[str] = Field(default_factory=list, max_length=60)
    projects: list[str] | None = Field(default=None, max_length=30)
    idea: bool = False
    removed: bool = False
    unread: bool = False
    whole: bool = False  # short, but not a failed capture
    ink: drawn.Ink | None = None
    reminder: bool = False
    due: float | None = Field(default=None, ge=0, le=32503680000)
    done: bool = False
    seen: float | None = Field(default=None, ge=0)  # when the window last had this page


class TakeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: str = Field(min_length=1, max_length=_PAGE_LIMIT)
    keep: bool = False  # also leave them where they are


class NotebookSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    html: str = Field(default="", max_length=_PAGE_LIMIT)
    text: str = Field(default="", max_length=_PAGE_LIMIT)


class ToNotebook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    selection: NotebookSelection | None = None


class ShareSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool


class ShareAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=200)


class ShareAsked(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret: str = Field(min_length=20, max_length=80)


class ShareAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow: bool


class ShareJoin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=6, max_length=40)
    name: str = Field("", max_length=200)


class NewClip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=200_000)
    html: str | None = Field(default=None, max_length=4_000_000)
    name: str | None = Field(default=None, max_length=120)
    kept: bool = False


class ClipChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    kept: bool | None = None
    removed: bool = False


class Arrange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(pattern=archive.ID)]] = Field(min_length=1, max_length=2000)
    copy_pages: bool = Field(default=False, alias="copy")
    day: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    parent: str | None = Field(default=None, pattern=archive.ID)
    book: str | None = Field(default=None, pattern=_BOOK_ID)
    anchor: str | None = Field(default=None, pattern=archive.ID)
    side: Literal["earlier", "later"] = "later"


class Delete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(pattern=archive.ID)]] = Field(min_length=1, max_length=2000)


PageIds = Annotated[list[Annotated[str, Field(pattern=archive.ID)]], Field(max_length=2000)]


class Packed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(pattern=archive.ID)]] = Field(min_length=1, max_length=500)
    titles: bool = True


class NewBook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    parent: str | None = Field(default=None, pattern=_BOOK_ID)
    add: PageIds = Field(default_factory=list)


class BookChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    parent: str | None = Field(default=None, pattern=_BOOK_ID)
    add: PageIds = Field(default_factory=list)
    drop: PageIds = Field(default_factory=list)
    removed: bool | None = None


class Speech(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audio: str = Field(min_length=4000, max_length=3_900_000)


class Press(BaseModel):
    model_config = ConfigDict(extra="forbid")
    do: Literal["notebook", "casual", "watch", "command", "dictation", "sync", "none"]
    text: str = Field("", max_length=600)


class Spelled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    texts: list[str] = Field(min_length=1, max_length=500)


class Transcript(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=2_000_000)
    video: str = Field("", max_length=300)
    pc: str = Field("", max_length=100)
    recorded: float | None = Field(None, gt=0, allow_inf_nan=False)
    seconds: float | None = Field(None, ge=0, le=864000, allow_inf_nan=False)
    takes: list[int] = Field([], max_length=20000)  # all the recordings it was said in
    title: str = Field("", max_length=1000)


class VideoLinks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    links: list[Annotated[str, Field(max_length=4000)]] = Field(max_length=200)


class VideoGet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8, max_length=4000)
    what: Literal["video", "sound"] = "video"


class VideoKeep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    page: str = Field(pattern=archive.ID)
    win: str = Field("", max_length=40)


class MusicExpected(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after: float | None = Field(None, ge=.3, le=10, allow_inf_nan=False)
    device: Literal["pendant", "nabu"] = "pendant"


class CasualDo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    do: Literal["on", "off", "casual", "devices", "new", "show", "watch", "command", "dictation", "sync", "split", "whole"]
    text: str = Field("", max_length=600)
    devices: list[Literal["pendant", "nabu"]] = Field(default=[], max_length=2)


class Watch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ideas: bool
    products: bool
    commands: bool
    words: list[Annotated[str, Field(max_length=80)]] = Field(max_length=40)
    pause: int = Field(ge=2, le=20)


class Presses(BaseModel):
    model_config = ConfigDict(extra="forbid")
    single: Press
    triple: Press


class Animation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=120)
    step: int = Field(ge=50, le=2550)
    frames: str = Field(max_length=FRAME * MAX_FRAMES * 4 // 3 + 8)


class Every(BaseModel):
    model_config = ConfigDict(extra="forbid")
    minutes: int = Field(ge=0, le=240)


class VoiceCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    triggers: list[str] = Field(min_length=1, max_length=30)
    target: str = Field(min_length=1, max_length=40)
    template: str = Field(default="{all}", max_length=4000)
    tool: str | None = Field(default=None, max_length=120)
    arguments: dict[str, Any] | None = None
    by_name: bool = False
    station_check: str | None = None  # kept from the starter command; not editable
    max_age: float = Field(default=86400, ge=0, le=604800, allow_inf_nan=False)
    enabled: bool = True


class Program(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=relay.ID)
    name: str = Field(min_length=1, max_length=60)


class ProgramsPoll(BaseModel):
    """A computer's PineLink: which programs here take commands, and is there one to run."""
    model_config = ConfigDict(extra="forbid")
    pc: str = Field(min_length=1, max_length=80)
    pc_name: str = Field(min_length=1, max_length=100)
    boot: str = Field(min_length=1, max_length=64)
    idle: float = Field(default=1e9, ge=0, allow_inf_nan=False)
    programs: list[Program] = Field(default_factory=list, max_length=40)


class ProgramsAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pc: str = Field(min_length=1, max_length=80)
    job: str = Field(min_length=1, max_length=64)
    result: dict[str, Any] | None = None
    error: str | None = Field(default=None, max_length=500)


class RunTool(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str = Field(min_length=1, max_length=40)
    tool: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)


class RunCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    recording_id: str | None = Field(default=None, max_length=90)
    source: Literal["mcp", "pendant", "nabu", "api"] = "mcp"
    wait: bool = True


class RadioCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["topic", "manager", "song", "callin"]
    text: str = Field(min_length=1, max_length=4000)
    recording_id: str | None = Field(default=None, max_length=90)
    source: Literal["mcp", "pendant", "nabu", "api"] = "mcp"
    wait: bool = True


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wrong: str = Field(min_length=1, max_length=80)
    right: str = Field(min_length=1, max_length=80)
    everywhere: bool = True
    page: str | None = Field(default=None, pattern=archive.ID)
    product: str | None = Field(default=None, max_length=40)
    meaning: str = Field(default="", max_length=80)
    person: str | None = Field(default=None, min_length=1, max_length=80)


class Dictating(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool
    speakers: bool = True
    pendant: bool = False


class Inline(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=archive.ID)
    page: str = Field(pattern=archive.ID)


class Forget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wrong: str = Field(min_length=1, max_length=80)


class Learn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: str | None = Field(default=None, pattern=archive.ID)


class Refuse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wrong: str = Field(min_length=1, max_length=80)
    right: str = Field(min_length=1, max_length=80)


class Words(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20000)


def install(app, base, store, center, read, write, transcribe, fonts, audio, library_folder, products_dir, delete_entry, gadgets, device, buttons, screen, watch, dictate_to_page, board_dir, handwriting=None, plans=None, pinecam=("http://127.0.0.1:8100", ""), rewriter=None, parts=None, firmware=None, share=None, ownwords=None):
    from .page_folders import PageFolders
    folders = app.state.page_folders = PageFolders(store, board_dir.parent)
    models.install(app, base, store, read, write, folders)
    # Read once at start: open windows reload when Spark has restarted onto a different page.
    app.state.notebook_version = hashlib.sha1((Path(__file__).parent / "static/notebook.html").read_bytes()).hexdigest()[:12]

    @app.get("/notebook", response_class=HTMLResponse)
    def notebook():
        return HTMLResponse((Path(__file__).parent / "static/notebook.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-cache"})

    @app.get("/notebook/report", response_class=HTMLResponse)
    def report_page():
        """The computer report. PineLink on the computer fills it; here it is empty."""
        return HTMLResponse((Path(__file__).parent / "static/report.html").read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})

    @app.get("/notebook/icon.png")
    def notebook_icon():
        """What a phone shows on its home screen."""
        return FileResponse(Path(__file__).parent / "static/pinenote.png", media_type="image/png")

    @app.get(base + "/notebook/clips")
    def clip_list(client=read):
        """The rolling clipboard: macros first, then what was copied last."""
        with store.connection() as db:
            return {"items": clips.listing(db)}

    @app.post(base + "/notebook/clips")
    def clip_add(req: NewClip, client=write):
        try:
            with store.connection() as db:
                return clips.add(db, **req.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post(base + "/notebook/clips/{cid}")
    def clip_change(cid: str, req: ClipChange, client=write):
        try:
            with store.connection() as db:
                clips.change(db, cid, **req.model_dump())
        except KeyError as exc:
            raise HTTPException(404, "That is no longer on the clipboard") from exc
        return {"ok": True}

    @app.get(base + "/notebook/projects")
    def products(client=read):
        return {"items": [{**{k: p[k] for k in ("id", "name", "icon")}, "own": bool(p.get("own")), "crop": p.get("crop")} for p in archive.projects()]}

    @app.get(base + "/notebook/products")
    def own_products(have: float = 0, client=read):
        """Products made from tags, for the desktop's dictation pill. `items` is null when nothing changed since `have`."""
        with store.connection() as db:
            version = archive.products_changed(db)
        items = [{"id": p["id"], "name": p["name"], "words": p["pattern"], "icon": p["icon"]} for p in archive.projects() if p.get("own") or p.get("taught")]
        return {"version": version, "items": None if version == have else items}

    @app.post(base + "/notebook/products")
    async def product_save(request: Request, name: str = Query(min_length=1, max_length=64), x: float = Query(ge=0, le=1), y: float = Query(ge=0, le=1),
                           size: float = Query(gt=0, le=1), start: float = Query(0, ge=0, le=86400), end: float = Query(0, ge=0, le=86400), bounce: bool = False,
                           client=write):
        """The icon for a tag. The body is the picture, GIF or video; without one, the last file is cut again."""
        name = re.sub(r"\s+", " ", name).strip()
        pid = product_icons.product_id(name)
        if not pid:
            raise HTTPException(422, "Type the tag's name first")
        products_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=products_dir, prefix="new-", delete=False) as draft:
            total = 0
            path = Path(draft.name)
            try:
                async for part in request.stream():
                    total += len(part)
                    if total > product_icons.MAX_FILE:
                        raise HTTPException(413, "That file is over 60 MB. Try a shorter clip.")
                    draft.write(part)
            except BaseException:
                draft.close()
                path.unlink(missing_ok=True)
                raise
        try:
            if total:
                with path.open("rb") as file:
                    what = product_icons.kind(file.read(16))
                source = f"{hashlib.sha1(pid.encode()).hexdigest()[:16]}-{uuid.uuid4().hex[:8]}.{what}"
                from_file = path
            else:
                own = next((p for p in archive.projects() if p["id"] == pid and p.get("source")), None)
                source = own and own["source"]
                if not source:
                    raise HTTPException(422, "Paste a picture, GIF or video first")
                from_file = products_dir / source
            size = min(size, 1)
            crop = {"x": min(x, 1 - size), "y": min(y, 1 - size), "size": size, "start": start, "end": end, "bounce": bounce}
            icon = await asyncio.to_thread(product_icons.make, from_file, **crop)
            if total:
                path.replace(products_dir / source)

            def keep():
                with store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    return archive.save_product(db, name, icon, source, crop)
            before = next((p["source"] for p in archive._own if p["id"] == pid), None)
            await asyncio.to_thread(keep)
            if before and before != source:
                (products_dir / before).unlink(missing_ok=True)  # the file the replaced icon was cut from
        except FileNotFoundError:
            raise HTTPException(404, "The original file is gone. Paste it again.")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        except RuntimeError as exc:
            raise HTTPException(503, str(exc))
        finally:
            path.unlink(missing_ok=True)
        return {"id": pid, "bytes": len(icon)}

    def own_product(pid):
        found = next((p for p in archive._own if p["id"] == pid), None)
        if found is None:
            raise HTTPException(404, "That tag has no icon of its own")
        return found

    @app.get(base + "/notebook/products/{pid}/original")
    def product_original(pid: str = RoutePath(max_length=40), client=read):
        """The file an icon was cut from, to cut it again."""
        found = own_product(pid)
        path = products_dir / found["source"]
        if not path.is_file():
            raise HTTPException(404, "The original file is gone. Paste it again.")
        return FileResponse(path, media_type=product_icons.MIME[path.suffix[1:]])

    @app.post(base + "/notebook/products/{pid}/delete")
    def product_delete(pid: str = RoutePath(max_length=40), client=write):
        own_product(pid)
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            archive.remove_product(db, pid)
        return {"id": pid}

    told = news.News(store)
    stagefright.mend(store)

    def named(client, pc=""):
        """The name a device was let in under. Computers with PineLink share one, so PineLink adds its own."""
        did = client.get("device")
        return (next((d["name"] for d in share.kept["devices"] if d["id"] == did), "") if did and share else "") or pc.strip()

    @app.get(base + "/notebook/days")
    def days(view: View = "all", q: str = Query("", max_length=1000), project: str | None = None,
             book: str | None = Query(None, pattern=_BOOK_ID), workspace: Literal["requests", "notebooks"] | None = None, client=read):
        with store.connection() as db:
            return {**archive.days(db, view=view, q=q, project=project, book=book, workspace=workspace), "page": app.state.notebook_version}

    @app.get(base + "/notebook/kinds")
    def kinds(client=read):
        """What the widget's list can be narrowed to."""
        with store.connection() as db:
            return archive.kinds(db)

    @app.get(base + "/notebook/pages")
    def pages(view: View = "all", q: str = Query("", max_length=1000), project: str | None = None,
              day: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"), order: Literal["newest", "oldest", "notebook", "edited", "active"] = "newest",
              limit: int = Query(500, ge=1, le=2000), offset: int = Query(0, ge=0),
              book: str | None = Query(None, pattern=_BOOK_ID), inline: bool = False, workspace: Literal["requests", "notebooks"] | None = None, client=read):
        with store.connection() as db:
            found = archive.listing(db, limit, offset, order, view=view, q=q, project=project, day=day, book=book, inline=inline, workspace=workspace)
        # Hundreds of entries: FastAPI would look at every value one by one first.
        return Response(json.dumps(found, ensure_ascii=False, separators=(",", ":")), media_type="application/json")

    @app.get(base + "/notebook/export")
    def export(view: View = "all", q: str = Query("", max_length=1000), project: str | None = None,
               format: Literal["md", "json"] = "md", client=read):
        with store.connection() as db:
            items = archive.listing(db, -1, 0, "oldest", view=view, q=q, project=project, failures=True)["items"]
        body = archive.markdown(items) if format == "md" else json.dumps(items, ensure_ascii=False, indent=1)
        return Response(body, media_type="text/markdown" if format == "md" else "application/json",
                        headers={"Content-Disposition": f'attachment; filename="pinespeak-{view}.{format}"'})

    @app.post(base + "/notebook/plans")
    async def plan(req: MakePlan, client=write):
        """Start making one page, or questions, out of several entries."""
        try:
            return plans.start(req.ids, req.kind, [a.model_dump() for a in req.answers])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get(base + "/notebook/plans/{job}")
    async def plan_state(job: str, client=read):
        if job not in plans.jobs:
            raise HTTPException(404, "Spark restarted before this was finished. Start it again")
        return plans.jobs[job]

    @app.post(base + "/notebook/plans/{job}/stop")
    async def plan_stop(job: str, client=write):
        if job not in plans.jobs:
            raise HTTPException(404, "It is no longer running")
        return plans.stop(job)

    @app.post(base + "/notebook/pages")
    def create(req: NewPage, win: str = Query("", max_length=40), pc: str = Query("", max_length=80), client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                made = archive.create(db, req.page, req.title, req.tags, req.idea, req.board, empty=bool(req.book or req.parent), parent=req.parent, book=req.book)
            except KeyError as exc:
                raise HTTPException(404, "Notebook or parent page not found") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            news.touch(db, made["id"], named(client, pc), win)
        fonts.pack(made["page"])
        if not folders.sync_saved(made["id"]):
            made["folder_pending"] = True
        return made

    @app.post(base + "/notebook/pages/{pid}/take-out")
    def take_out(req: TakeOut, pid: str = RoutePath(pattern=archive.ID), client=write):
        """Words of an entry become an entry of their own."""
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                made = archive.take_out(db, pid, req.page, req.keep)
            except KeyError as exc:
                raise HTTPException(404, "Page not found") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        fonts.pack(made["page"] or "")
        if not folders.sync_saved(made["id"]):
            made["folder_pending"] = True
        folders.sync_saved(pid)
        return made

    @app.post(base + "/notebook/pages/{pid}/to-notebook")
    def add_to_new_notebook(req: ToNotebook, pid: str = RoutePath(pattern=archive.ID), client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                result = archive.to_notebook(db, pid, req.name, req.selection.model_dump() if req.selection is not None else None)
            except KeyError as exc:
                raise HTTPException(404, "Page not found") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        fonts.pack(result["page"]["page"] or "")
        page_saved = folders.sync_saved(result["page"]["id"])
        books_saved = folders.sync_notebooks_saved()
        if not page_saved or not books_saved:
            result["folder_pending"] = True
        return result

    @app.post(base + "/notebook/board")
    async def board_add(request: Request, name: str = Query(min_length=1, max_length=400), page: str | None = Query(None, pattern=archive.ID),
                        folder: str = Query("", max_length=2000), fit: bool = False, asset: bool = False, win: str = Query("", max_length=40), pc: str = Query("", max_length=80), client=write):
        """Put a file on the Quick Board, or add it to a page. The body is the file; `folder` is its place in a dropped folder.

        Pictures of a document (`fit`, or any page that is not on the board) are kept at 5 MB at most; the board hands files on as they are."""
        length = int(request.headers.get("content-length") or 0)
        board_dir.mkdir(parents=True, exist_ok=True)
        if length > board.MAX_FILE:
            raise HTTPException(413, "That file is over 8 GB")
        if shutil.disk_usage(board_dir).free - length < board.KEEP_FREE:
            raise HTTPException(507, "Spark's disk is nearly full")
        blob, digest, size = uuid.uuid4().hex, hashlib.sha256(), 0
        draft, path, kept = board_dir / ("new-" + blob), board_dir / blob, False
        try:
            with draft.open("wb") as file:
                async for part in request.stream():
                    size += len(part)
                    if size > board.MAX_FILE:
                        raise HTTPException(413, "That file is over 8 GB")
                    digest.update(part)
                    await asyncio.to_thread(file.write, part)
            if length and size != length:
                raise HTTPException(400, "The file did not arrive whole. Try again.")
            draft.replace(path)

            def fitting():
                if asset or not page or folder or board.kind(name) != "Pictures":
                    return name, size, digest.hexdigest()
                with store.connection() as db:
                    row = db.execute("SELECT board FROM prompts WHERE id=?", (page,)).fetchone()
                if row is None or row["board"] and not fit:
                    return name, size, digest.hexdigest()
                now = pictures.fit(path, name)
                with path.open("rb") as file:
                    return now, path.stat().st_size, hashlib.file_digest(file, "sha256").hexdigest()
            name, size, sha = await asyncio.to_thread(fitting)

            def keep():
                with store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    pid = page or archive.create(db, "", (board.clean_folder(folder).split("/")[0] if folder else "") or board.clean_name(name), board=True, empty=True)["id"]
                    fid = board.add(db, pid, name, blob, size, sha, folder)
                    if asset or board.kind(name) == "3D":
                        db.execute("INSERT OR IGNORE INTO notebook_asset_files VALUES(?)", (fid,))
                    if win or not page:  # by hand in a window: the picture of a prompt comes without one
                        news.touch(db, pid, named(client, pc), win, fid if page else None)
                    return {**archive.get(db, pid), "uploaded_file": models.file_info(board.get(db, fid))}
            made = await asyncio.to_thread(keep)
            kept = True
            if not await asyncio.to_thread(folders.sync_saved, made["id"]):
                made["folder_pending"] = True
            return made
        except KeyError:
            raise HTTPException(404, "Page not found")
        finally:
            draft.unlink(missing_ok=True)
            if not kept:
                path.unlink(missing_ok=True)

    # ---- videos of other sites
    web = app.state.videos = web_videos.Videos(store, board_dir.parent / "videos")

    @app.post(base + "/notebook/videos/known")
    def videos_known(req: VideoLinks, client=read):
        """Which of these links are a video of a known site. Nothing is asked online."""
        return {"links": web.known(req.links)}

    @app.get(base + "/notebook/videos/about")
    async def videos_about(url: str = Query(min_length=8, max_length=4000), client=read):
        """The title and length of a video, from its site."""
        try:
            row = await web.about(url)
        except web_videos.VideoError as exc:
            raise HTTPException(422, str(exc))
        return {"site": row["site"], "title": row["title"], "seconds": row["seconds"], "picture": row["picture"] is not None}

    @app.get(base + "/notebook/videos/picture")
    async def videos_picture(url: str = Query(min_length=8, max_length=4000), client=read):
        try:
            row = await web.about(url)
        except web_videos.VideoError as exc:
            raise HTTPException(404, str(exc))
        if row["picture"] is None:
            raise HTTPException(404, "This video has no picture")
        return Response(row["picture"], media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"})

    @app.post(base + "/notebook/videos/get")
    async def videos_get(req: VideoGet, client=write):
        """Fetch a video, or its sound alone, to play or keep it. Answers at once; asked again it says how far it is."""
        try:
            return web.shown(web.get(req.url, req.what))
        except web_videos.VideoError as exc:
            raise HTTPException(422, str(exc))

    def fetched(key):
        job = web.jobs.get(key)
        if job is None or job["state"] == "done" and not Path(job["path"]).is_file():
            raise HTTPException(404, "Fetch the video again")
        return job

    @app.get(base + "/notebook/videos/get/{key}")
    async def videos_far(key: str = RoutePath(pattern=board.ID), client=read):
        return web.shown(fetched(key))

    @app.get(base + "/notebook/videos/file/{key}")
    async def videos_file(key: str = RoutePath(pattern=board.ID), save: bool = False, client=read):
        job = fetched(key)
        if job["state"] != "done":
            raise HTTPException(409, "It is still being fetched")
        name = web.name(job)
        return FileResponse(job["path"], media_type=board.media_type(name), filename=name, content_disposition_type="attachment" if save else "inline",
                            headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})

    @app.post(base + "/notebook/videos/keep")
    async def videos_keep(req: VideoKeep, pc: str = Query("", max_length=80), client=write):
        """Put a fetched video into a page, as a file of the page's own."""
        job = fetched(req.id)
        if job["state"] != "done":
            raise HTTPException(409, "It is still being fetched")

        def keep():
            source, blob = Path(job["path"]), uuid.uuid4().hex
            board_dir.mkdir(parents=True, exist_ok=True)
            size, path = source.stat().st_size, board_dir / blob
            if shutil.disk_usage(board_dir).free - size < board.KEEP_FREE:
                raise HTTPException(507, "Spark's disk is nearly full")
            try:
                shutil.copyfile(source, path)
                with path.open("rb") as file:
                    sha = hashlib.file_digest(file, "sha256").hexdigest()
                with store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    fid = board.add(db, req.page, web.name(job), blob, size, sha)
                    news.touch(db, req.page, named(client, pc), req.win, fid)
                    return {"page": archive.get(db, req.page), "file": fid}
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        try:
            return await asyncio.to_thread(keep)
        except KeyError:
            raise HTTPException(404, "Page not found")

    pinecam = camera.PineCam(*pinecam)
    filming = asyncio.Semaphore(2)

    @app.get(base + "/notebook/camera/frame")
    async def camera_frame(client=read):
        """What PineCam sees now."""
        try:
            return Response((await pinecam.get("/frame.jpg")).content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
        except camera.CameraError as exc:
            raise HTTPException(503, str(exc))

    @app.get(base + "/notebook/camera/live")
    async def camera_live(request: Request, client=read):
        """PineCam's moving picture, as fast as the camera makes it."""
        if request.headers.get("x-pine-live") != "1":
            raise HTTPException(426, "PineLink on this computer is still updating")  # an older one would wait for the end of it
        try:
            feed = await pinecam.open("/live.mjpg?fps=30")
        except camera.CameraError as exc:
            raise HTTPException(503, str(exc))
        return StreamingResponse(feed, media_type="multipart/x-mixed-replace; boundary=pinecam", headers={"Cache-Control": "no-store"})

    @app.get(base + "/notebook/radio/live")
    async def radio_live(request: Request, client=read):
        """Pine Box radio, for the people who hear it in place of your voice."""
        if request.headers.get("x-pine-live") != "1":
            raise HTTPException(426, "PineLink on this computer is still updating")
        try:
            feed = await center.radio()
        except commands.CommandError as exc:
            raise HTTPException(503, str(exc))
        return StreamingResponse(feed, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    @app.get(base + "/notebook/camera/clip")
    async def camera_clip(seconds: int = Query(5, ge=1, le=20), client=read):
        """The next seconds of PineCam as an MP4."""
        try:
            return Response((await pinecam.get(f"/clip.mp4?seconds={seconds}", seconds + 25)).content, media_type="video/mp4", headers={"Cache-Control": "no-store"})
        except camera.CameraError as exc:
            raise HTTPException(503, str(exc))

    @app.post(base + "/notebook/camera/cut")
    async def camera_cut(request: Request, film: int = Query(gt=0, le=camera.INCOMING), start: float = Query(0, ge=0, le=3600), end: float = Query(0, ge=0, le=3600),
                         volume: float = Query(1, ge=0, le=2), crop: str | None = Query(None, max_length=60), drawing: int = Query(0, ge=0, le=20_000_000), client=write):
        """A recording cut to length, as an MP4 under 20 MB. The body is the film's `film` bytes, then the `drawing` bytes of a PNG
        laid over the picture, then a separate sound recording if there is one. `crop` is left,top,width,height between 0 and 1."""
        kept = None
        if crop:
            try:
                kept = tuple(float(n) for n in crop.split(","))
            except ValueError:
                kept = ()
            if len(kept) != 4 or not (0 <= kept[0] < 1 and 0 <= kept[1] < 1 and .001 <= kept[2] <= 1.001 - kept[0] and .001 <= kept[3] <= 1.001 - kept[1]):
                raise HTTPException(422, "That part is not inside the picture")
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > camera.INCOMING:
                raise HTTPException(413, "That recording is too large")
        if len(body) < film + drawing:
            raise HTTPException(400, "The recording did not arrive whole. Try again")
        try:
            async with filming:
                made = await camera.cut(bytes(body[:film]), bytes(body[film + drawing:]), start, end, volume, kept, bytes(body[film:film + drawing]))
        except camera.CameraError as exc:
            raise HTTPException(422, str(exc))
        return Response(made, media_type="video/mp4")

    @app.get(base + "/notebook/spoken")
    def when_it_began(session: str | None = Query(None, max_length=120), ago: float | None = Query(None, ge=-30, le=86400),
                      mark: int | None = Query(None, ge=1, le=60), client=read):
        """One recording, by its name or by how many seconds ago it began, and the page its words are on.
        With `mark`, the page of what was said before that press on the pendant's button.

        Ages, not times: the clocks of the computers and of the pendant differ."""
        now = time.time()
        with store.connection() as db:
            find = "SELECT session_id,recording_started_at AS began,client_name FROM dictation_traces WHERE recording_started_at IS NOT NULL AND "
            if session is not None:
                row = db.execute(find + "session_id=?", (session,)).fetchone()
            elif ago is not None:
                row = db.execute(find + "recording_started_at BETWEEN ? AND ? ORDER BY abs(recording_started_at-?) LIMIT 1", (now - ago - 8, now - ago + 8, now - ago)).fetchone()
            else:
                raise HTTPException(422, "Say which recording")
            if row is None:
                return {"session": None, "ago": None, "page": None, "pc": None}
            page = db.execute("SELECT coalesce((SELECT host.id FROM prompts host WHERE host.id=p.inline_in AND host.removed_at IS NULL),p.id) FROM prompts p "
                              "WHERE p.removed_at IS NULL AND p.id IN (SELECT 'recording:'||id FROM recordings WHERE session_id=? UNION SELECT ?) LIMIT 1",
                              (row["session_id"], "capture:" + row["session_id"])).fetchone()
            if page and mark and parts:
                part = parts.page(db, row["session_id"], mark)
                page = page if part is False else (part,)
        return {"session": row["session_id"], "ago": round(now - row["began"], 3), "page": page[0] if page else None, "pc": row["client_name"]}

    @app.get(base + "/notebook/board/shared")
    def board_shared(client=read):
        """What the shared folder should hold, for the PC that fills it."""
        with store.connection() as db:
            return {"items": board.shared(db)}

    @app.get(base + "/notebook/folders/shared")
    def page_folders_shared(history: bool = False, client=read):
        result = folders.shared()
        if not history:
            # Older PineLink backups reject unknown root names; upgraded clients opt in.
            result["items"] = [file for file in result["items"] if file["relative"] != "history.json"]
        return result

    @app.get(base + "/notebook/pages/{pid}/folder")
    def page_folder(pid: str = RoutePath(pattern=archive.ID), client=read):
        try:
            return folders.manifest(pid)
        except KeyError as exc:
            raise HTTPException(404, "Page not found") from exc

    @app.get(base + "/notebook/folders/{pid}/files/{relative:path}")
    def page_folder_file(relative: str, pid: str = RoutePath(pattern=archive.ID), client=read):
        try:
            path = folders.file(pid, relative)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(404, "Page file not found") from exc
        return FileResponse(path, media_type="application/octet-stream", filename=path.name,
                            headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})

    @app.get(base + "/notebook/pages/{pid}/bundle")
    def page_bundle(pid: str = RoutePath(pattern=archive.ID), client=read):
        try:
            packed = folders.bundle(pid)
        except KeyError as exc:
            raise HTTPException(404, "Page not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        def chunks():
            try:
                while chunk := packed.read(1024 * 1024):
                    yield chunk
            finally:
                packed.close()
        return StreamingResponse(chunks(), media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="' + pid.replace(":", "_") + '.zip"'})

    @app.post(base + "/notebook/pages/import")
    async def import_page_bundle(request: Request, book: str | None = Query(None, pattern=_BOOK_ID), client=write):
        from .page_folders import MAX_IMPORT_BYTES
        size = 0
        with tempfile.SpooledTemporaryFile(max_size=8 << 20, mode="w+b") as packed:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_IMPORT_BYTES:
                    raise HTTPException(413, "That page bundle is too large")
                await asyncio.to_thread(packed.write, chunk)
            packed.seek(0)
            try:
                return await asyncio.to_thread(folders.import_bundle, packed, book)
            except KeyError as exc:
                raise HTTPException(404, "Destination notebook not found") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except OSError as exc:
                raise HTTPException(507, "The page bundle could not be stored: " + str(exc)) from exc

    @app.get(base + "/notebook/board/words/{pid}")
    def board_words(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            row = db.execute("SELECT text,title FROM prompts WHERE id=? AND board=1 AND text!=''", (pid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Page not found")
        return Response(board.words(row)[2], media_type="application/octet-stream")

    def stored(fid):
        with store.connection() as db:
            row = board.get(db, fid)
        if row is None or not (board_dir / row["blob"]).is_file():
            raise HTTPException(404, "This file is no longer kept")
        return row, board_dir / row["blob"]

    @app.get(base + "/notebook/files/{fid}")
    def board_file(fid: str = RoutePath(pattern=board.ID), client=read):
        row, path = stored(fid)
        return FileResponse(path, media_type=board.media_type(row["name"]), filename=row["name"],
                            headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})

    @app.get(base + "/notebook/files/{fid}/look")
    def board_look(fid: str = RoutePath(pattern=board.ID), client=read):
        """What stands for a picture or a film in the list: the frame that was chosen, or one from its beginning."""
        with store.connection() as db:
            had = db.execute("SELECT jpeg FROM file_looks WHERE file=?", (fid,)).fetchone()
        if had is None:
            row, path = stored(fid)
            jpeg = board.look(path, row["name"])
            if not jpeg:
                raise HTTPException(415, "This file has no picture")
            with store.connection() as db:
                db.execute("INSERT OR IGNORE INTO file_looks(file,jpeg) SELECT id,? FROM prompt_files WHERE id=?", (jpeg, fid))
        return Response(had["jpeg"] if had else jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @app.post(base + "/notebook/files/{fid}/look")
    def board_look_choose(req: FileLook, fid: str = RoutePath(pattern=board.ID), client=write):
        """Choose that frame, and the part of it. Without either, it is chosen automatically again."""
        row, path = stored(fid)
        if req.crop and (req.crop[0] + req.crop[2] > 1.0001 or req.crop[1] + req.crop[3] > 1.0001):
            raise HTTPException(422, "The frame is outside the picture")
        own = req.seconds is not None or req.crop is not None
        jpeg = board.look(path, row["name"], req.seconds, req.crop) if own else None
        if own and not jpeg:
            raise HTTPException(415, "This file has no picture")
        now = time.time()
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM file_looks WHERE file=?", (fid,))
            if own:
                db.execute("INSERT INTO file_looks VALUES(?,?,?,?,?)", (fid, req.seconds, json.dumps(req.crop) if req.crop else None, jpeg, now))
            db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, row["page"]))
            return archive.get(db, row["page"])

    @app.get(base + "/notebook/files/{fid}/look/choice")
    def board_look_choice(fid: str = RoutePath(pattern=board.ID), client=read):
        with store.connection() as db:
            had = db.execute("SELECT seconds,crop FROM file_looks WHERE file=? AND chosen_at IS NOT NULL", (fid,)).fetchone()
        return {"seconds": had["seconds"], "crop": json.loads(had["crop"]) if had["crop"] else None} if had else {"seconds": None, "crop": None}

    @app.post(base + "/notebook/files/{fid}/delete")
    def board_file_delete(fid: str = RoutePath(pattern=board.ID), client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = board.get(db, fid)
            if row is None:
                raise HTTPException(404, "This file is no longer kept")
            # What is shown as one folder is deleted as one.
            unused = board.remove(db, board.of_page(db, row["page"], row["top"]) if row["top"] else [row])
            page = archive.get(db, row["page"])
        board.discard(board_dir, unused)
        if not folders.sync_saved(row["page"]):
            page["folder_pending"] = True
        return page

    @app.get(base + "/notebook/pages/{pid}/contents")
    def board_contents(pid: str = RoutePath(pattern=archive.ID), client=read):
        """Every file on a page, with its place in its folder."""
        with store.connection() as db:
            owners = {}
            for m in db.execute("SELECT file,resources FROM notebook_models WHERE file IN (SELECT id FROM prompt_files WHERE page=?)", (pid,)):
                for fid in json.loads(m["resources"]):
                    if fid != m["file"]:
                        owners.setdefault(fid, m["file"])
            return {"items": [{**{k: r[k] for k in ("id", "name", "top", "folder", "kind", "size")},
                               "model_resource": r["id"] in owners, "source_id": owners.get(r["id"])} for r in board.of_page(db, pid)]}

    @app.get(base + "/notebook/pages/{pid}/references")
    def page_references(pid: str = RoutePath(pattern=archive.ID), client=read):
        """The Quick Board entries this page talks about and the words that say so; for an entry, also where it is mentioned."""
        with store.connection() as db:
            try:
                answer = references.of_page(db, pid)
            except KeyError:
                raise HTTPException(404, "Page not found")
            for ref in answer["refs"]:
                item = archive.get(db, ref["id"])
                ref.update(files=item["files"], text=item["text"][:300])
        return answer

    @app.post(base + "/notebook/pages/{pid}/references")
    def reference_change(req: Reference, pid: str = RoutePath(pattern=archive.ID), client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                references.choose(db, pid, req.entry, req.shown)
            except KeyError:
                raise HTTPException(404, "Page not found")
        return page_references(pid, client)

    @app.post(base + "/notebook/board/words/{pid}")
    def entry_words(req: EntryWords, pid: str = RoutePath(pattern=archive.ID), client=write):
        """The words an entry goes by when people talk about it."""
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                references.change_words(db, pid, req.add, req.drop, req.restore)
            except KeyError:
                raise HTTPException(404, "That is not in PineShare")
        return page_references(pid, client)

    def kept(db, key, empty):
        row = db.execute("SELECT value FROM library_metadata WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else empty

    def keep(db, key, value):
        db.execute("INSERT INTO library_metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    def transition_now(db):
        return {"design": kept(db, "page_transition", None), "pages": kept(db, "page_transition_pages", {})}

    @app.get(base + "/notebook/programs")
    def programs(client=read):
        """The icons of the programs words went to, by the program's name."""
        with store.connection() as db:
            return {"items": kept(db, "program_icons", {})}

    @app.post(base + "/notebook/programs")
    def program_icon(req: ProgramIcon, client=write):
        try:
            png = base64.b64decode(req.icon, validate=True)
        except binascii.Error:
            png = b""
        name = archive.program_key(req.window)
        if not name or not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(422, "That is not an icon")
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            icons = kept(db, "program_icons", {})
            if icons.get(name) != req.icon:
                icons.pop(name, None)
                icons[name] = req.icon
                keep(db, "program_icons", dict(list(icons.items())[-200:]))
        return {"name": name}

    @app.get(base + "/notebook/people")
    def people(client=read):
        """The pictures of the people words were typed to, by their names as in archive.where."""
        with store.connection() as db:
            return {"items": {name: p["icon"] for name, p in kept(db, "people", {}).items()}}

    @app.post(base + "/notebook/people")
    def portrait(req: Portrait, client=write):
        try:
            png = base64.b64decode(req.icon, validate=True)
        except binascii.Error:
            png = b""
        person = archive.person_in(req.window)
        if not person or not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(422, "That is not a person's picture")
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            known = kept(db, "people", {})
            known.pop(person[1], None)
            known[person[1]] = {"icon": req.icon, "app": person[0], "at": time.time()}
            keep(db, "people", dict(list(known.items())[-300:]))
        return {"name": person[1]}

    @app.get(base + "/notebook/transition")
    def transition(client=read):
        """What plays beside a page as it opens, the same on every computer, and the pages that differ."""
        with store.connection() as db:
            return transition_now(db)

    @app.post(base + "/notebook/transition")
    def transition_change(req: Transition, client=write):
        fonts.pack("".join(f'<p style="font-family:{name}">' for name in (req.time_font, req.day_font)))
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            keep(db, "page_transition", req.model_dump())
            return transition_now(db)

    @app.post(base + "/notebook/transition/page")
    def transition_page(req: TransitionPage, client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            pages = kept(db, "page_transition_pages", {})
            pages.pop(req.id, None)
            if req.on is not None:
                pages[req.id] = req.on
            keep(db, "page_transition_pages", dict(list(pages.items())[-5000:]))
            return transition_now(db)

    def lettering_now(db):
        return {"all": kept(db, "page_lettering", {}), "pages": kept(db, "page_lettering_pages", {})}

    @app.get(base + "/notebook/lettering")
    def lettering(client=read):
        """The fonts of every page, the same on every computer, and the pages with their own."""
        with store.connection() as db:
            return lettering_now(db)

    @app.post(base + "/notebook/lettering")
    def lettering_change(req: Lettering, client=write):
        fonts.pack("".join(f'<p style="font-family:{name}">' for name in (req.title_font, req.body_font) if name))
        own = req.model_dump(exclude_none=True, exclude={"id"})
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if req.id is None:
                keep(db, "page_lettering", own)
            else:
                pages = kept(db, "page_lettering_pages", {})
                pages.pop(req.id, None)
                if own:
                    pages[req.id] = own
                keep(db, "page_lettering_pages", dict(list(pages.items())[-5000:]))
            return lettering_now(db)

    @app.get(base + "/notebook/board/matching")
    def matching(client=read):
        with store.connection() as db:
            return references.settings(db)

    @app.post(base + "/notebook/board/matching")
    def matching_change(req: Matching, client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return references.save_settings(db, req.level, req.ignore)

    @app.post(base + "/notebook/files/{fid}/words")
    async def board_hear(fid: str = RoutePath(pattern=board.ID), client=write):
        """What is said in a film or recording."""
        row, path = stored(fid)
        if not board.can_hear(row["name"]):
            raise HTTPException(422, "There is no speech to write down in this kind of file")
        pieces, said = board.sound(path, row["name"]), []
        try:
            while (pcm := await asyncio.to_thread(next, pieces, None)) is not None:
                said.append((await transcribe(pcm))["text"].strip())
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(422, str(exc))
        except Exception as exc:
            raise HTTPException(503, "Spark speech recognition is unavailable") from exc
        finally:
            await asyncio.to_thread(pieces.close)
        return {"text": store.apply_saved_vocabulary("\n\n".join(filter(None, said)))}

    @app.get(base + "/notebook/fonts")
    def font_list(client=read):
        """Every family in the shared font folder, and any a page still uses."""
        return {"items": fonts.listing()}

    @app.get(base + "/notebook/fonts/{fid}")
    def font_file(fid: str = RoutePath(pattern=font_library.ID), client=read):
        try:
            data, kind = fonts.file(fid)
        except (KeyError, OSError):
            raise HTTPException(404, "That font is not available")
        return Response(data, media_type=kind)

    @app.post(base + "/notebook/packed")
    def packed(req: Packed, client=read):
        """Pages as one web page that carries its own fonts and pictures."""
        with store.connection() as db:
            items = [archive.get(db, pid) for pid in dict.fromkeys(req.ids)]
        if None in items:
            raise HTTPException(404, "Page not found")
        pages = [i["page"] or "".join("<p>" + html.escape(p).replace("\n", "<br>") + "</p>" for p in i["text"].split("\n\n")) for i in items]
        titled = req.titles and len(items) > 1
        return Response(font_library.document(items[0]["title"], [(i["title"] if titled else None, p) for i, p in zip(items, pages)],
                                              fonts.css("".join(pages))), media_type="text/html; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="pinespeak.html"'})

    def keep_book(changes, bid=None):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                saved = archive.save_book(db, bid, **changes)
            except KeyError:
                raise HTTPException(404, "Notebook or page not found")
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        if not folders.sync_notebooks_saved():
            saved["folder_pending"] = True
        return saved

    @app.get(base + "/notebook/books")
    def book_list(client=read):
        with store.connection() as db:
            return {"items": archive.books(db)}

    @app.get(base + "/notebook/books/{bid}/bundle")
    def book_bundle(bid: str = RoutePath(pattern=_BOOK_ID), client=read):
        try:
            packed = folders.notebook_bundle(bid)
        except KeyError as exc:
            raise HTTPException(404, "Notebook not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(507, "The notebook folder could not be stored: " + str(exc)) from exc
        def chunks():
            try:
                while chunk := packed.read(1024 * 1024):
                    yield chunk
            finally:
                packed.close()
        return StreamingResponse(chunks(), media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="notebook_' + bid + '.zip"'})

    @app.post(base + "/notebook/books")
    def book_create(req: NewBook, client=write):
        return keep_book(req.model_dump())

    @app.post(base + "/notebook/books/{bid}")
    def book_change(req: BookChange, bid: str = RoutePath(pattern=_BOOK_ID), client=write):
        """Rename a notebook, add or take out pages, or remove it. Its pages always stay under their days."""
        return keep_book(req.model_dump(exclude_unset=True), bid)

    @app.get(base + "/notebook/tags")
    def tags(client=read):
        with store.connection() as db:
            return {"items": archive.marked_lines(db)}

    @app.post(base + "/notebook/dictate")
    async def dictate(req: Speech, client=write):
        """Words for the Dictate button: base64 16 kHz mono 16-bit PCM in; the audio is not stored."""
        try:
            pcm = base64.b64decode(req.audio, validate=True)
        except binascii.Error:
            raise HTTPException(422, "Audio is not valid base64")
        if len(pcm) % 2:
            raise HTTPException(422, "Expected 16-bit PCM")
        try:
            result = await transcribe(pcm)
        except Exception as exc:
            raise HTTPException(503, "Spark speech recognition is unavailable") from exc
        return {"text": store.apply_saved_vocabulary(result["text"].strip())}

    @app.get(base + "/notebook/activity")
    def activity(after: str = Query("", max_length=60), limit: int = Query(300, ge=1, le=devices.KEEP_LINES), client=read):
        """Everything PineSpeak is doing, for the rolling log in the status bar."""
        return devices.activity(store, after, limit)

    @app.get(base + "/notebook/syncing")
    def syncing(client=read):
        """What is being fetched from the pendant and written down, for the sign at the top of the window."""
        return devices.syncing(store)

    @app.get(base + "/notebook/devices")
    async def device_list(client=read):
        return {"items": await gadgets.list()}

    @app.get(base + "/notebook/devices/{did}/log")
    def device_log(did: str = RoutePath(pattern=r"^[a-z]{1,20}$"), lines: int = Query(300, ge=1, le=1000), client=read):
        try:
            return gadgets.log(did, lines)
        except KeyError:
            raise HTTPException(404, "Unknown device")

    @app.post(base + "/notebook/devices/{did}/{action}")
    async def device_action(did: str = RoutePath(pattern=r"^[a-z]{1,20}$"), action: str = RoutePath(pattern=r"^[a-z]{1,20}$"), client=device):
        if "write" not in client["scopes"]:
            raise HTTPException(403, "Permission required: write")
        try:
            return {"said": await gadgets.act(did, action), "items": await gadgets.list()}
        except KeyError:
            raise HTTPException(404, "That is not possible right now")
        except (httpx.HTTPError, commands.CommandError) as exc:
            raise HTTPException(503, str(exc) or "No answer")

    rebuilds = board_dir.parent

    @app.post(base + "/notebook/rebuild")
    def rebuild(client=write):
        """F5: this service may not change its own files, so the deploy job, which looks every 20 seconds, is asked to."""
        asked, new = uuid.uuid4().hex, rebuilds / "rebuild-request.new"
        new.write_text(asked)
        new.replace(rebuilds / "rebuild-request")
        return {"id": asked}

    @app.get(base + "/notebook/rebuild")
    def rebuilding(id: str = Query(pattern=r"^[0-9a-f]{32}$"), client=read):
        """What the deploy job has done so far, one line for each step."""
        lines = []
        try:
            for line in (rebuilds / "rebuild-status").read_text("utf-8").splitlines():
                asked, step, kind, text = line.split("\t", 3)
                if asked == id:
                    lines.append({"step": step, "kind": kind, "text": text})
        except (OSError, ValueError):
            pass
        return {"lines": lines, "done": any(n["step"] == "done" for n in lines)}

    # The program as it was read at the start, against the files as they are now. Pages are not part of it: they are read each time.
    def program():
        return {f.name: hashlib.sha256(f.read_bytes()).digest() for f in Path(__file__).parent.glob("*.py")}
    running, looked = program(), {"at": time.monotonic(), "waiting": False}

    @app.get(base + "/notebook/update")
    def update_waiting(client=read):
        """Does this service still run an older program than the one that lies here?"""
        if time.monotonic() - looked["at"] > 10:
            try:
                looked["waiting"] = program() != running
            except OSError:
                pass  # being replaced right now
            looked["at"] = time.monotonic()
        return {"waiting": looked["waiting"]}

    # What the computers install, as it lies here. Their copy from the shared folder can take minutes.
    top = Path(__file__).resolve().parents[1]
    handed = {"sums": {}, "sound": False}

    @app.get(base + "/notebook/parts")
    def parts_view(whole: bool = False, client=read):
        """The parts of PineLink, the window and the widget: their sums, or all of them."""
        try:
            data = {name: (top / place).read_bytes() for name, place in PARTS.items()}
            sums = {name: hashlib.sha256(d).hexdigest() for name, d in data.items()}
            if sums != handed["sums"]:
                sound = True
                for name in ("pinelink/pinelink_service.py", "pinelink/pinelink_cli.py"):
                    try:
                        compile(data[name], name, "exec")
                    except (SyntaxError, ValueError):
                        sound = False
                handed.update(sums=sums, sound=sound)
        except OSError:
            raise HTTPException(503, "The parts are being replaced")
        if not handed["sound"]:
            raise HTTPException(503, "The parts are being replaced")
        return {"parts": sums, **({"data": {n: base64.b64encode(d).decode("ascii") for n, d in data.items()}} if whole else {})}

    @app.get(base + "/notebook/casual")
    async def casual_view(client=read):
        """Is casual speak on, and which document is being spoken?"""
        return {**await asyncio.to_thread(buttons.casual.view), "split": bool(parts and parts.on), "doing": await buttons.doing()}

    @app.get(base + "/notebook/names")
    def names_known(client=read):
        """The products' names and the words that were taught, for a speech engine to expect."""
        taught = [r["right"] for r in store.get_vocabulary()]
        mine = {re.sub(r"\W", "", t).lower() for t in taught}
        return {"names": list(dict.fromkeys([*taught, *(n for n in names.known() if n.lower() not in mine)]))}

    @app.post(base + "/notebook/names")
    def names_right(req: Spelled, client=read):
        """These texts with the products' names and the words that were taught written right. Nothing is kept."""
        rules = store.get_vocabulary()
        return {"texts": [store.spell(t, rules) for t in req.texts]}

    @app.post(base + "/notebook/stagefright")
    def stagefright_said(req: Transcript, client=write):
        """What was said in one of StageFright's recordings, from the computer that made it."""
        try:
            rules = store.get_vocabulary()
            with store.connection() as db:
                return stagefright.take(db, req.key, req.text, spell=lambda text: store.spell(text, rules), video=req.video, pc=req.pc, recorded=req.recorded, seconds=req.seconds, takes=req.takes, title=req.title)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get(base + "/notebook/stagefright/{pid}")
    def stagefright_of(pid: str = RoutePath(pattern=archive.ID), client=read):
        """Which recording an entry was written down from, and the computer that has it."""
        with store.connection() as db:
            row = db.execute("SELECT key,pc,video,seconds FROM stagefright WHERE prompt=?", (pid,)).fetchone()
        if not row:
            raise HTTPException(404, "This is not one of StageFright's recordings")
        return dict(row)

    @app.post(base + "/notebook/music")
    async def music_expected(req: MusicExpected, client=write):
        """The anxiety sound begins so many seconds into a silence (null: not at all). It must not pass for speech."""
        if req.device == "nabu":
            buttons.nabu_music(req.after)
            return {"ok": True}
        try:
            return {"ok": await buttons.music(req.after)}
        except httpx.HTTPError as exc:
            raise HTTPException(503, "The pendant's service did not answer") from exc

    @app.post(base + "/notebook/casual")
    async def casual_do(req: CasualDo, client=write):
        """What a click on the desktop widget does, and the same from the Notebook."""
        speech = buttons.casual
        if req.do in ("split", "whole"):  # does the pendant's button, pressed while it records, begin a new request?
            if parts is None:
                raise HTTPException(404, "That is not possible right now")
            parts.switch(req.do == "split")
            return {**speech.view(), "split": parts.on}
        if req.do in ("on", "off"):
            return speech.switch(req.do == "on")
        if req.do == "devices":
            return speech.switch(devices=req.devices)
        if req.do == "new":
            return speech.fresh()
        if req.do == "show":
            return speech.show()
        try:
            await buttons.run({"do": req.do, "text": req.text}, "widget:" + uuid.uuid4().hex)
        except commands.CommandError as exc:
            raise HTTPException(422, str(exc))
        except (httpx.HTTPError, LiveError, NotNow) as exc:
            raise HTTPException(503, str(exc) or "That did not work right now")
        return speech.view()

    @app.get(base + "/notebook/buttons")
    def button_view(client=read):
        """What one and three presses of the pendant's button do."""
        return buttons.view()

    @app.post(base + "/notebook/buttons")
    def button_change(req: Presses, client=device):
        if "write" not in client["scopes"]:
            raise HTTPException(403, "Permission required: write")
        try:
            return buttons.save(req.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    def draw(client, change):
        if "write" not in client["scopes"]:
            raise HTTPException(403, "Permission required: write")
        try:
            return change()
        except KeyError:
            raise HTTPException(404, "No such moment or animation")
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(422, str(exc))

    @app.get(base + "/notebook/watch")
    def watching(client=read):
        """Watch mode: what it listens for, how it is doing and what it caught last time."""
        return watch.view()

    @app.post(base + "/notebook/watch")
    def watch_save(req: Watch, client=write):
        try:
            return watch.save(req.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.post(base + "/notebook/watch/{action}")
    async def watch_do(action: Literal["start", "stop"], client=device):
        try:
            await (watch.start() if action == "start" else watch.stop())
        except LiveError as exc:
            raise HTTPException(409, str(exc))
        return watch.view()

    # ---- what changed: in the pendant's firmware, version by version, and in PineSpeak itself, day by day

    @app.get(base + "/notebook/firmware")
    async def firmware_all(client=read):
        await asyncio.to_thread(firmware.scan)
        await firmware.look()
        return await asyncio.to_thread(firmware.view)

    @app.get(base + "/notebook/firmware/{version}")
    def firmware_one(version: str, client=read):
        got = firmware.entry(version)
        if not got:
            raise HTTPException(404, "That version is not known")
        return got

    @app.get(base + "/notebook/firmware/{version}/code")
    def firmware_code(version: str, client=read):
        code = firmware.patch(version)
        if code is None:
            raise HTTPException(404, "The code of that version was not kept")
        return {"code": code}

    # PineNote on the other devices in the house. They can use it, but only a computer with a key of its own lets others in.
    def host(client):
        if client.get("device"):
            raise HTTPException(403, "This is done in PineNote on the computer")

    @app.get(base + "/notebook/share")
    def share_view(client=read):
        return share.view() | {"mine": client.get("device")}

    @app.post(base + "/notebook/share")
    async def share_switch(req: ShareSwitch, client=write):
        host(client)
        await share.switch(req.on)
        return share.view()

    @app.post(base + "/notebook/share/code")
    def share_code(client=write):
        host(client)
        try:
            return share.new_code()
        except ShareNotAllowed as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post(base + "/notebook/share/devices/{did}/remove")
    def share_remove(did: str = RoutePath(pattern=r"^[0-9a-f]{12}$"), client=write):
        if client.get("device") != did:  # a device may sign itself out
            host(client)
        if not share.remove(did):
            raise HTTPException(404, "That device is not known")
        return share.view()

    @app.get(base + "/notebook/share/join")
    def share_known(request: Request):
        """Whether this device was let in before, so that the page knows if it has to ask for the code."""
        return {"known": bool(share.known(request.cookies.get(SHARE_COOKIE)))}

    @app.post(base + "/notebook/share/join")
    def share_join(req: ShareJoin, request: Request):
        own_page(request)
        try:
            device, key = share.join(req.code, req.name, request.client.host if request.client else "")
        except ShareNotAllowed as exc:
            raise HTTPException(403, str(exc)) from exc
        return let_in(device, key, request)

    def own_page(request):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            raise HTTPException(403, "Origin not allowed")

    def let_in(device, key, request):
        store.audit("device-" + device["id"], "share.joined", request.client.host if request.client else "")
        answer = JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})
        answer.set_cookie(SHARE_COOKIE, key, max_age=SHARE_YEAR, httponly=True, samesite="strict", path="/")
        return answer

    @app.post(base + "/notebook/share/ask")
    def share_ask(req: ShareAsk, request: Request):
        """A device asks to be let in. PineNote on the computer shows it."""
        own_page(request)
        try:
            return share.ask(req.name, request.client.host if request.client else "")
        except ShareNotAllowed as exc:
            return {"secret": None, "why": str(exc)}

    @app.post(base + "/notebook/share/asked")
    def share_asked(req: ShareAsked, request: Request):
        own_page(request)
        state, device, key = share.asked(req.secret, request.client.host if request.client else "")
        return let_in(device, key, request) if state == "allowed" else {"ok": False, "state": state}

    @app.post(base + "/notebook/share/asks/{aid}")
    def share_answer(req: ShareAnswer, aid: str = RoutePath(pattern=r"^[0-9a-f]{12}$"), client=write):
        host(client)
        if not share.answer(aid, req.allow):
            raise HTTPException(404, "That device is no longer asking")
        store.audit(client["name"], "share.allowed" if req.allow else "share.turned_away", aid)
        return {"asks": share.asking()}

    # The maker's manual and the firmware's source, read from the folder the pendant's version was built from.
    @app.get(base + "/notebook/manual")
    def manual_all(q: str = Query("", max_length=200), client=read):
        return firmware.manual(q)

    @app.get(base + "/notebook/manual/page")
    def manual_page(id: str = Query(max_length=200), client=read):
        got = firmware.page(id)
        if not got:
            raise HTTPException(404, "That page is not in the manual")
        return got

    @app.get(base + "/notebook/manual/picture")
    def manual_picture(name: str = Query(max_length=200), client=read):
        got = firmware.picture(name)
        if not got:
            raise HTTPException(404, "That picture is not in the manual")
        return FileResponse(got[0], media_type=got[1], headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "private, max-age=86400"})

    # The same, in the words PineSpeak was asked for with, or as one of the robot's templates writes them.
    @app.get(base + "/notebook/own-words")
    def words_all(q: str = Query("", max_length=200), client=read):
        return ownwords.pages(q)

    @app.get(base + "/notebook/own-words/page")
    def words_page(id: str = Query(max_length=40), style: int | None = None, client=read):
        got = ownwords.page(id, style)
        if not got:
            raise HTTPException(404, "That chapter is not in the documentation")
        return got

    @app.post(base + "/notebook/own-words/write")
    async def words_write(req: WriteWords, client=write):
        """Have a template write what is missing of a chapter. Its state is under /notebook/plans."""
        try:
            return ownwords.write(req.id, req.style, req.first)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get(base + "/notebook/source")
    def source_all(q: str = Query("", max_length=200), client=read):
        return firmware.sources(q)

    @app.get(base + "/notebook/source/file")
    def source_one(id: str = Query(max_length=200), client=read):
        got = firmware.source_file(id)
        if not got:
            raise HTTPException(404, "That file is not part of the firmware")
        return got

    @app.get(base + "/notebook/changes")
    def changes_all(client=read):
        return {"items": [{"day": d["day"], "count": len(d["items"]), "title": d["items"][0]["title"]} for d in firmware.changes()]}

    @app.get(base + "/notebook/changes/{day}")
    def changes_day(day: date, client=read):
        got = firmware.day(day.isoformat())
        if not got:
            raise HTTPException(404, "Nothing changed on that day")
        return got

    @app.get(base + "/notebook/screen")
    def screen_view(client=read):
        """The moments the pendant's screen shows, and what it has for each."""
        return screen.view()

    @app.get(base + "/notebook/screen/original")
    def screen_original(client=read):
        return FileResponse(Path(__file__).parent / "static/pendant_screen.json", media_type="application/json")

    @app.get(base + "/notebook/screen/{slot}/frames")
    def screen_frames(slot: str = RoutePath(pattern=r"^[a-z]{1,20}$"), client=read):
        try:
            return {"frames": base64.b64encode(screen.frames(slot)).decode()}
        except KeyError:
            raise HTTPException(404, "No such animation")

    @app.post(base + "/notebook/screen/every")
    async def screen_every(req: Every, client=device):
        """Minutes between idle animations; 0 is never."""
        return draw(client, lambda: screen.set_every(req.minutes))

    @app.post(base + "/notebook/screen/{slot}")
    async def screen_save(req: Animation, slot: str = RoutePath(pattern=r"^[a-z]{1,20}$"), client=device):
        return draw(client, lambda: screen.save(slot, req.name, req.step, base64.b64decode(req.frames, validate=True)))

    @app.post(base + "/notebook/screen/{slot}/original")
    async def screen_reset(slot: str = RoutePath(pattern=r"^[a-z]{1,20}$"), client=device):
        return draw(client, lambda: screen.original(slot))

    @app.post(base + "/notebook/screen/{slot}/show")
    async def screen_show(slot: str = RoutePath(pattern=r"^[a-z]{1,20}$"), client=device):
        try:
            await draw(client, lambda: screen.show(slot))
        except KeyError:
            raise HTTPException(404, "No such moment")
        except NotNow as exc:
            raise HTTPException(503, str(exc))
        return {"ok": True}

    @app.post(base + "/notebook/delete")
    def delete(req: Delete, client=write):
        """Delete pages for good, with the recordings they came from."""
        done = {"deleted": [], "kept": [], "files_left": 0}
        for pid in dict.fromkeys(req.ids):
            try:
                gone = delete_entry(pid, client["name"])
            except KeyError:  # already deleted, perhaps from another computer
                gone = {}
            except StoreConflict as exc:
                done["kept"].append({"id": pid, "reason": str(exc)})
                continue
            done["deleted"].append(pid)
            done["files_left"] += bool(gone.get("files_left"))
        return done

    @app.get(base + "/notebook/erased")
    def erased(after: int = Query(0, ge=0), client=read):
        with store.connection() as db:
            return {"items": archive.erased(db, after)}

    @app.post(base + "/notebook/dictating")
    def dictating(req: Dictating, client=write):
        dictate_to_page(req.on and req.speakers)
        if req.pendant:
            buttons.casual.dictating(req.on)
        return {"on": req.on}

    @app.post(base + "/notebook/focus")
    def focus_page(req: PageFocus, client=write):
        """Renew or release this window's foreground notebook page."""
        try:
            return store.page_dictation.focus(client["name"] + ":" + req.window, req.page, req.sequence, req.claim)
        except KeyError as exc:
            raise HTTPException(404, "Notebook page not found") from exc

    @app.get(base + "/notebook/pages/{pid}/said")
    def said_in(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            return {"items": archive.said_in(db, pid)}

    @app.post(base + "/notebook/inline")
    def inline(req: Inline, client=write):
        """What was heard is in this page now, so it is no entry of its own in the lists."""
        with store.connection() as db:
            try:
                archive.put_inline(db, req.id, req.page)
            except KeyError as exc:
                raise HTTPException(404, "Page not found") from exc
        return {"ok": True}

    @app.get(base + "/notebook/words")
    def corrections(client=read):
        return {"items": spoken.listing(store), "maybe": learning.maybe(store)}

    @app.post(base + "/notebook/words/learn")
    def learn_words(req: Learn, client=write):
        """Learn from what was just corrected by hand on a page."""
        return learning.learn(store, req.page)

    @app.post(base + "/notebook/words/refuse")
    def refuse_word(req: Refuse, client=write):
        learning.settle(store, req.wrong, req.right, True)
        return {"maybe": learning.maybe(store)}

    @app.get(base + "/notebook/words/count")
    def word_count(word: str = Query(max_length=80), client=read):
        return {"pages": spoken.count(store, word)}

    @app.post(base + "/notebook/words")
    def correct_word(req: Correction, client=write):
        """Correct a word heard wrong: in what was said, and from now on."""
        if not req.everywhere and not req.page:
            raise HTTPException(422, "Choose a page first")
        try:
            return {"changed": spoken.correct(store, req.wrong, req.right, req.everywhere, req.page, req.product, req.meaning, client["name"], req.person)}
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.post(base + "/notebook/words/forget")
    def forget_word(req: Forget, client=write):
        spoken.forget(store, req.wrong)
        return {"items": spoken.listing(store)}

    @app.post(base + "/notebook/arrange")
    def arrange(req: Arrange, client=write):
        """Move or copy pages: to a day, under another page, or next to one."""
        try:
            if req.day:
                date.fromisoformat(req.day)
            with store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                options = {"book": req.book} if "book" in req.model_fields_set else {}
                result = {"items": archive.arrange(db, req.ids, req.day, req.parent, req.anchor, req.side, req.copy_pages, **options)}
        except KeyError:
            raise HTTPException(404, "Page not found")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        try:
            folders.sync_changed()
        except (OSError, ValueError, KeyError):
            result["folder_pending"] = True
        return result

    @app.get(base + "/notebook/pages/{pid}")
    def page(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            row = archive.get(db, pid)
        if row is None:
            raise HTTPException(404, "Page not found")
        return row

    @app.get(base + "/notebook/pages/{pid}/edit-info")
    def page_edit_info(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            try:
                return versions.edit_info(db, pid)
            except KeyError as exc:
                raise HTTPException(404, "Page not found") from exc

    @app.post(base + "/notebook/pages/{pid}/activity")
    def page_activity(pid: str = RoutePath(pattern=archive.ID), client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                result = archive.active(db, pid)
            except KeyError as exc:
                raise HTTPException(404, "Page not found") from exc
        if result["changed"] and not folders.sync_saved(pid):
            result["folder_pending"] = True
        return result

    @app.get(base + "/notebook/pages/{pid}/below")
    def pages_below(pid: str = RoutePath(pattern=archive.ID), ids: bool = False, client=read):
        """The sub pages, for the media shown beside the page above them."""
        with store.connection() as db:
            if ids:
                try:
                    return archive.tree_ids(db, pid)
                except KeyError as exc:
                    raise HTTPException(404, "Page not found") from exc
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
            return {"items": archive.below(db, pid)}

    @app.get(base + "/notebook/news")
    async def news_wait(since: float | None = None, asks: str | None = Query(None, max_length=200), client=read):
        """Answers the moment anything changes, or after twenty seconds: what a window shows is never older than that takes."""
        def asking():
            return share.asking() if share and not client.get("device") else []
        mark = lambda: ".".join(a["id"] for a in asking())
        got = await told.wait(since, None if asks is None else lambda: mark() != asks)
        return {**got, "page": app.state.notebook_version, "asks": asking(), "asked": mark()}

    @app.post(base + "/notebook/pages/{pid}")
    def change(req: PageChange, pid: str = RoutePath(pattern=archive.ID), win: str = Query("", max_length=40), pc: str = Query("", max_length=80), on: int | None = None,
               client=write):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                changes, side, conflicts, other_by = req.model_dump(exclude_unset=True), None, [], ""
                seen = changes.pop("seen", None)
                before = db.execute("SELECT page,title FROM prompts WHERE id=?", (pid,)).fetchone()
                who = named(client, pc)
                if before and req.page is not None and seen is not None:  # somebody else may have changed the page meanwhile
                    now, base = versions.ensure(db, pid), versions.line(db, pid, on) or versions.at_time(db, pid, seen)
                    if base and base["blocks"] != now["blocks"]:
                        changes["page"], side, conflicts = versions.join(db, pid, base, archive.clean(req.page), who)
                        other_by = now["by"]
                changed = archive.update(db, pid, changes, client["name"], by=who, other=side)
                if conflicts:
                    versions.add_conflicts(db, pid, versions.head(db, pid)["id"], conflicts, who, other_by)
                    changed = archive.get(db, pid)
                after = db.execute("SELECT page,title FROM prompts WHERE id=?", (pid,)).fetchone()
                if tuple(before) != tuple(after):
                    news.touch(db, pid, who, win)
                if side:
                    changed["merged"] = side  # whoever goes on typing without having seen the rest says so with `on`
            except KeyError:
                raise HTTPException(404, "Page not found")
        if req.page:
            fonts.pack(changed["page"])
        if not folders.sync_saved(pid):
            changed["folder_pending"] = True
        return changed

    @app.post(base + "/notebook/handwriting")
    async def read_handwriting(req: drawn.Handwriting, client=write):
        """Words or math written by hand, as text. Read on Spark itself; nothing leaves the network."""
        try:
            return {"text": await handwriting(req)}
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        except RuntimeError as exc:
            raise HTTPException(503, str(exc))

    @app.get(base + "/notebook/pages/{pid}/audio")
    def recording(pid: str = RoutePath(pattern=r"^(?:recording|capture):[A-Za-z0-9_-]{1,80}$"), client=read):
        """The original recording of something said through the pendant."""
        try:
            if pid.startswith("capture:"):
                return FileResponse(watch.audio(pid.split(":", 1)[1]), media_type="audio/wav", content_disposition_type="inline")
            return FileResponse(audio(pid.split(":", 1)[1]), media_type="audio/ogg", content_disposition_type="inline")
        except KeyError:
            raise HTTPException(404, "This recording is no longer kept")
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.get(base + "/notebook/pages/{pid}/clip")
    def clip(pid: str = RoutePath(pattern=r"^(?:recording|capture):[A-Za-z0-9_-]{1,80}$"), client=read):
        """Which computer the person was at, and which one turned the recording into words."""
        with store.connection() as db:
            return archive.clip(db, pid)

    @app.get(base + "/notebook/pages/{pid}/files")
    def files(pid: str = RoutePath(pattern=archive.ID), client=read):
        """Where PineLink can find this entry's note and recording in the shared library."""
        with store.connection() as db:
            item = archive.get(db, pid)
            if item is None:
                raise HTTPException(404, "Page not found")
            return {"folder": library_folder, "page_folder": "Pages/" + pid.replace(":", "_"), "file": archive.library_file(db, pid),
                    "board": [i["path"] for i in board.shared(db) if i["id"] in {pid, *("file:" + f["id"] for f in board.of_page(db, pid))}], "title": item["title"], "day": item["day"], "audio": item["audio"]}

    @app.get(base + "/notebook/pages/{pid}/revisions")
    def revisions(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            return {"items": archive.revisions(db, pid), "variants": rewrite.variants(db, pid)}

    # ---- every version of a page, what differs, and putting it together
    def put_page(db, pid, client, by, **more):
        """What a decision about versions does to the page."""
        def update(page, row):
            archive.update(db, pid, {"page": page}, client["name"], by=by, **more)
            news.touch(db, pid, by, "")
        return update

    def deciding(pid, work):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                work(db)
                return archive.get(db, pid)
            except KeyError as exc:
                raise HTTPException(404, "That version is no longer there") from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.get(base + "/notebook/pages/{pid}/history")
    def page_history(pid: str = RoutePath(pattern=archive.ID), client=read):
        with store.connection() as db:
            try:
                return {"items": versions.history(db, pid), **versions.open_ones(db, pid)}
            except KeyError as exc:
                raise HTTPException(404, "Page not found") from exc

    def two_sides(db, pid, one, two):
        """The pages behind two names: a version's number, "now", "before:<number>" for the one it was made from, or "proposal:<number>"."""
        def side(name):
            if name == "now":
                return versions.page_of(db, versions.ensure(db, pid))
            if name.startswith("before:"):
                parent = versions.get(db, pid, int(name[7:]))["parent"]
                return versions.page_of(db, versions.get(db, pid, parent)) if parent else ""
            return versions.page_of(db, versions.get(db, pid, int(name)))
        if two.startswith("proposal:"):
            return versions.review(db, pid, int(two[9:]))
        return side(one), side(two), set()

    def state(db, pid, two):
        """A number that grows with every change of the page or the proposal."""
        return versions.ensure(db, pid)["id"] + (versions.proposal(db, pid, int(two[9:]))["version"] if two.startswith("proposal:") else 0)

    @app.get(base + "/notebook/pages/{pid}/compare")
    def page_compare(pid: str = RoutePath(pattern=archive.ID), one: str = Query("now", pattern=_SIDE), two: str = Query("now", pattern=_SIDE), client=read):
        """Two versions side by side, line by line and word by word."""
        with store.connection() as db:
            try:
                a, b, marked = two_sides(db, pid, one, two)
                return {"rows": versions.compare(a, b, versions.blame(db, pid), marked), "head": state(db, pid, two)}
            except KeyError as exc:
                raise HTTPException(404, "That version is no longer there") from exc

    @app.post(base + "/notebook/pages/{pid}/compose")
    def page_compose(req: Compose, pid: str = RoutePath(pattern=archive.ID), pc: str = Query("", max_length=80), client=write):
        """Put the page together from two versions, change by change. The page as it was stays a version."""
        def work(db):
            if state(db, pid, req.two) != req.head:
                raise ValueError("The page has changed meanwhile. Look at it again")
            picks, who = {p.n: {"take": p.take, "html": None if p.html is None else archive.clean(p.html)} for p in req.picks}, named(client, pc)
            if req.two.startswith("proposal:"):
                number = int(req.two[9:])
                row = versions.proposal(db, pid, number)
                versions.decide(db, pid, number, picks, who, put_page(db, pid, client, row["by"], other=row["version"], kind="accepted", note="Taken over by " + (who or "you")))
                return
            a, b, _ = two_sides(db, pid, req.one, req.two)
            put_page(db, pid, client, who, kind="restored")(versions.apply(a, b, picks, req.rest), None)
        return deciding(pid, work)

    @app.post(base + "/notebook/pages/{pid}/propose")
    def page_propose(req: Propose, pid: str = RoutePath(pattern=archive.ID), pc: str = Query("", max_length=80), client=write):
        """Suggest another wording without changing the page. An agent names itself."""
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                return {"proposal": versions.propose(db, pid, versions.as_page(req.page), req.by.strip() or named(client, pc) or client["name"], req.note.strip(), req.base)}
            except KeyError as exc:
                raise HTTPException(404, "Page not found") from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.post(base + "/notebook/pages/{pid}/settle")
    def page_settle(req: Settle, pid: str = RoutePath(pattern=archive.ID), pc: str = Query("", max_length=80), client=write):
        """End one conflict: `mine` stays, `theirs` or both take its place, or the edited line."""
        who = named(client, pc)
        return deciding(pid, lambda db: versions.settle(db, pid, req.conflict, req.take, None if req.html is None else archive.clean(req.html),
                                                        put_page(db, pid, client, who, kind="settled")))

    @app.post(base + "/notebook/pages/{pid}/reconcile")
    async def page_reconcile(req: Reconcile, pid: str = RoutePath(pattern=archive.ID), client=write):
        """Let the model on Spark write one line out of two. Its state is under /notebook/plans; nothing is changed by it."""
        try:
            return rewriter.reconcile(pid, *(archive.plain(x) for x in (req.base, req.one, req.two)))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get(base + "/notebook/templates")
    async def template_list(models: bool = False, client=read):
        """The templates, and on request the models that can be chosen for them, which takes a moment."""
        found = await rewriter.models() if models else []
        with store.connection() as db:
            return {"items": rewrite.templates(db), "models": found, "default": plans.model}

    @app.post(base + "/notebook/templates")
    def template_save(req: Templates, client=write):
        with store.connection() as db:
            try:
                rewrite.put_templates(db, [i.model_dump() for i in req.items])
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return {"items": rewrite.templates(db)}

    @app.post(base + "/notebook/pages/{pid}/rewrite")
    async def rewrite_page(req: Rewrite, pid: str = RoutePath(pattern=archive.ID), client=write):
        """Write the page, or the given words of it, again after a template. Its state is under /notebook/plans."""
        try:
            return rewriter.start(pid, req.template, req.text)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post(base + "/notebook/pages/{pid}/variants")
    def variant(req: Variant, pid: str = RoutePath(pattern=archive.ID), client=write):
        """Show a variant of the page, or keep and show a new one."""
        with store.connection() as db:
            try:
                if req.id is not None:
                    return rewrite.show(db, pid, req.id)
                if not req.name.strip() or req.page is None:
                    raise HTTPException(422, "A variant needs a name and a page")
                return rewrite.add(db, pid, req.name.strip(), req.page)
            except KeyError:
                raise HTTPException(404, "That variant is gone")
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

    @app.get(base + "/commands")
    def command_list(client=read):
        with store.connection() as db:
            return {"items": commands.listing(db), "targets": center.describe()}

    def save(req, cid=None):
        if req.target not in {t["id"] for t in center.describe()} | set(commands.BUILT_IN):
            raise HTTPException(422, "Unknown target")
        with store.connection() as db:
            try:
                return commands.save(db, req.model_dump(exclude={"station_check"}), cid)
            except KeyError:
                raise HTTPException(404, "Command not found")

    @app.post(base + "/commands")
    def command_create(req: VoiceCommand, client=write):
        return save(req)

    @app.post(base + "/commands/preview")
    async def command_preview(req: Words, client=read):
        """What these words would do; nothing is sent."""
        found = await center.preview(req.text)
        return {"command": found and found["command"]["name"], "target": found and found["command"]["target"], "sent": found and found["sent"]}

    @app.get(base + "/commands/targets")
    def command_targets(client=read):
        """Configured command targets and supported radio voice command kinds."""
        return {"targets": center.describe(), "radio_kinds": list(commands.RADIO_KINDS)}

    @app.get(base + "/commands/directory")
    async def command_directory(fresh: bool = False, client=read):
        """Every command of every connected MCP server, and the words that run them."""
        if fresh:
            await center.refresh()
        return await asyncio.to_thread(center.directory)

    @app.post(base + "/commands/programs/poll")
    async def programs_poll(req: ProgramsPoll, client=write):
        center.offered(req.pc, req.pc_name, req.boot, req.idle, relay.programs(req.programs))
        return await center.relay.poll(req.pc)

    @app.post(base + "/commands/programs/answer")
    async def programs_answer(req: ProgramsAnswer, client=write):
        return {"ok": center.relay.answer(req.pc, req.job, req.result, req.error)}

    @app.post(base + "/commands/tools/run")
    async def tool_run(req: RunTool, client=write):
        try:
            return center.run_tool(req.target, req.tool, req.arguments)
        except KeyError:
            raise HTTPException(404, "That system is not connected")
        except commands.CommandError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post(base + "/commands/run")
    async def command_run(req: RunCommand, client=write):
        """Explicitly run a saved voice command (held under Commands, not prompt history)."""
        try:
            return await center.run_now(req.text, recording_id=req.recording_id, source=req.source, wait=req.wait)
        except commands.CommandError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post(base + "/commands/radio")
    async def command_radio(req: RadioCommand, client=write):
        """Explicitly send a radio command (topic, manager, song, callin) to Pine Box Radio."""
        try:
            return await center.send_radio(req.kind, req.text, recording_id=req.recording_id, source=req.source, wait=req.wait)
        except commands.CommandError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get(base + "/commands/runs")
    def command_runs(limit: int = Query(100, ge=1, le=500), client=read):
        return {"items": center.runs(limit)}

    @app.get(base + "/commands/runs/{run}")
    def command_one(run: str = RoutePath(pattern=r"^[0-9a-f]{32}$"), client=read):
        """One run with its whole answer, and which pictures came with it."""
        try:
            return center.one_run(run)
        except KeyError:
            raise HTTPException(404, "That command is not known")

    @app.get(base + "/commands/runs/{run}/pictures/{n}")
    def command_picture(run: str = RoutePath(pattern=r"^[0-9a-f]{32}$"), n: int = RoutePath(ge=0, le=9), client=read):
        try:
            kind, data = center.pictures[run][n]
        except (KeyError, IndexError):
            raise HTTPException(404, "That picture is not here any more. Run the command again")
        return Response(data, media_type=kind, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.post(base + "/commands/runs/{run}/again")
    async def command_again(run: str = RoutePath(pattern=r"^[0-9a-f]{32}$"), client=write):
        try:
            await center.again(run)
        except KeyError:
            raise HTTPException(409, "This command is already on its way or done")
        return {"ok": True}

    @app.get(base + "/commands/targets/{target}/tools")
    async def target_tools(target: str = RoutePath(pattern=_COMMAND_ID), client=read):
        try:
            return {"items": await center.tools(target)}
        except KeyError:
            raise HTTPException(404, "Not an MCP target")
        except Exception as exc:
            raise HTTPException(503, "That system did not list its tools") from exc

    @app.post(base + "/commands/{cid}")
    def command_change(req: VoiceCommand, cid: str = RoutePath(pattern=_COMMAND_ID), client=write):
        return save(req, cid)

    @app.post(base + "/commands/{cid}/delete")
    def command_delete(cid: str = RoutePath(pattern=_COMMAND_ID), client=write):
        with store.connection() as db:
            if not db.execute("DELETE FROM voice_commands WHERE id=?", (cid,)).rowcount:
                raise HTTPException(404, "Command not found")
        return {"deleted": cid}
