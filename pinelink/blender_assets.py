"""Client-side 3D assets and Blender's file-backed object clipboard.

Blender's Copy Objects writes copybuffer.blend under its temporary directory;
it does not put meshes in the Windows clipboard. Keep that file byte-for-byte
for a lossless return, and make a separate GLB for the browser. No command here
injects keystrokes into another application or executes scripts from a blend.
"""
from __future__ import annotations

import hashlib
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
import uuid

MAX_BYTES = 512 * 1024 * 1024
FILE_ID = re.compile(r"^[0-9a-f]{32}$")
PAGE_ID = re.compile(r"^(?:note|recording|capture):[A-Za-z0-9_-]{1,80}$")


def digest(path):
    hashed = hashlib.sha256()
    with Path(path).open("rb") as data:
        while chunk := data.read(1 << 20):
            hashed.update(chunk)
    return hashed.hexdigest()


def clipboard_sequence():
    if os.name != "nt":
        return None
    number = ctypes.windll.user32.GetClipboardSequenceNumber
    number.restype = ctypes.c_uint32
    # Windows returns zero when this process cannot access the clipboard.
    return int(number()) or None

# Run with factory startup and automatic Python execution disabled. A copied
# blend is a library of IDs, not necessarily a file with a scene to open.
CONVERT = r'''
import bpy, json, os, pathlib, sys
source, target, mode = sys.argv[sys.argv.index('--')+1:]
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
suffix = pathlib.Path(source).suffix.lower()
if suffix == '.blend':
    with bpy.data.libraries.load(source, link=False) as (src, dst):
        dst.objects = list(src.objects)
    for obj in dst.objects:
        if obj is not None and obj.name not in bpy.context.scene.objects:
            bpy.context.collection.objects.link(obj)
elif suffix in ('.glb', '.gltf'):
    bpy.ops.import_scene.gltf(filepath=source)
elif suffix == '.fbx':
    bpy.ops.import_scene.fbx(filepath=source)
elif suffix == '.obj':
    if hasattr(bpy.ops.wm, 'obj_import'): bpy.ops.wm.obj_import(filepath=source)
    else: bpy.ops.import_scene.obj(filepath=source)
elif suffix == '.stl':
    if hasattr(bpy.ops.wm, 'stl_import'): bpy.ops.wm.stl_import(filepath=source)
    else: bpy.ops.import_mesh.stl(filepath=source)
elif suffix == '.ply':
    if hasattr(bpy.ops.wm, 'ply_import'): bpy.ops.wm.ply_import(filepath=source)
    else: bpy.ops.import_mesh.ply(filepath=source)
else:
    raise ValueError('Blender import is not supported for '+suffix)
if not any(o.type in {'MESH','CURVE','SURFACE','FONT','META','ARMATURE'} for o in bpy.context.scene.objects):
    raise ValueError('The file contains no displayable objects')
if mode == 'preview':
    bpy.ops.export_scene.gltf(filepath=target, export_format='GLB', export_animations=True)
elif mode == 'buffer':
    bpy.ops.object.select_all(action='SELECT')
    objects = list(bpy.context.selected_objects)
    if not objects: raise ValueError('No objects to copy')
    bpy.context.view_layer.objects.active = objects[0]
    # TMP/TEMP point to a private directory for this subprocess, so this
    # operation can never replace the running user's Blender clipboard.
    bpy.ops.view3d.copybuffer()
    copied = pathlib.Path(os.environ['TMP'])/'copybuffer.blend'
    if not copied.is_file(): raise ValueError('Blender did not create a copy buffer')
    if copied.resolve() != pathlib.Path(target).resolve():
        import shutil
        shutil.copyfile(copied, target)
print('PINENOTE_CONVERTED')
'''


def executable(config):
    chosen = config.get("blender_executable") or os.environ.get("PINENOTE_BLENDER")
    if chosen:
        return str(Path(chosen)) if Path(chosen).is_file() else None
    found = shutil.which("blender")
    if found:
        return found
    home = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation"
    candidates = sorted(home.glob("Blender */blender.exe"), key=lambda p: p.parent.name, reverse=True)
    return str(next((p for p in candidates if p.is_file()), "")) or None


def convert(blender, source, target, mode="preview"):
    if not blender:
        raise ValueError("Install Blender, or set blender_executable in PineLink's config, to convert this model")
    source, target = Path(source).resolve(), Path(target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pinenote-blender-") as temp:
        root = Path(temp)
        script = root / "convert.py"
        script.write_text(CONVERT, encoding="utf-8")
        env = {**os.environ, "TMP": temp, "TEMP": temp, "TMPDIR": temp}
        try:
            result = subprocess.run([blender, "--background", "--factory-startup", "--disable-autoexec",
                                     "--python-exit-code", "1", "--python", str(script), "--",
                                     str(source), str(target), mode], env=env, capture_output=True,
                                    timeout=180, creationflags=0x08000000 if os.name == "nt" else 0)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Blender took too long to convert this model") from exc
        if result.returncode or not target.is_file() or not target.stat().st_size:
            raise ValueError("Blender could not convert this model. The original file is still preserved")
    return target


class ModelBridge:
    def __init__(self, spark, config, cache, clipboard, share):
        self.spark, self.config, self.cache = spark, config, Path(cache)
        self.clipboard, self.share = clipboard, share
        self.lock = threading.Lock()
        self._temp_checked, self._blender_temp = False, None
        self._observe_lock = threading.Lock()
        self._observed, self._sequence, self._preferred = None, None, None
        self.sequence = clipboard_sequence

    def _directories(self):
        configured = self.config.get("blender_clipboard_dir")
        if configured:
            return [Path(configured)]
        # A custom Blender preference overrides the operating system's temp
        # directory. Query once without loading any user .blend or scripts.
        if not self._temp_checked:
            self._temp_checked = True
            program = executable(self.config)
            if program:
                try:
                    proc = subprocess.run([program, "--background", "--disable-autoexec", "--python-expr",
                        "import bpy; print('PINENOTE_TEMP:'+bpy.context.preferences.filepaths.temporary_directory)"],
                        timeout=20, capture_output=True, creationflags=0x08000000 if os.name == "nt" else 0)
                    match = re.search(r"PINENOTE_TEMP:([^\r\n]*)", proc.stdout.decode("utf-8", "replace"))
                    self._blender_temp = Path(match[1].strip()) if match and match[1].strip() else None
                except (OSError, subprocess.SubprocessError):
                    pass
        return [self._blender_temp or Path(tempfile.gettempdir())]

    def observe_clipboard(self):
        """Prefer a new object copy only when no newer Windows copy is known.

        Windows exposes a clipboard sequence, not the time of the last copy.
        Establish a baseline first and never infer order when both changed in
        one observation. Nothing here reads or writes Windows clipboard data.
        """
        with self._observe_lock:
            before = self.sequence()
            snapshot = {}
            for folder in self._directories():
                path = folder / "copybuffer.blend"
                try:
                    stat = path.stat()
                    snapshot[str(path)] = (stat.st_mtime_ns, stat.st_size)
                except OSError:
                    pass
            after = self.sequence()
            if self._observed is not None:
                if before is None or before != after or after != self._sequence:
                    self._preferred = None
                else:
                    changed = [path for path, stamp in snapshot.items() if self._observed.get(path) != stamp]
                    if changed:
                        path = max(changed, key=lambda p: snapshot[p][0])
                        self._preferred = {"path": path, "stamp": snapshot[path], "sequence": after, "token": uuid.uuid4().hex}
                    elif self._preferred and snapshot.get(self._preferred["path"]) != self._preferred["stamp"]:
                        self._preferred = None
            self._observed, self._sequence = snapshot, after
            return dict(self._preferred) if self._preferred else None

    def watch(self, stop):
        while not stop.is_set():
            try:
                self.observe_clipboard()
            except (OSError, ValueError):
                pass
            stop.wait(.25)

    def buffer(self, value=None, *, existing=True):
        if value:
            path = Path(str(value)).expanduser()
            if not path.is_absolute() or path.name != "copybuffer.blend":
                raise ValueError("Choose the absolute copybuffer.blend path for that Blender instance")
        else:
            options = [p / "copybuffer.blend" for p in self._directories()]
            path = next((p for p in options if p.is_file()), options[0])
        if existing and not path.is_file():
            raise ValueError("In Blender Object Mode, select objects and press Ctrl+C first")
        return path

    def status(self):
        preferred = self.observe_clipboard()
        options = [p / "copybuffer.blend" for p in self._directories()]
        found = next((p for p in options if p.is_file()), None)
        return {"supported": True, "blender": executable(self.config), "clipboard_available": bool(found),
                "clipboard_path": str(found or options[0]),
                "clipboard_modified": found.stat().st_mtime if found else None,
                "prefer_blender": bool(preferred), "prefer_token": preferred["token"] if preferred else None,
                "clipboard_kind": "Blender object copybuffer.blend", "automatic_paste": False}

    @staticmethod
    def _page(value):
        value = str(value or "")
        if not PAGE_ID.fullmatch(value):
            raise ValueError("Choose a PineNote page first")
        return value

    @staticmethod
    def _file(value):
        value = str(value or "")
        if not FILE_ID.fullmatch(value):
            raise ValueError("Choose a saved model file")
        return value

    def _upload(self, path, page, folder):
        query = urllib.parse.urlencode({"name": path.name, "page": page, "folder": folder, "asset": "true"})
        with path.open("rb") as data:
            response = self.spark.stream("POST", "/notebook/board?" + query, data,
                {"Content-Length": str(path.stat().st_size), "Content-Type": "application/octet-stream"}, timeout=180)
            try:
                answer = json.loads(response.read())
                if response.status != 200:
                    raise ValueError(str(answer.get("detail") or "The model could not be saved"))
            finally:
                response.connection.close()
        uploaded = answer.get("uploaded_file")
        if not uploaded:
            raise ValueError("Update PineSpeak on Spark before saving 3D models")
        return uploaded

    def import_buffer(self, page, buffer=None, prefer_token=None):
        page = self._page(page)
        if prefer_token is not None:
            preferred = self.observe_clipboard()
            if not preferred or preferred["token"] != prefer_token:
                raise ValueError("The clipboard changed. Paste its current content again")
            buffer = preferred["path"]
        with self.lock, tempfile.TemporaryDirectory(prefix="pinenote-copy-") as temp:
            source = self.buffer(buffer)
            before = source.stat()
            if not 0 < before.st_size <= MAX_BYTES:
                raise ValueError("The Blender clipboard must be smaller than 512 MB")
            original = Path(temp) / "Blender objects.blend"
            shutil.copyfile(source, original)
            after = source.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("Blender changed its clipboard while it was being copied. Paste again")
            preview, warning = Path(temp) / "Preview.glb", None
            try:
                convert(executable(self.config), original, preview)
            except (ValueError, OSError) as exc:
                warning = str(exc)
            folder = "Blender-" + uuid.uuid4().hex[:12]
            primary = self._upload(original, page, folder)
            secondary = self._upload(preview, page, folder) if preview.is_file() and not warning else None
            body = {"file": primary["id"], "source": "blender", "resources": []}
            if secondary:
                body["preview"] = secondary["id"]
            status, model = self.spark.post("/notebook/models/register", body, timeout=30)
            if status != 200:
                raise ValueError(str(model.get("detail") or "The original was saved, but its preview could not be registered"))
            return {"page": page, "model": model, "warning": warning,
                    "original_sha256": digest(original)}

    def _fetch(self, file):
        file = self._file(file)
        status, model = self.spark.get("/notebook/files/" + file + "/model", timeout=30)
        if status != 200:
            raise ValueError(str(model.get("detail") or "This model is no longer available"))
        # A fresh package avoids old companion files surviving after a model
        # changes; all paths are resolved relative to this one package root.
        folder = self.cache / file / uuid.uuid4().hex
        folder.mkdir(parents=True, exist_ok=True)
        primary = model["file"]
        rows = {primary["id"]: primary}
        for row in model.get("resources", []):
            rows[row["id"]] = {**rows.get(row["id"], {}), **row}
        paths, destinations = {}, set()
        for row in rows.values():
            fid = self._file(row["id"])
            if row.get("size") is not None and not 0 <= row["size"] <= MAX_BYTES:
                raise ValueError("A model file is larger than 512 MB")
            # Resource paths are relative to the model directory, never paths
            # supplied to the operating system unchecked.
            relative = str(row.get("path") or row["name"]).replace("\\", "/")
            parts = relative.split("/")
            if any(not part or part in (".", "..") or re.search(r'[<>:"|?*\x00-\x1f]', part) for part in parts):
                raise ValueError("This model has an invalid resource path")
            target = folder.joinpath(*parts)
            if not target.resolve().is_relative_to(folder.resolve()):
                raise ValueError("This model has an invalid resource path")
            if str(target.resolve()).casefold() in destinations:
                raise ValueError("This model has duplicate resource paths")
            destinations.add(str(target.resolve()).casefold())
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".partial")
            try:
                if self.spark.download("/notebook/files/" + fid, partial) != 200:
                    raise ValueError("A model file could not be downloaded")
                if partial.stat().st_size > MAX_BYTES:
                    raise ValueError("The model is larger than 512 MB")
                if row.get("size") is not None and partial.stat().st_size != row["size"]:
                    raise ValueError("A model download was incomplete. Try again")
                if row.get("sha256"):
                    if digest(partial) != row["sha256"]:
                        raise ValueError("A model download did not match its saved content. Try again")
                os.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
            paths[fid] = target
        return model, paths[file], list(dict.fromkeys(paths.values())), folder

    def copy(self, file, target="blender", destination=None, buffer=None):
        if target not in ("blender", "files", "folder", "pineshare"):
            raise ValueError("Choose Blender, files, folder, or PineShare")
        with self.lock:
            model, source, files, package = self._fetch(file)
            if target == "blender":
                copied = source
                if source.suffix.lower() != ".blend" or model.get("source") != "blender":
                    copied = convert(executable(self.config), source, source.parent / "copybuffer.blend", "buffer")
                dest = self.buffer(buffer, existing=False)
                dest.parent.mkdir(parents=True, exist_ok=True)
                partial = dest.with_name(".pinenote-" + uuid.uuid4().hex + ".blend")
                try:
                    shutil.copyfile(copied, partial)
                    os.replace(partial, dest)
                finally:
                    partial.unlink(missing_ok=True)
                return {"copied": True, "target": target, "path": str(dest),
                        "paste": "In Blender's 3D Viewport, switch to Object Mode and press Ctrl+V", "automatic_paste": False}
            if target == "files":
                paths = [str(package)] if len(files) > 1 else [str(source)]
                if not self.clipboard(paths):
                    raise ValueError("Windows did not accept the files. Try again")
                return {"copied": True, "target": target, "files": paths}
            if target == "pineshare":
                self.share([str(package)] if len(files) > 1 else [str(source)])
                return {"queued": True, "target": target}
            if not destination or not Path(str(destination)).is_absolute():
                raise ValueError("Choose an absolute destination folder")
            dest = Path(destination)
            dest.mkdir(parents=True, exist_ok=True)
            # Each export gets its own folder; existing user files are never
            # overwritten by a similarly named model.
            out = dest / (source.stem + "-" + uuid.uuid4().hex[:8])
            out.mkdir()
            for path in files:
                relative = path.relative_to(package)
                where = out / relative
                where.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, where)
            return {"saved": True, "target": target, "folder": str(out)}

    def tools(self):
        text = {"type": "string"}
        defs = [
            ("blender_clipboard_status", "Inspect Blender object clipboard", "Inspect Blender and the file-backed object clipboard on this PC. Does not change the clipboard.", {}, []),
            ("import_blender_clipboard", "Paste Blender objects into PineNote", "Save Blender's copied objects in a PineNote page, preserving its exact blend file and generating a GLB preview. Select objects and Ctrl+C in Blender Object Mode first.", {"page": text, "buffer": text}, ["page"]),
            ("copy_pinenote_model", "Copy a PineNote model", "Copy a saved model to Blender's object clipboard, the Windows file clipboard, a destination folder, or PineShare. Does not paste into or modify an open document. Use buffer to select a custom Blender instance's copybuffer.blend path.", {"file": text, "target": {"type": "string", "enum": ["blender", "files", "folder", "pineshare"]}, "destination": text, "buffer": text}, ["file", "target"]),
        ]
        return {"tools": [{"name": name, "title": title, "description": description,
                           "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
                           "annotations": {"readOnlyHint": name.endswith("status"), "destructiveHint": False}}
                          for name, title, description, properties, required in defs]}

    def call(self, params):
        args, name = params.get("arguments") or {}, params.get("name")
        try:
            if name == "blender_clipboard_status":
                answer = self.status()
            elif name == "import_blender_clipboard":
                answer = self.import_buffer(args.get("page"), args.get("buffer"))
            elif name == "copy_pinenote_model":
                answer = self.copy(args.get("file"), args.get("target", "blender"), args.get("destination"), args.get("buffer"))
            else:
                raise ValueError("Unknown model command")
            return {"content": [{"type": "text", "text": json.dumps(answer, ensure_ascii=False)}], "isError": False}
        except (ValueError, OSError) as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
