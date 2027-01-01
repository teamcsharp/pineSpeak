"""Portable, self-contained folders for the notebook's database-backed pages.

SQLite remains the live editor's source of truth. This is a materialized copy:
page.md and page.json sit beside media/ and assets/, with only relative links.
Nothing here follows external URLs or imports edits made to the exported copy.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import math
import os
import re
import shutil
import stat
import tempfile
import threading
import uuid
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote

from . import archive, board, ink, versions

_PAGE_ID = re.compile(archive.ID)
_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.I)
_IMAGE = re.compile(r"data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/]+=*)\Z")
_MANIFEST = ".pinenote.json"
_NOTEBOOK_MANIFEST = ".pinenote-notebooks.json"
_BOOK_ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_NOTEBOOK_DEPTH = 16
MAX_NOTEBOOK_PATH = 1800
MAX_IMPORT_FILES = 2000
MAX_IMPORT_BYTES = 8 * 1024 ** 3
MAX_PAGE_HTML = 3_000_000
_HISTORY = "history.json"
_FILE_REFERENCE = re.compile(r'(?:data-file=[\"\']|/notebook/files/)([0-9a-f]{32})')
_BLOCK_REFERENCE = re.compile(r'src="block:([0-9a-f]{16})"')


def folder_name(page_id):
    if not _PAGE_ID.fullmatch(page_id):
        raise ValueError("Invalid page id")
    return page_id.replace(":", "_")


def safe_relative(value):
    """Reject traversal, Windows alternate streams, reserved names and odd paths."""
    if not isinstance(value, str) or "\\" in value or value.startswith("/"):
        return False
    parts = value.split("/")
    return bool(parts) and all(part and part not in (".", "..") and not _RESERVED.match(part)
                               and not re.search(r'[<>:"|?*\x00-\x1f\x7f]', part)
                               and part == part.strip(". ") for part in parts)


def _part(value):
    clean = board.clean_name(value)
    return "_" + clean if _RESERVED.match(clean) else clean


def _named_folder(title, identity):
    """Readable names can change; the full stable ID prevents name collisions."""
    suffix = identity if _BOOK_ID.fullmatch(identity) else folder_name(identity)
    # Windows resolves names without case. A case-only title edit must not make
    # an existing owned file look like somebody else's conflicting directory.
    return _part((title or "Untitled").casefold())[:32].rstrip(" .") + "--" + suffix


def _label(value):
    return re.sub(r"([\\`*\[\]])", r"\\\1", str(value).replace("\n", " "))


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _validate_history(value):
    """Validate the complete portable graph before any imported files are made."""
    if (not isinstance(value, dict) or value.get("format") != "pinenote-history" or value.get("version") != 1
            or not isinstance(value.get("versions"), list) or not value["versions"]
            or not isinstance(value.get("blocks"), dict) or not isinstance(value.get("files", []), list)):
        raise ValueError("The page bundle has invalid edit history")
    def timestamp(item):
        return isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item)
    for field in ("last_edited_at", "last_active_at"):
        if value.get(field) is not None and not timestamp(value[field]):
            raise ValueError("The page history has an invalid timestamp")
    blocks = value["blocks"]
    if any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{16}", sha)
           or not isinstance(raw, str) or len(raw) > MAX_PAGE_HTML for sha, raw in blocks.items()):
        raise ValueError("The page history has invalid content blocks")
    for raw in blocks.values():
        if any(sha not in blocks for sha in _BLOCK_REFERENCE.findall(raw)):
            raise ValueError("The page history is missing an image block")
    known = set()
    for record in value["versions"]:
        if (not isinstance(record, dict) or not isinstance(record.get("id"), int) or isinstance(record["id"], bool)
                or record["id"] <= 0 or record["id"] in known or not isinstance(record.get("main"), bool)
                or not {"parent", "other", "title"} <= record.keys() or not timestamp(record.get("at"))
                or any(record[k] is not None and (not isinstance(record[k], int) or isinstance(record[k], bool)
                       or record[k] not in known) for k in ("parent", "other"))
                or record.get("title") is not None and (not isinstance(record["title"], str) or len(record["title"]) > 200)
                or any(not isinstance(record.get(k), str) for k in ("by", "kind", "note"))
                or not isinstance(record.get("blocks"), list)
                or any(not isinstance(sha, str) or sha not in blocks for sha in record["blocks"])):
            raise ValueError("The page history has an invalid revision graph")
        known.add(record["id"])
    if any(not isinstance(file, dict) or not isinstance(file.get("id"), str) for file in value.get("files", [])):
        raise ValueError("The page history has an invalid attachment")
    return {**value, "files": value.get("files", []), "last_edited_at": value.get("last_edited_at"), "last_active_at": value.get("last_active_at")}


class _PortableHTML(HTMLParser):
    def __init__(self, paths, images):
        super().__init__(convert_charrefs=True)
        self.paths, self.images, self.out = paths, images, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "img":
            found = _IMAGE.fullmatch(attrs.get("src") or "")
            if found:
                try:
                    raw = base64.b64decode(found[2], validate=True)
                except ValueError:
                    raw = b""
                if raw:
                    digest = hashlib.sha256(raw).hexdigest()
                    extension = "jpg" if found[1] == "jpeg" else found[1]
                    path = "media/inline-" + digest[:24] + "." + extension
                    self.images[path] = raw
                    attrs["src"] = quote(path, safe="/")
            elif attrs.get("data-file") in self.paths:
                attrs["src"] = quote(self.paths[attrs["data-file"]], safe="/")
        self.out.append("<" + tag + "".join(" " + key + '="' + html.escape(value or "", quote=True) + '"'
                                           for key, value in attrs.items()) + ">")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in ("img", "br", "hr"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        self.out.append("</" + tag + ">")

    def handle_data(self, data):
        self.out.append(html.escape(data))


class _Markdown(HTMLParser):
    """Common editor formatting in Markdown; tables remain portable HTML."""
    def __init__(self, models=None):
        super().__init__(convert_charrefs=True)
        self.out, self.links, self.lists = [], [], []
        self.table, self.pre = 0, 0
        self.models = models or {}

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if tag == "table":
            self.out.append("\n\n")
            self.table += 1
        if self.table:
            self.out.append(self.get_starttag_text())
            return
        if tag in ("p", "div", "blockquote", "h1", "h2", "h3", "pre"):
            self.out.append("\n\n")
        if tag in ("h1", "h2", "h3"):
            self.out.append("#" * int(tag[1]) + " ")
        elif tag == "blockquote":
            self.out.append("> ")
        elif tag == "br":
            self.out.append("  \n")
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag in ("em", "i"):
            self.out.append("*")
        elif tag in ("s", "strike"):
            self.out.append("~~")
        elif tag == "pre":
            self.pre += 1
            self.out.append("````\n")
        elif tag == "code" and not self.pre:
            self.out.append("`")
        elif tag in ("ol", "ul"):
            self.lists.append(tag)
            self.out.append("\n")
        elif tag == "li":
            self.out.append("\n" + "  " * max(0, len(self.lists) - 1) + ("1. " if self.lists and self.lists[-1] == "ol" else "- "))
        elif tag == "hr":
            self.out.append("\n\n---\n\n")
        elif tag == "a":
            self.links.append(attrs.get("href", ""))
            self.out.append("[")
        elif tag == "img":
            model = self.models.get(attrs.get("data-file"))
            alt = (model[0] if model else attrs.get("alt", "Image")).replace("[", "\\[").replace("]", "\\]")
            self.out.append(("[" if model else "![") + alt + "](<" + (quote(model[1], safe="/") if model else attrs.get("src", "")) + ">)")
        if attrs.get("data-tag") == "todo":
            self.out.append("- [x] " if attrs.get("data-done") == "1" else "- [ ] ")

    def handle_endtag(self, tag):
        if self.table:
            self.out.append("</" + tag + ">")
            if tag == "table":
                self.table -= 1
                self.out.append("\n\n")
            return
        if tag in ("p", "div", "blockquote", "h1", "h2", "h3"):
            self.out.append("\n\n")
        elif tag in ("strong", "b"):
            self.out.append("**")
        elif tag in ("em", "i"):
            self.out.append("*")
        elif tag in ("s", "strike"):
            self.out.append("~~")
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            self.out.append("\n````\n\n")
        elif tag == "code" and not self.pre:
            self.out.append("`")
        elif tag in ("ol", "ul"):
            if self.lists:
                self.lists.pop()
            self.out.append("\n")
        elif tag == "a" and self.links:
            self.out.append("](<" + self.links.pop().replace(">", "%3E") + ">)")

    def handle_data(self, data):
        self.out.append(html.escape(data) if self.table else data if self.pre else re.sub(r"([\\`*\[\]])", r"\\\1", data))

    def text(self):
        return re.sub(r"\n{3,}", "\n\n", "".join(self.out)).strip()


class PageFolders:
    def __init__(self, store, data_dir):
        self.store, self.data_dir = store, Path(data_dir)
        self.root = self.data_dir / "pages"
        self.notebook_root = self.data_dir / "notebooks"
        self._lock = threading.RLock()
        self._seen = {}
        self._audio_hashes = {}
        self._books_at = None
        self._deleted_recordings_at = None
        self._notebooks_seen = None

    def _inside(self, directory, relative):
        if not safe_relative(relative):
            raise ValueError("Invalid page file path")
        root = directory.resolve()
        target = directory.joinpath(*PurePosixPath(relative).parts)
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise ValueError("Page file is outside its folder")
        return target

    def _folder(self, page_id):
        folder = self.root / folder_name(page_id)
        if folder.is_symlink() or not folder.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("Page folder is outside the notebook")
        return folder

    def _old(self, directory):
        path = directory / _MANIFEST
        if path.is_symlink():
            raise ValueError("Invalid page manifest")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    @staticmethod
    def _write(path, data=None, source=None, expected=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pinenote-", suffix=".partial", delete=False) as stream:
            temp = Path(stream.name)
            try:
                if source is None:
                    stream.write(data)
                else:
                    digest = hashlib.sha256()
                    with source.open("rb") as original:
                        while chunk := original.read(1 << 20):
                            digest.update(chunk)
                            stream.write(chunk)
                    if expected and digest.hexdigest() != expected:
                        raise OSError("An attachment changed while its page folder was being written")
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def _snapshot(self, page_id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM prompts WHERE id=?", (page_id,)).fetchone()
            if row is None:
                raise KeyError(page_id)
            files = [dict(r) for r in board.of_page(db, page_id)]
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            models = [dict(r) for r in db.execute("SELECT m.* FROM notebook_models m JOIN prompt_files f ON f.id=m.file WHERE f.page=?", (page_id,))] if "notebook_models" in tables else []
            assets = {r[0] for r in db.execute("SELECT a.file FROM notebook_asset_files a JOIN prompt_files f ON f.id=a.file WHERE f.page=?", (page_id,))} if "notebook_asset_files" in tables else set()
            books = [dict(r) for r in db.execute("SELECT b.id,b.name FROM prompt_books b JOIN prompt_book_pages p ON p.book_id=b.id WHERE p.prompt_id=? AND b.removed_at IS NULL", (page_id,))]
            recordings = [dict(r) for r in db.execute("SELECT r.id,r.path,r.digest,r.size,p.id AS prompt_id FROM recordings r JOIN prompts p ON p.id='recording:'||r.id "
                                                     "WHERE (p.id=? OR p.inline_in=?) AND NOT coalesce(json_extract(r.metadata,'$.deleted'),0) ORDER BY p.spoken_at", (page_id, page_id))]
            versions.ensure(db, page_id)
            history = {"versions": [dict(r) for r in db.execute("SELECT * FROM page_versions WHERE prompt_id=? ORDER BY id", (page_id,))],
                       "blocks": dict(db.execute("SELECT sha,html FROM page_blocks WHERE prompt_id=? ORDER BY sha", (page_id,))),
                       "edit_info": versions.edit_info(db, page_id)}
            return dict(row), files, models, assets, books, recordings, history

    def _history(self, directory, page_id, history, paths, files, images, previous):
        """Keep every revision once, with the same block identities and owned media.

        The original SHA keys identify source blocks; portable HTML deliberately
        differs where an embedded image becomes a relative media reference.
        Previously converted blocks are reused, so typing does not repeatedly
        decode all pictures from a document's entire lifetime.
        """
        old = {}
        prior = previous.get(_HISTORY)
        if prior:
            path = self._inside(directory, _HISTORY)
            if path.is_file() and _digest(path) == prior["sha256"]:
                old = json.loads(path.read_text(encoding="utf-8"))
            else:
                raise ValueError("The page history was changed outside PineNote; its retained media was left alone")
        cached = old.get("blocks", {})
        archived = {f["id"]: f for f in old.get("files", [])}
        refs = {fid for raw in history["blocks"].values() for fid in _FILE_REFERENCE.findall(raw)}
        current = {f["id"]: f for f in files}
        # Retain model companions together under the original relative tree.
        if any(current[fid]["kind"] == "3D" for fid in refs & current.keys()):
            refs.update(fid for fid, relative in paths.items() if relative.startswith("assets/"))
        for fid in refs & current.keys():
            f = current[fid]
            archived.setdefault(fid, {"id": fid, "path": paths[fid], "name": f["name"], "folder": f["folder"],
                                      "kind": f["kind"], "sha256": f["sha256"], "size": f["size"]})
        mapping = {fid: f["path"] for fid, f in archived.items()}
        blocks, retained = {}, {}
        for sha, raw in history["blocks"].items():
            if sha in cached:
                blocks[sha] = cached[sha]
                continue
            if _IMAGE.fullmatch(raw):
                portable = _PortableHTML({}, images)
                portable.feed('<img src="' + raw + '">')
                blocks[sha] = re.search(r'src="([^"]+)"', "".join(portable.out))[1]
            else:
                portable = _PortableHTML(mapping, images)
                # Old server URLs are identifiers, never things to download.
                raw = re.sub(r'(?:https?://[^/\s"\']+)?(?:/[^\s"\']*)?/notebook/files/([0-9a-f]{32})(?:/look)?',
                             lambda match: quote(mapping[match[1]], safe="/") if match[1] in mapping else match[0], raw)
                portable.feed(raw)
                blocks[sha] = "".join(portable.out)
        # Historical inline media and attachments survive removal from today's
        # page. Only owned files are retained; unrelated folder contents stay out.
        referenced = {f["path"] for f in archived.values()}
        for raw in blocks.values():
            referenced.update(unquote(m[1]) for m in re.finditer(r'(?:src|href)="((?:media|assets)/[^"]+)"', raw))
            if raw.startswith(("media/", "assets/")) and safe_relative(raw):
                referenced.add(raw)
        for relative in referenced - images.keys():
            prior = previous.get(relative)
            if prior:
                retained[relative] = prior
        records = [{**r, "main": bool(r["main"]), "blocks": json.loads(r["blocks"])} for r in history["versions"]]
        info = history["edit_info"]
        return {"format": "pinenote-history", "version": 1, "id": page_id,
                "last_edited_at": info["last_edited_at"], "last_active_at": info["last_active_at"],
                "sections": [{k: value for k, value in section.items() if k not in ("html", "text")} for section in info["sections"]],
                "versions": records, "blocks": blocks, "files": sorted(archived.values(), key=lambda f: f["id"])}, retained

    def sync(self, page_id):
        """Atomically replace changed files, leaving unknown files alone. Read after commit."""
        with self._lock:
            directory = self._folder(page_id)
            row, files, models, assets, books, recordings, history = self._snapshot(page_id)
            audio, recording_metadata = {}, []
            old_files = {f["path"]: f for f in self._old(directory).get("files", [])}
            for recording in recordings:
                source = Path(recording["path"] or "")
                fid = hashlib.sha256(("recording:" + recording["id"]).encode()).hexdigest()[:32]
                info = {"id": recording["prompt_id"], "available": False}
                try:
                    if not source.is_file():
                        # Once an original has reached this self-contained page,
                        # an offline recording drive must not remove its copy.
                        prior = next((path for path, item in old_files.items() if item.get("file_id") == fid), None)
                        if prior:
                            candidate = self._inside(directory, prior)
                            if candidate.is_file():
                                source = candidate
                                info["source_available"] = False
                    if source.is_file():
                        details = source.stat()
                        fingerprint = (str(source), details.st_size, details.st_mtime_ns)
                        digest = self._audio_hashes.get(fingerprint)
                        if digest is None:
                            digest = _digest(source)
                            self._audio_hashes[fingerprint] = digest
                        extension = source.suffix.lower() if source.suffix.lower() in (".ogg", ".wav", ".opus", ".mp3", ".flac", ".m4a") else ".ogg"
                        name = _part(recording["id"]) + extension
                        audio[fid] = source
                        files.append({"id": fid, "name": name, "folder": "recordings", "kind": "Audio", "size": details.st_size, "sha256": digest})
                        info.update(available=True, file_id=fid, path="media/recordings/" + name, sha256=digest, size=details.st_size)
                except OSError:
                    # Old recordings may be on a drive that is no longer mounted.
                    pass
                recording_metadata.append(info)
            for model in models:
                assets.update([model["file"], model.get("preview")])
                assets.update(json.loads(model.get("resources") or "[]"))
            assets.update(f["id"] for f in files if f["kind"] == "3D")
            paths, used = {}, set()
            # A deleted file can still belong to an older revision. Do not let a
            # newly pasted file with the same name overwrite that retained copy.
            for relative, item in old_files.items():
                if item.get("file_id") and item["file_id"] not in {f["id"] for f in files}:
                    used.add(relative.casefold())
            for file in files:
                parts = [_part(p) for p in file["folder"].split("/") if p] + [_part(file["name"])]
                relative = ("assets/" if file["id"] in assets else "media/") + "/".join(parts)
                if relative.casefold() in used:
                    parent, name = relative.rsplit("/", 1)
                    relative = parent + "/" + file["id"][:8] + "_" + name
                used.add(relative.casefold())
                paths[file["id"]] = relative
            for recording in recording_metadata:
                if recording.get("file_id") in paths:
                    recording["path"] = paths[recording["file_id"]]
            images = {}
            portable = _PortableHTML(paths, images)
            portable.feed(row["page"] or "<p>" + html.escape(row["text"]).replace("\n", "<br>") + "</p>")
            body = "".join(portable.out)
            markdown = _Markdown({f["id"]: (f["name"], paths[f["id"]]) for f in files if f["kind"] == "3D"})
            markdown.feed(body)
            title = row["title"] or row.get("auto_title") or row["text"].split("\n", 1)[0][:120] or "Untitled page"
            text = "# " + title.replace("\n", " ") + "\n\n" + markdown.text() + "\n"
            if files:
                text += "\n## Attachments\n\n"
                for file in files:
                    label = file["name"].replace("[", "\\[").replace("]", "\\]")
                    text += "- [" + label + "](<" + quote(paths[file["id"]], safe="/") + ">)\n"
            portable_models = []
            for model in models:
                portable_models.append({"id": model["file"], "path": paths.get(model["file"]),
                                        "preview": paths.get(model.get("preview")), "source": model.get("source", "file"),
                                        "resources": [paths[fid] for fid in json.loads(model.get("resources") or "[]") if fid in paths],
                                        "view": json.loads(model["view"]) if model.get("view") else None})
            portable_history, retained = self._history(directory, page_id, history, paths, files, images, old_files)
            metadata = {"format": "pinenote-page", "version": 1, "id": page_id, "title": title,
                        "updated_at": row["updated_at"], "spoken_at": row["spoken_at"], "removed_at": row["removed_at"],
                        "tags": json.loads(row["tags"]), "idea": bool(row["idea"]), "notebooks": books,
                        "html": body, "models": portable_models, "ink": json.loads(row["ink"]) if row["ink"] else None,
                        "recordings": recording_metadata, "history": _HISTORY,
                        "last_edited_at": portable_history["last_edited_at"], "last_active_at": portable_history["last_active_at"],
                        "parent": row.get("parent"),
                        "thumbnail": ({"id": row["thumbnail"], "path": paths[row["thumbnail"]]}
                                      if row.get("thumbnail") in paths else None),
                        "files": [{"id": f["id"], "path": paths[f["id"]], "name": f["name"], "folder": f["folder"], "kind": f["kind"],
                                   "sha256": f["sha256"], "size": f["size"]} for f in files]}
            buffers = {"page.md": text.encode("utf-8"), "page.json": _json(metadata), _HISTORY: _json(portable_history), **images}
            desired = {path: {"path": path, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()} for path, raw in buffers.items()}
            sources = {}
            for relative, item in retained.items():
                if relative not in desired:
                    desired[relative] = dict(item)
                    sources[relative] = self._inside(directory, relative)
            for file in files:
                path = paths[file["id"]]
                source = audio[file["id"]] if file["id"] in audio else self._inside(self.data_dir / "board", file["blob"])
                if not source.is_file() or source.stat().st_size != file["size"]:
                    raise OSError("A page attachment is missing or incomplete: " + file["name"])
                desired[path] = {"path": path, "size": file["size"], "sha256": file["sha256"], "file_id": file["id"]}
                sources[path] = source
            old = self._old(directory)
            previous = {f["path"]: f for f in old.get("files", [])}
            directory.mkdir(parents=True, exist_ok=True)
            unchanged = set()
            for relative, item in desired.items():
                path = self._inside(directory, relative)
                prior = previous.get(relative, {})
                if path.exists() and (relative not in previous or not path.is_file()):
                    raise OSError("An unmanaged file already occupies this page path: " + relative)
                if path.is_file():
                    current = path.stat()
                    if prior.get("sha256") == item["sha256"] and current.st_size == item["size"] and prior.get("mtime_ns") == current.st_mtime_ns:
                        unchanged.add(relative)
            copies = sum(item["size"] for relative, item in desired.items() if relative in sources and
                         relative not in unchanged)
            if copies and shutil.disk_usage(self.data_dir).free < copies + board.KEEP_FREE:
                raise OSError("There is not enough free space to materialize this page's attachments")
            manifest = {"id": page_id, "version": 1, "path": "Pages/" + folder_name(page_id),
                        "updated_at": row["updated_at"], "files": sorted(desired.values(), key=lambda f: f["path"])}
            owned = dict(previous)
            try:
                for relative, item in desired.items():
                    path = self._inside(directory, relative)
                    if relative not in unchanged:
                        self._write(path, buffers.get(relative), sources.get(relative), item["sha256"])
                    item["mtime_ns"] = path.stat().st_mtime_ns
                    owned[relative] = item
            except (OSError, ValueError):
                # A retry must recognize files this attempt already created,
                # without claiming any unrelated files in the same directory.
                if owned != previous:
                    self._write(directory / _MANIFEST, _json({**manifest, "updated_at": old.get("updated_at"),
                                "files": sorted(owned.values(), key=lambda f: f["path"])}))
                raise
            self._write(directory / _MANIFEST, _json(manifest))
            for gone in set(previous) - set(desired):
                self._inside(directory, gone).unlink(missing_ok=True)
            self._trim(directory)
            self._seen[page_id] = (row["updated_at"], row.get("last_active_at"))
            return manifest

    manifest = sync

    def sync_saved(self, page_id):
        """Best-effort mirror after a committed save; failure must not discard the save."""
        try:
            self.sync(page_id)
            self.sync_notebooks()
            return True
        except (OSError, ValueError, KeyError):
            logging.getLogger(__name__).exception("Page %s was saved; its folder will retry", page_id)
            return False

    @staticmethod
    def _trim(directory):
        for path in sorted(directory.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir() and not path.is_symlink():
                try:
                    path.rmdir()
                except OSError:
                    pass

    def sync_changed(self):
        """Catch up edits and permanent deletions without recopying unchanged media."""
        with self._lock:
            with self.store.connection() as db:
                current = {r[0]: (r[1], r[2]) for r in db.execute("SELECT id,updated_at,last_active_at FROM prompts")}
                books_at = db.execute("SELECT coalesce(max(updated_at),0) FROM prompt_books").fetchone()[0]
                deleted_at = db.execute("SELECT coalesce(max(created_at),0) FROM events WHERE event='recording.deleted'").fetchone()[0]
            known = dict(self._seen)
            if self.root.is_dir():
                for folder in self.root.iterdir():
                    if not folder.is_dir() or folder.is_symlink():
                        continue
                    old = self._old(folder)
                    pid = old.get("id", "")
                    if _PAGE_ID.fullmatch(pid) and folder.name == folder_name(pid):
                        known.setdefault(pid, None)
            changed, errors = [], []
            for page_id, at in current.items():
                if self._seen.get(page_id) != at or self._books_at != books_at or self._deleted_recordings_at != deleted_at:
                    try:
                        self.sync(page_id)
                        changed.append(page_id)
                    except (OSError, ValueError, KeyError) as exc:
                        logging.getLogger(__name__).warning("Page folder %s will retry: %s", page_id, exc)
                        errors.append(page_id)
            for page_id in set(known) - set(current):
                folder = self._folder(page_id)
                old = self._old(folder)
                for file in old.get("files", []):
                    self._inside(folder, file["path"]).unlink(missing_ok=True)
                (folder / _MANIFEST).unlink(missing_ok=True)
                self._trim(folder)
                try:
                    folder.rmdir()
                except OSError:
                    pass
                self._seen.pop(page_id, None)
                changed.append(page_id)
            self._books_at = books_at
            self._deleted_recordings_at = deleted_at
            try:
                self.sync_notebooks()
            except (OSError, ValueError, KeyError) as exc:
                logging.getLogger(__name__).warning("Notebook folders will retry: %s", exc)
                errors.append("notebooks")
            if errors:
                raise OSError("Could not materialize " + str(len(errors)) + " page folder(s); the other pages were updated")
            return changed

    sync_all = sync_changed

    def _notebook_path(self, relative):
        """Do not follow even an internal link placed in a notebook directory."""
        if (relative != _NOTEBOOK_MANIFEST and not safe_relative(relative)) or len(relative) > MAX_NOTEBOOK_PATH:
            raise ValueError("The notebook contains an unsafe or excessively long path")
        target = self.notebook_root
        if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
            raise ValueError("The notebook directory cannot be a symbolic link")
        for part in PurePosixPath(relative).parts:
            target = target / part
            if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
                raise ValueError("The notebook directory contains a symbolic link")
        if not target.resolve().is_relative_to(self.notebook_root.resolve()):
            raise ValueError("The notebook file is outside its directory")
        return target

    def _old_notebooks(self):
        path = self._notebook_path(_NOTEBOOK_MANIFEST)
        if not path.exists():
            return {"format": "pinenote-notebooks", "version": 1, "books": {}, "files": []}
        try:
            kept = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise ValueError("The notebook folder manifest is unreadable; existing files were left alone") from exc
        if (not isinstance(kept, dict) or kept.get("format") != "pinenote-notebooks" or kept.get("version") != 1
                or not isinstance(kept.get("books"), dict) or not isinstance(kept.get("files"), list)):
            raise ValueError("An unmanaged notebook manifest already exists")
        for item in kept["files"]:
            if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256", "")))
                    or not isinstance(item.get("size"), int) or item["size"] < 0):
                raise ValueError("The notebook folder manifest has invalid files")
            self._notebook_path(item["path"])
        return kept

    def _notebook_snapshot(self):
        with self.store.connection() as db:
            books = {row["id"]: dict(row) for row in db.execute("SELECT * FROM prompt_books WHERE removed_at IS NULL")}
            pages = [dict(row) for row in db.execute(
                "SELECT p.*,bp.book_id FROM prompt_book_pages bp JOIN prompts p ON p.id=bp.prompt_id "
                "JOIN prompt_books b ON b.id=bp.book_id WHERE b.removed_at IS NULL AND p.removed_at IS NULL AND p.inline_in IS NULL ORDER BY p.seq")]
            rank = {(bid, pid): at for bid in books for at, pid in enumerate(archive.notebook_order(db, bid))}
            pages.sort(key=lambda row: (row["book_id"], rank.get((row["book_id"], row["id"]), len(rank)), row["seq"]))
        return books, pages

    def _notebook_plan(self, snapshot, selected=None):
        """Describe a complete project from maintained notebooks, using relative links."""
        books, members = snapshot
        if selected is not None and selected not in books:
            raise KeyError(selected)
        paths = {}
        for bid, book in books.items():
            if not _BOOK_ID.fullmatch(bid):
                raise ValueError("Invalid notebook id")
            chain, seen, cursor = [], set(), bid
            while cursor in books:
                if cursor in seen or len(chain) >= MAX_NOTEBOOK_DEPTH:
                    raise ValueError("The notebook hierarchy is cyclic or too deep")
                seen.add(cursor)
                current = books[cursor]
                chain.append(_named_folder(current["name"], cursor))
                cursor = current.get("parent")
            paths[bid] = "/notebooks/".join(reversed(chain))
        chosen = {bid for bid in books if selected is None or bid == selected or paths[bid].startswith(paths[selected] + "/notebooks/")}
        buffers, sources, desired, manifests = {}, {}, {}, {}
        folded = set()

        def add(relative, raw=None, source=None, entry=None):
            self._notebook_path(relative)
            if relative.casefold() in folded:
                raise ValueError("The notebook contains duplicate file paths")
            folded.add(relative.casefold())
            if raw is not None:
                buffers[relative] = raw
                info = {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            else:
                sources[relative] = source
                info = {"size": entry["size"], "sha256": entry["sha256"]}
            desired[relative] = {"path": relative, **info}

        def links(items):
            return "".join("- [" + _label(name) + "](<" + quote(relative, safe="/") + ">)\n" for name, relative in items)

        if selected is None:
            roots = sorted((b for b in books.values() if b.get("parent") not in books), key=lambda b: (b["name"].casefold(), b["id"]))
            add("index.md", ("# Notebooks\n\n" + links((b["name"], paths[b["id"]] + "/index.md") for b in roots)).encode("utf-8"))
        canonical = {}
        for bid in sorted(chosen):
            book, directory = books[bid], paths[bid]
            pages = {row["id"]: row for row in members if row["book_id"] == bid}
            locations, titles = {}, {}
            for pid, page in pages.items():
                titles[pid] = page["title"] or page.get("auto_title") or page["text"].split("\n", 1)[0][:120] or "Untitled page"
            for pid in pages:
                chain, seen, cursor = [], set(), pid
                while cursor in pages:
                    if cursor in seen or len(chain) >= MAX_NOTEBOOK_DEPTH:
                        raise ValueError("The notebook page hierarchy is cyclic or too deep")
                    seen.add(cursor)
                    chain.append(_named_folder(titles[cursor], cursor))
                    cursor = pages[cursor].get("parent")
                locations[pid] = "pages/" + "/subpages/".join(reversed(chain))
            for pid in pages:
                manifest = canonical.get(pid)
                if manifest is None:
                    manifest = canonical[pid] = self.sync(pid)
                children = [child for child in pages if pages[child].get("parent") == pid]
                for item in manifest["files"]:
                    relative = directory + "/" + locations[pid] + "/" + item["path"]
                    source = self._inside(self._folder(pid), item["path"])
                    if item["path"] == "page.md" and children:
                        raw = source.read_bytes()
                        if len(raw) != item["size"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
                            raise ValueError("A page file changed before notebook export; its checksum no longer matches")
                        tail = "\n## Subpages\n\n" + links((titles[child], "subpages/" + locations[child].rsplit("/subpages/", 1)[-1] + "/page.md") for child in children)
                        add(relative, raw + tail.encode("utf-8"))
                    else:
                        add(relative, source=source, entry=item)
            child_books = sorted((child for child in books.values() if child.get("parent") == bid), key=lambda b: (b["name"].casefold(), b["id"]))
            top_pages = [pid for pid in pages if pages[pid].get("parent") not in pages]
            text = "# " + _label(book["name"]) + "\n"
            if top_pages:
                text += "\n## Pages\n\n" + links((titles[pid], locations[pid] + "/page.md") for pid in top_pages)
            if child_books:
                text += "\n## Notebooks\n\n" + links((child["name"], "notebooks/" + _named_folder(child["name"], child["id"]) + "/index.md") for child in child_books)
            info = {"format": "pinenote-notebook", "version": 1, "id": bid, "name": book["name"], "parent": book.get("parent"),
                    "pages": [{"id": pid, "title": titles[pid], "parent": pages[pid].get("parent"), "path": locations[pid] + "/page.md"} for pid in pages],
                    "notebooks": [{"id": child["id"], "name": child["name"], "path": "notebooks/" + _named_folder(child["name"], child["id"]) + "/index.md"} for child in child_books]}
            manifests[bid] = {"id": bid, "name": book["name"], "parent": book.get("parent"), "path": directory}
            add(directory + "/index.md", text.encode("utf-8"))
            add(directory + "/notebook.json", _json(info))
        return manifests, desired, buffers, sources

    def sync_notebooks(self):
        """Mirror maintained notebooks; keep untracked files and the stable page API."""
        with self._lock:
            snapshot = self._notebook_snapshot()
            fingerprint = hashlib.sha256(_json((snapshot, self._deleted_recordings_at))).hexdigest()
            old = self._old_notebooks()
            if self._notebooks_seen == fingerprint:
                return old["books"]
            if not snapshot[0] and not old["files"]:
                self._notebooks_seen = fingerprint
                return {}
            manifests, desired, buffers, sources = self._notebook_plan(snapshot)
            previous = {item["path"]: item for item in old["files"]}
            unchanged = set()
            for relative, item in desired.items():
                path = self._notebook_path(relative)
                if path.exists():
                    prior = previous.get(relative)
                    if prior is None or not path.is_file():
                        raise OSError("An unmanaged file already occupies this notebook path: " + relative)
                    details = path.stat()
                    if details.st_size != prior["size"] or details.st_mtime_ns != prior.get("mtime_ns"):
                        if _digest(path) != prior["sha256"]:
                            raise OSError("A notebook file was changed outside PineNote; it was left alone: " + relative)
                    if prior["sha256"] == item["sha256"] and details.st_size == item["size"]:
                        unchanged.add(relative)
            copies = sum(item["size"] for relative, item in desired.items() if relative not in unchanged)
            if copies and shutil.disk_usage(self.data_dir).free < copies + board.KEEP_FREE:
                raise OSError("There is not enough free space for the notebook folders")
            owned = dict(previous)
            try:
                for relative, item in desired.items():
                    path = self._notebook_path(relative)
                    if relative not in unchanged:
                        self._write(path, buffers.get(relative), sources.get(relative), item["sha256"])
                    item["mtime_ns"] = path.stat().st_mtime_ns
                    owned[relative] = item
            except BaseException:
                # A retry may replace only the files this attempt actually wrote.
                self._write(self._notebook_path(_NOTEBOOK_MANIFEST), _json({**old, "files": list(owned.values())}))
                raise
            kept = {"format": "pinenote-notebooks", "version": 1, "books": manifests,
                    "files": sorted(desired.values(), key=lambda item: item["path"])}
            # Publish destination ownership before retiring an old location, but
            # retain its records until cleanup succeeds. A locked file or an
            # interrupted move must remain discoverable on the next retry.
            stale = set(previous) - set(desired)
            if stale:
                self._write(self._notebook_path(_NOTEBOOK_MANIFEST), _json({**kept, "files": sorted(owned.values(), key=lambda item: item["path"])}))
            trim = set()
            for relative in stale:
                path = self._notebook_path(relative)
                if path.is_file() and _digest(path) == previous[relative]["sha256"]:
                    path.unlink()
                parent = path.parent
                while parent != self.notebook_root:
                    trim.add(parent)
                    parent = parent.parent
            for directory in sorted(trim, key=lambda path: len(path.parts), reverse=True):
                try:
                    directory.rmdir()
                except OSError:
                    pass
            self._write(self._notebook_path(_NOTEBOOK_MANIFEST), _json(kept))
            self._notebooks_seen = fingerprint
            return manifests

    def sync_notebooks_saved(self):
        try:
            self.sync_notebooks()
            return True
        except (OSError, ValueError, KeyError):
            logging.getLogger(__name__).exception("Notebooks were saved; their folders will retry")
            return False

    def notebook_bundle(self, book_id):
        """Export one whole notebook subtree with no original-machine dependencies."""
        with self._lock:
            manifests, desired, buffers, sources = self._notebook_plan(self._notebook_snapshot(), selected=book_id)
            prefix = manifests[book_id]["path"]
            root = prefix.rsplit("/", 1)[-1]
            stream = tempfile.SpooledTemporaryFile(max_size=8 << 20, mode="w+b")
            try:
                with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as bundle:
                    for relative, item in sorted(desired.items()):
                        name = root + relative[len(prefix):]
                        digest, size = hashlib.sha256(), 0
                        with bundle.open(name, "w", force_zip64=True) as packed:
                            if relative in buffers:
                                packed.write(buffers[relative])
                                digest.update(buffers[relative])
                                size = len(buffers[relative])
                            else:
                                with sources[relative].open("rb") as source:
                                    while chunk := source.read(1 << 20):
                                        digest.update(chunk)
                                        size += len(chunk)
                                        packed.write(chunk)
                        if size != item["size"] or digest.hexdigest() != item["sha256"]:
                            raise ValueError("A notebook file changed during export; its checksum no longer matches")
                stream.seek(0)
                return stream
            except BaseException:
                stream.close()
                raise

    def file(self, page_id, relative):
        manifest = self.sync(page_id)
        if relative not in {file["path"] for file in manifest["files"]}:
            raise KeyError(relative)
        return self._inside(self._folder(page_id), relative)

    def shared(self):
        self.sync_changed()
        with self.store.connection() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM prompts ORDER BY seq")]
        items = []
        for pid in ids:
            manifest = self._old(self._folder(pid))
            for file in manifest.get("files", []):
                items.append({**file, "id": pid, "relative": file["path"], "path": manifest["path"] + "/" + file["path"],
                              "url": "/notebook/folders/" + quote(pid, safe="") + "/files/" + quote(file["path"], safe="/")})
        return {"items": items, "pages": ids}

    def bundle(self, page_id):
        """Return a seekable ZIP stream. The HTTP response must close it afterward."""
        with self._lock:
            manifest = self.sync(page_id)
            stream = tempfile.SpooledTemporaryFile(max_size=8 << 20, mode="w+b")
            try:
                with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as bundle:
                    for file in manifest["files"]:
                        path = self._inside(self._folder(page_id), file["path"])
                        digest, size = hashlib.sha256(), 0
                        with path.open("rb") as original, bundle.open(folder_name(page_id) + "/" + file["path"], "w", force_zip64=True) as packed:
                            while chunk := original.read(1 << 20):
                                digest.update(chunk)
                                size += len(chunk)
                                packed.write(chunk)
                        if digest.hexdigest() != file["sha256"] or size != file["size"]:
                            raise ValueError("Page folder file '" + file["path"] + "' changed outside PineNote; export stopped because its checksum no longer matches")
                stream.seek(0)
                return stream
            except BaseException:
                stream.close()
                raise

    def import_bundle(self, source, book=None):
        """Restore our ZIP as a new page; originals and model views keep their meaning.

        No archive filename is extracted directly. Every original is streamed to
        a fresh board blob and registered inside one database transaction.
        """
        from . import models, news

        allocated = []
        try:
            with zipfile.ZipFile(source) as bundle:
                members = bundle.infolist()
                if not members or len(members) > MAX_IMPORT_FILES or sum(f.file_size for f in members) > MAX_IMPORT_BYTES:
                    raise ValueError("The page bundle is too large")
                if shutil.disk_usage(self.data_dir).free < sum(f.file_size for f in members) + board.KEEP_FREE:
                    raise OSError("There is not enough free space for this page bundle")
                names, names_lower, root = {}, set(), None
                for item in members:
                    name = item.filename.rstrip("/") if item.is_dir() else item.filename
                    if not safe_relative(name) or stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                        raise ValueError("The page bundle contains an unsafe path or unsupported entry")
                    parts = name.split("/")
                    if item.is_dir() and len(parts) == 1:
                        if root is not None and root != parts[0]:
                            raise ValueError("A page bundle must contain one page folder")
                        root = parts[0]
                        continue
                    if len(parts) < 2 or root is not None and parts[0] != root:
                        raise ValueError("A page bundle must contain one page folder")
                    root = parts[0]
                    relative = "/".join(parts[1:])
                    if item.is_dir():
                        continue
                    if relative.casefold() in names_lower:
                        raise ValueError("The page bundle contains duplicate file paths")
                    if relative not in ("page.md", "page.json", _HISTORY) and not relative.startswith(("assets/", "media/")):
                        raise ValueError("The page bundle contains an unsupported file")
                    names[relative] = item
                    names_lower.add(relative.casefold())
                if not {"page.md", "page.json"} <= names.keys() or names["page.json"].file_size > 8_000_000:
                    raise ValueError("The bundle is missing its PineNote page metadata")
                metadata = json.loads(bundle.read(names["page.json"]))
                if not isinstance(metadata, dict) or metadata.get("format") != "pinenote-page" or metadata.get("version") != 1:
                    raise ValueError("This is not a supported PineNote page bundle")
                body, files, registered = metadata.get("html"), metadata.get("files"), metadata.get("models", [])
                if not isinstance(body, str) or len(body) > MAX_PAGE_HTML or not isinstance(files, list) or not isinstance(registered, list):
                    raise ValueError("The page bundle has invalid content")
                if len(registered) > len(files):
                    raise ValueError("The page bundle repeats model metadata")
                history = _validate_history(json.loads(bundle.read(names[_HISTORY]))) if _HISTORY in names else None
                if history:
                    # Old revisions must still be able to resolve their original
                    # attachments after import. Existing page ownership is used,
                    # so a recovered older attachment is also available to copy.
                    by_id = {f.get("id"): f for f in files if isinstance(f, dict)}
                    for file in history["files"]:
                        if file["id"] in by_id:
                            if any(by_id[file["id"]].get(k) != file.get(k) for k in ("sha256", "size")):
                                raise ValueError("The page history disagrees with an attachment")
                        else:
                            files.append(file)
                            by_id[file["id"]] = file
                title, tags = metadata.get("title", "Untitled page"), metadata.get("tags", [])
                if not isinstance(title, str) or len(title) > 200 or not isinstance(tags, list) or len(tags) > 60 or any(not isinstance(t, str) or len(t) > 120 for t in tags):
                    raise ValueError("The page bundle has invalid title or tags")
                drawing = ink.Ink.model_validate(metadata["ink"]).model_dump() if metadata.get("ink") is not None else None
                notebooks = metadata.get("notebooks", [])
                if not isinstance(notebooks, list) or len(notebooks) > 200 or any(
                        not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip()
                        or len(item["name"]) > 120 or not isinstance(item.get("id"), str)
                        or not re.fullmatch(r"[0-9a-f]{32}", item["id"]) for item in notebooks):
                    raise ValueError("The page bundle has invalid notebook metadata")
                paths, ids = set(), set()
                for file in files:
                    if (not isinstance(file, dict) or not re.fullmatch(board.ID, str(file.get("id", "")))
                            or not isinstance(file.get("path"), str) or file["path"] not in names or not file["path"].startswith(("assets/", "media/"))
                            or not re.fullmatch(r"[0-9a-f]{64}", str(file.get("sha256", "")))
                            or file.get("size") != names[file["path"]].file_size
                            or not isinstance(file.get("name", ""), str) or len(file.get("name", "")) > 400
                            or not isinstance(file.get("folder", ""), str) or len(file.get("folder", "")) > 2000):
                        raise ValueError("The page bundle has an invalid attachment")
                    if file["path"] in paths or file["id"] in ids:
                        raise ValueError("The page bundle repeats an attachment")
                    paths.add(file["path"])
                    ids.add(file["id"])
                thumbnail = metadata.get("thumbnail")
                if thumbnail is not None and (not isinstance(thumbnail, dict)
                        or not isinstance(thumbnail.get("id"), str) or thumbnail["id"] not in ids
                        or not isinstance(thumbnail.get("path"), str)
                        or not any(file["id"] == thumbnail["id"] and file["path"] == thumbnail["path"] for file in files)):
                    raise ValueError("The page bundle has an invalid thumbnail")
                # Validate every model before creating files or a database page.
                model_paths = set()
                for model in registered:
                    if (not isinstance(model, dict) or not isinstance(model.get("path"), str) or model["path"] not in paths
                            or model.get("preview") is not None and (not isinstance(model["preview"], str) or model["preview"] not in paths)
                            or not isinstance(model.get("resources", []), list) or any(not isinstance(p, str) or p not in paths for p in model.get("resources", []))):
                        raise ValueError("The page bundle has invalid model resources")
                    if model["path"] in model_paths:
                        raise ValueError("The page bundle repeats model metadata")
                    model_paths.add(model["path"])
                    if model.get("view") is not None:
                        models.ModelView.model_validate(model["view"])
                blob_root = self.data_dir / "board"
                blob_root.mkdir(parents=True, exist_ok=True)
                staged = []
                for file in files:
                    blob = uuid.uuid4().hex
                    target = self._inside(blob_root, blob)
                    allocated.append(target)
                    digest = hashlib.sha256()
                    with bundle.open(names[file["path"]]) as incoming, target.open("xb") as output:
                        while chunk := incoming.read(1 << 20):
                            digest.update(chunk)
                            output.write(chunk)
                    if digest.hexdigest() != file["sha256"]:
                        raise ValueError("An attachment in the page bundle failed its checksum")
                    staged.append((file, blob))
                with self.store.connection() as db:
                    if book is not None and not db.execute("SELECT 1 FROM prompt_books WHERE id=? AND removed_at IS NULL", (book,)).fetchone():
                        raise KeyError(book)
                    made = archive.create(db, "<p><br></p>", title=title, tags=tags, idea=bool(metadata.get("idea")), empty=True)
                    page_id, mapping, path_ids = made["id"], {}, {}
                    for file, blob in staged:
                        parts = file["path"].split("/")
                        fid = board.add(db, page_id, file.get("name") or parts[-1], blob, file["size"], file["sha256"], file.get("folder", "/".join(parts[1:-1])))
                        mapping[file["id"]] = path_ids[file["path"]] = fid
                        if parts[0] == "assets":
                            db.execute("INSERT OR IGNORE INTO notebook_asset_files VALUES(?)", (fid,))
                    restored = _RestoreHTML(bundle, names, mapping)
                    restored.feed(body)
                    rich = "".join(restored.out)
                    if len(rich) > MAX_PAGE_HTML:
                        raise ValueError("The restored page is too large for the editor")
                    changes = {"page": rich, "ink": drawing}
                    if thumbnail is not None:
                        changes["thumbnail"] = mapping[thumbnail["id"]]
                    archive.update(db, page_id, changes, "page bundle import")
                    if history:
                        # Discard only the temporary empty/import editor states.
                        # Reinsert the complete graph with fresh database IDs;
                        # block identities are rebuilt after file ID remapping.
                        db.execute("DELETE FROM page_versions WHERE prompt_id=?", (page_id,))
                        db.execute("DELETE FROM page_blocks WHERE prompt_id=?", (page_id,))
                        version_ids = {}
                        for record in history["versions"]:
                            old_html = "".join(history["blocks"][sha] for sha in record["blocks"])
                            old_html = _BLOCK_REFERENCE.sub(lambda m: 'src="' + history["blocks"][m[1]] + '"', old_html)
                            restored = _RestoreHTML(bundle, names, mapping)
                            restored.feed(old_html)
                            historical_page = archive.clean("".join(restored.out))
                            version_ids[record["id"]] = versions._insert(db, page_id, record["main"], version_ids.get(record["parent"]),
                                version_ids.get(record["other"]), record["title"], historical_page, record["by"], record["kind"], record["note"], record["at"])
                        db.execute("UPDATE prompts SET last_edited_at=?,last_active_at=? WHERE id=?",
                                   (history["last_edited_at"], history["last_active_at"], page_id))
                        versions.ensure(db, page_id)
                    for model in registered:
                        fid = path_ids[model["path"]]
                        req = models.RegisterModel(file=fid, preview=path_ids.get(model.get("preview")),
                                                   resources=[path_ids[p] for p in dict.fromkeys(model.get("resources", [])) if p not in (model["path"], model.get("preview"))],
                                                   source=model.get("source", "file"))
                        models.register(db, req)
                        if model.get("view") is not None:
                            models.save_view(db, fid, models.ModelView.model_validate(model["view"]))
                    if book:
                        db.execute("INSERT INTO prompt_book_pages(book_id,prompt_id,added_at) VALUES(?,?,strftime('%s','now'))", (book, page_id))
                    else:
                        for notebook in notebooks:
                            existing = db.execute("SELECT id FROM prompt_books WHERE removed_at IS NULL AND (id=? OR name=? COLLATE NOCASE) ORDER BY id=? DESC LIMIT 1",
                                                  (notebook["id"], notebook["name"], notebook["id"])).fetchone()
                            archive.save_book(db, existing["id"] if existing else None, None if existing else notebook["name"], add=[page_id])
                    news.touch(db, page_id, "page bundle import")
                    made = archive.get(db, page_id)
            allocated.clear()  # committed originals are now owned by the new page
            if not self.sync_saved(made["id"]):
                made["folder_pending"] = True
            return made
        except (zipfile.BadZipFile, zipfile.LargeZipFile, UnicodeError, json.JSONDecodeError, NotImplementedError, EOFError, RecursionError, zlib.error) as exc:
            raise ValueError("The page bundle is damaged or invalid") from exc
        finally:
            for path in allocated:
                path.unlink(missing_ok=True)


class _RestoreHTML(_PortableHTML):
    def __init__(self, bundle, members, mapping):
        super().__init__({}, {})
        self.bundle, self.members, self.mapping = bundle, members, mapping
        self.out = _LimitedHTML()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("data-file") in self.mapping:
            attrs["data-file"] = self.mapping[attrs["data-file"]]
        if tag == "img":
            relative = unquote(attrs.get("src") or "")
            if relative in self.members and relative.startswith("media/"):
                kind = PurePosixPath(relative).suffix.lower().lstrip(".")
                kind = "jpeg" if kind == "jpg" else kind
                if kind not in ("png", "jpeg", "gif", "webp") or self.members[relative].file_size > MAX_PAGE_HTML:
                    raise ValueError("The page bundle has an unsupported inline image")
                attrs["src"] = "data:image/" + kind + ";base64," + base64.b64encode(self.bundle.read(self.members[relative])).decode("ascii")
        self.out.append("<" + tag + "".join(" " + key + '="' + html.escape(value or "", quote=True) + '"' for key, value in attrs.items()) + ">")


class _LimitedHTML(list):
    """Bound expansion while inline images are restored, not after allocating it."""
    def __init__(self):
        super().__init__()
        self.size = 0

    def append(self, value):
        self.size += len(value)
        if self.size > MAX_PAGE_HTML:
            raise ValueError("The restored page is too large for the editor")
        super().append(value)
