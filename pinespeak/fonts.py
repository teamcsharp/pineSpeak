"""The shared font library: which fonts exist, their files, and packed copies of the ones pages use."""
import base64
import hashlib
import html
import json
import os
import re
import struct
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

KINDS = {".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff"}
MAX_FONT = 20_000_000
RESCAN_SECONDS = 600
ID = r"^[0-9a-f]{20}$"
_FAMILY = re.compile(r"font-family\s*:\s*([^;]+)", re.I)
_STYLE = re.compile(r'style="([^"]*)"')


def css_name(name):
    """The family name as pages store it: only characters a saved style may hold."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w .-]", " ", name)).strip()[:80]


def _tables(file):
    """The name and OS/2 tables of an open TrueType, OpenType or WOFF file, reading little else."""
    data = file.read(4096)
    found, packed = {}, data[:4] == b"wOFF"
    if not packed and data[:4] not in (b"\0\1\0\0", b"OTTO", b"true"):
        raise ValueError("Not a font")
    count = struct.unpack(">H", data[12:14] if packed else data[4:6])[0]
    for n in range(count):
        if packed:
            tag, start, size, full = struct.unpack(">4sIII", data[44 + n * 20:60 + n * 20])
        else:
            tag, _, start, size = struct.unpack(">4sIII", data[12 + n * 16:28 + n * 16])
            full = size
        if tag in (b"name", b"OS/2"):
            file.seek(start)
            raw = file.read(min(size, 1_000_000))
            found[tag] = zlib.decompressobj().decompress(raw, 1_000_000) if packed and size < full else raw
    return found


def describe(file):
    """Family name, bold and italic, as Windows groups them."""
    tables = _tables(file)
    names, table = {}, tables.get(b"name", b"")
    if len(table) >= 6:
        _, count, base = struct.unpack(">HHH", table[:6])
        for n in range(count):
            row = table[6 + n * 12:18 + n * 12]
            if len(row) < 12:
                break
            platform, _, language, kind, size, at = struct.unpack(">6H", row)
            if kind not in (1, 2):
                continue
            raw = table[base + at:base + at + size]
            text = raw.decode("mac_roman" if platform == 1 else "utf-16-be", "replace").replace("\0", "").strip()
            rank = (platform == 3) + (language in (0, 0x409))
            if text and rank >= names.get(kind, (-1, ""))[0]:
                names[kind] = (rank, text)
    look = names.get(2, (0, ""))[1].lower()
    bold, italic = "bold" in look, "italic" in look or "oblique" in look
    os2 = tables.get(b"OS/2", b"")
    if len(os2) >= 64:
        flags = struct.unpack(">H", os2[62:64])[0]
        bold, italic = bold or bool(flags & 32), italic or bool(flags & 1)
    return names.get(1, (0, ""))[1], bold, italic


class Library:
    """Reads the first font folder that is there. Fonts used in pages are also kept with PineSpeak's own data."""

    def __init__(self, folders, keep):
        self.folders, self.keep = [Path(f) for f in folders], Path(keep)
        self.lock, self.faces, self.looked, self.scanning = threading.RLock(), {}, 0, False
        self.packed = self._read("packed.json")
        self.known = self._read("known.json")  # what each unchanged file is, so later scans are quick

    def _read(self, name):
        try:
            return json.loads((self.keep / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self, name, value):
        self.keep.mkdir(parents=True, exist_ok=True)
        draft = self.keep / (name + ".new")
        draft.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        draft.replace(self.keep / name)

    def _look(self, path, where):
        try:
            stat = path.stat()
            mark = [stat.st_size, int(stat.st_mtime)]
            old = self.known.get(where)
            if old and old["mark"] == mark:
                return old
            try:
                if stat.st_size > MAX_FONT:
                    raise ValueError("Too large")
                with path.open("rb") as file:
                    family, bold, italic = describe(file)
            except (ValueError, struct.error, zlib.error):
                family, bold, italic = None, False, False  # damaged; do not read it again
        except OSError:
            return None
        return {"mark": mark, "family": None if family is None else family or path.stem, "bold": bold, "italic": italic}

    def scan(self):
        for folder in self.folders:
            try:
                if not any(folder.iterdir()):
                    continue
            except OSError:
                continue
            faces, known = {}, {}
            paths = [Path(parent, name) for parent, _, files in os.walk(folder) for name in sorted(files)
                     if os.path.splitext(name)[1].lower() in KINDS and not name.startswith("._")]
            with ThreadPoolExecutor(8) as readers:  # the folder is usually across the network
                looked = list(readers.map(lambda p: self._look(p, p.relative_to(folder).as_posix()), paths))
            for path, face in zip(paths, looked):
                if face is None:
                    continue
                where, kind = path.relative_to(folder).as_posix(), path.suffix.lower()
                known[where] = face
                name = css_name(face["family"] or "")
                if not name:
                    continue
                key = (name.lower(), face["bold"], face["italic"])
                better = (kind != ".woff", face["mark"][0])  # the same face often comes in several files
                if key not in faces or better > faces[key]["better"]:
                    faces[key] = {"id": hashlib.sha1(f"{where}|{face['mark']}".encode()).hexdigest()[:20], "family": name, "bold": face["bold"],
                                  "italic": face["italic"], "path": str(path), "kind": kind, "better": better}
            if not known:
                continue
            with self.lock:
                self.faces = {f["id"]: f for f in faces.values()}
                if known != self.known:
                    self.known = known
                    self._write("known.json", known)
            return

    def _refresh(self, wait):
        with self.lock:
            due = not self.scanning and time.monotonic() - self.looked > (RESCAN_SECONDS if self.looked and self.faces else 20 if self.looked else -1)
            if due:
                self.scanning = True

                def work():
                    try:
                        self.scan()
                    finally:
                        self.looked, self.scanning = time.monotonic(), False
                self.worker = threading.Thread(target=work, name="fonts", daemon=True)
                self.worker.start()
        if wait and not self.faces:
            self.worker.join(25)

    def _all(self):
        """Every face: from the folder, and packed ones the folder no longer has."""
        with self.lock:
            faces = list(self.faces.values())
            have = {(f["family"].lower(), f["bold"], f["italic"]) for f in faces}
            return faces + [f for f in self.packed.values() if (f["family"].lower(), f["bold"], f["italic"]) not in have]

    def listing(self):
        self._refresh(wait=True)
        families = {}
        for f in self._all():
            entry = families.setdefault(f["family"].lower(), {"family": f["family"], "faces": []})
            entry["faces"].append({k: f[k] for k in ("id", "bold", "italic")})
        for entry in families.values():
            entry["faces"].sort(key=lambda f: (f["bold"], f["italic"]))
        return [families[k] for k in sorted(families)]

    def file(self, fid):
        kept = self.packed.get(fid)
        face = kept or self.faces.get(fid)
        if face is None:
            raise KeyError(fid)
        path = self.keep / (fid + face["kind"]) if kept else Path(face["path"])
        return path.read_bytes(), KINDS[face["kind"]]

    def pack(self, page):
        """Keep a copy of every library font a page uses, so it still opens right without the font folder."""
        wanted = used(page)
        if not wanted:
            return
        self._refresh(wait=True)
        for face in self._all():
            if face["family"].lower() in wanted and face["id"] not in self.packed:
                try:
                    data = Path(face["path"]).read_bytes()
                    self.keep.mkdir(parents=True, exist_ok=True)
                    draft = self.keep / f"{face['id']}{face['kind']}.{threading.get_ident()}"
                    draft.write_bytes(data)
                    draft.replace(self.keep / (face["id"] + face["kind"]))
                except OSError:
                    continue  # the folder went away; the next save tries again
                with self.lock:
                    self.packed[face["id"]] = {k: face[k] for k in ("id", "family", "bold", "italic", "kind")}
                    self._write("packed.json", self.packed)

    def css(self, page):
        """@font-face rules holding every library font a page uses."""
        wanted = used(page)
        self._refresh(wait=bool(wanted))
        rules = []
        for face in self._all() if wanted else ():
            if face["family"].lower() in wanted:
                try:
                    data, kind = self.file(face["id"])
                except (OSError, KeyError):
                    continue
                rules.append(f'@font-face{{font-family:"{face["family"]}";font-weight:{700 if face["bold"] else 400};font-style:'
                             f'{"italic" if face["italic"] else "normal"};src:url(data:{kind};base64,{base64.b64encode(data).decode()})}}')
        return "\n".join(rules)


def used(page):
    """Lower-case family names in a page's styles."""
    names = set()
    for style in _STYLE.findall(page or ""):
        for families in _FAMILY.findall(html.unescape(style)):
            names |= {n.strip().strip("\"'").strip().lower() for n in families.split(",")}
    return names - {""}


def document(title, sections, css):
    """One web page that carries its own fonts and pictures. `sections` hold cleaned pages."""
    page_css = (Path(__file__).parent / "static/notebook.html").read_text(encoding="utf-8")
    tags = page_css.partition("/*tags*/")[2].partition("/*end tags*/")[0]  # the same line icons as in the window
    body = "\n".join((f"<h1>{html.escape(name)}</h1>\n" if name else "") + page for name, page in sections)
    return ('<!doctype html>\n<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\';style-src \'unsafe-inline\';img-src data:;font-src data:">\n'
            f"<title>{html.escape(title)}</title>\n<style>\n{css}\n"
            'body{max-width:860px;margin:40px auto;padding:0 20px;background:#1b2420;color:#e9f1eb;font:15px/1.6 "Segoe UI",system-ui,sans-serif}'
            "a{color:#8fdcb0}img{max-width:100%}table{border-collapse:collapse}td,th{border:1px solid #47614f;padding:4px 9px;min-width:60px}"
            "blockquote{margin:.6em 0;padding-left:14px;border-left:3px solid #8fdcb0}pre{background:#121a16;padding:10px;white-space:pre-wrap}"
            f"{tags}"
            "@media print{body{background:#fff;color:#000;margin:0}}\n"
            f"</style></head><body class=\"body\">\n{body}\n</body></html>\n")
