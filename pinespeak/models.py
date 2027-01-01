"""Page-owned 3D assets and portable default views.

The original attachment is never rewritten by the viewer. A Blender copy buffer
can have a separate GLB preview; both and every companion file belong to one page.
"""
import json
import math
import time
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException, Path as RoutePath
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import board, news

SCHEMA = """
CREATE TABLE IF NOT EXISTS notebook_models (
 file TEXT PRIMARY KEY, preview TEXT, resources TEXT NOT NULL DEFAULT '[]',
 source TEXT NOT NULL DEFAULT 'file', view TEXT, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notebook_asset_files (file TEXT PRIMARY KEY);
"""
VIEWABLE = {"obj", "glb", "gltf", "fbx", "stl", "ply", "dae", "3ds"}
COMPANIONS = {"mtl", "bin", "sbs", "sbsar"}
FileId = Annotated[str, Field(pattern=board.ID)]
Number = Annotated[float, Field(allow_inf_nan=False, ge=-1e12, le=1e12)]
Vector = tuple[Number, Number, Number]


class ModelView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    position: Vector
    target: Vector
    up: Vector = (0, 1, 0)
    rotation: Vector = (0, 0, 0)
    fov: float = Field(default=45, ge=1, le=170, allow_inf_nan=False)
    zoom: float = Field(default=1, gt=0, le=1000, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_camera(self):
        if math.dist(self.position, self.target) < 1e-9:
            raise ValueError("The camera position must differ from its target")
        if math.hypot(*self.up) < 1e-9:
            raise ValueError("The camera up direction cannot be zero")
        return self


class RegisterModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: FileId
    preview: FileId | None = None
    resources: list[FileId] = Field(default_factory=list, max_length=512)
    source: Literal["file", "blender"] = "file"


def is_model(name):
    return board.kind(name) == "3D" and board.ending(name) not in COMPANIONS


def file_info(row):
    return {key: row[key] for key in ("id", "page", "name", "folder", "kind", "size", "sha256")}


def _file(db, fid):
    row = db.execute("SELECT f.* FROM prompt_files f JOIN prompts p ON p.id=f.page WHERE f.id=? AND p.removed_at IS NULL", (fid,)).fetchone()
    if row is None:
        raise KeyError(fid)
    return row


def describe(db, fid):
    row = _file(db, fid)
    if not is_model(row["name"]):
        raise ValueError("That attachment is not a 3D model")
    saved = db.execute("SELECT * FROM notebook_models WHERE file=?", (fid,)).fetchone()
    if saved:
        ids = set(json.loads(saved["resources"])) | {fid, saved["preview"]}
        resources = [r for r in board.of_page(db, row["page"]) if r["id"] in ids]
    else:
        # Older attachments and independently pasted OBJ/MTL/texture files still
        # work together. No path ever resolves outside this page's attachments.
        companions = [r for r in board.of_page(db, row["page"]) if r["id"] != fid and not is_model(r["name"])]
        resources = [row, *companions[:512]]
    preview = saved["preview"] if saved else None
    if preview and not any(r["id"] == preview for r in resources):
        preview = None
    return {"file": file_info(row), "resources": [dict(file_info(r), path="/".join(filter(None, (r["folder"], r["name"])))) for r in resources],
            "preview_id": preview, "source": saved["source"] if saved else "file",
            "view": json.loads(saved["view"]) if saved and saved["view"] else None,
            "previewable": bool(preview or board.ending(row["name"]) in VIEWABLE)}


def listing(db, pid):
    if not db.execute("SELECT 1 FROM prompts WHERE id=? AND removed_at IS NULL", (pid,)).fetchone():
        raise KeyError(pid)
    previews = {r[0] for r in db.execute("SELECT preview FROM notebook_models WHERE preview IS NOT NULL")}
    return [describe(db, r["id"]) for r in board.of_page(db, pid) if is_model(r["name"]) and r["id"] not in previews]


def register(db, req):
    row = _file(db, req.file)
    if not is_model(row["name"]):
        raise ValueError("Choose a 3D model as the primary asset")
    ids = list(dict.fromkeys([req.file, *([req.preview] if req.preview else []), *req.resources]))
    paths = set()
    for fid in ids:
        resource = _file(db, fid)
        if resource["page"] != row["page"]:
            raise ValueError("Model resources must belong to the same page")
        name = (resource["folder"] + "/" + resource["name"]).casefold()
        if name in paths:
            raise ValueError("Model resource paths must be unique, including letter case")
        paths.add(name)
    if req.preview:
        if req.preview == req.file or board.ending(_file(db, req.preview)["name"]) != "glb":
            raise ValueError("A separate model preview must be a GLB file")
    now = time.time()
    db.execute("INSERT INTO notebook_models(file,preview,resources,source,updated_at) VALUES(?,?,?,?,?) "
               "ON CONFLICT(file) DO UPDATE SET preview=excluded.preview,resources=excluded.resources,source=excluded.source,updated_at=excluded.updated_at",
               (req.file, req.preview, json.dumps(ids), req.source, now))
    db.executemany("INSERT OR IGNORE INTO notebook_asset_files VALUES(?)", [(fid,) for fid in ids])
    db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, row["page"]))
    return describe(db, req.file)


def save_view(db, fid, view):
    current = describe(db, fid)
    if not db.execute("SELECT 1 FROM notebook_models WHERE file=?", (fid,)).fetchone():
        register(db, RegisterModel(file=fid, resources=[r["id"] for r in current["resources"] if r["id"] != fid]))
    now = time.time()
    db.execute("UPDATE notebook_models SET view=?,updated_at=? WHERE file=?", (view.model_dump_json() if view else None, now, fid))
    db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, current["file"]["page"]))
    return describe(db, fid)


def copy_metadata(db, mapping):
    for old, new in mapping.items():
        if db.execute("SELECT 1 FROM notebook_asset_files WHERE file=?", (old,)).fetchone():
            db.execute("INSERT OR IGNORE INTO notebook_asset_files VALUES(?)", (new,))
        saved = db.execute("SELECT * FROM notebook_models WHERE file=?", (old,)).fetchone()
        if saved:
            db.execute("INSERT INTO notebook_models VALUES(?,?,?,?,?,?)", (new, mapping.get(saved["preview"]),
                json.dumps([mapping[i] for i in json.loads(saved["resources"]) if i in mapping]), saved["source"], saved["view"], time.time()))


def remove_metadata(db, fid):
    db.execute("DELETE FROM notebook_models WHERE file=?", (fid,))
    db.execute("DELETE FROM notebook_asset_files WHERE file=?", (fid,))
    db.execute("UPDATE notebook_models SET preview=NULL,updated_at=? WHERE preview=?", (time.time(), fid))


def install(app, base, store, read, write, folders):
    """Same scoped API as every other notebook attachment."""
    from . import archive

    def run(work):
        try:
            with store.connection() as db:
                return work(db)
        except KeyError as exc:
            raise HTTPException(404, "Model or page not found") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get(base + "/notebook/static/models/{path:path}")
    def static_model_file(path: str):
        # Public code/assets, never user uploads. Subdirectories are vendored JS.
        root = (Path(__file__).parent / "static" / "models").resolve()
        target = (root / path).resolve()
        if not target.is_relative_to(root) or target.suffix not in {".js", ".css", ".wasm", ".txt", ".md"} or not target.is_file():
            raise HTTPException(404, "Viewer resource not found")
        types = {".js": "text/javascript", ".css": "text/css", ".wasm": "application/wasm"}
        return FileResponse(target, media_type=types.get(target.suffix, "text/plain"), headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})

    @app.get(base + "/notebook/pages/{pid}/models")
    def page_models(pid: str = RoutePath(pattern=archive.ID), client=read):
        return {"items": run(lambda db: listing(db, pid))}

    @app.get(base + "/notebook/files/{fid}/model")
    def get_model(fid: str = RoutePath(pattern=board.ID), client=read):
        return run(lambda db: describe(db, fid))

    @app.post(base + "/notebook/models/register")
    def register_model(req: RegisterModel, client=write):
        def save(db):
            db.execute("BEGIN IMMEDIATE")
            made = register(db, req)
            news.touch(db, made["file"]["page"], client["name"], "")
            return made
        made = run(save)
        if not folders.sync_saved(made["file"]["page"]):
            made["folder_pending"] = True
        return made

    @app.post(base + "/notebook/files/{fid}/model/view")
    def model_view(req: ModelView | None, fid: str = RoutePath(pattern=board.ID), client=write):
        def save(db):
            db.execute("BEGIN IMMEDIATE")
            made = save_view(db, fid, req)
            news.touch(db, made["file"]["page"], client["name"], "")
            return made
        made = run(save)
        if not folders.sync_saved(made["file"]["page"]):
            made["folder_pending"] = True
        return made
