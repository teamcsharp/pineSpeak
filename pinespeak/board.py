"""The Quick Board: anything pasted or dropped into the notebook, kept as files that belong to a page.

Spark holds each file once under data/board, so every computer can fetch it straight away. The PC that keeps
the shared folder copies them there too, sorted by kind.
"""
import hashlib
import json
import mimetypes
import re
import subprocess
import threading
import time
import uuid
from array import array
from pathlib import Path

from . import pictures

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompt_files (
 id TEXT PRIMARY KEY, page TEXT NOT NULL, blob TEXT NOT NULL, top TEXT NOT NULL, folder TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
 size INTEGER NOT NULL, sha256 TEXT NOT NULL, saved_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS prompt_files_page ON prompt_files(page);
CREATE TABLE IF NOT EXISTS file_looks (
 file TEXT PRIMARY KEY, seconds REAL, crop TEXT, jpeg BLOB NOT NULL, chosen_at REAL);
"""
ID = r"^[0-9a-f]{32}$"
MAX_FILE = 8 * 1024 ** 3
KEEP_FREE = 20 * 1024 ** 3  # Spark's disk also holds the library
_KINDS = {
    "Pictures": "png jpg jpeg jfif gif webp bmp svg avif ico tif tiff heic heif psd psb kra xcf exr hdr tga dds raw cr2 nef dng",
    "Videos": "mp4 webm mov m4v mkv avi wmv mpg mpeg ts",
    "Playlists": "m3u m3u8 pls xspf wpl asx cue",
    "Audio": "mp3 wav ogg opus flac m4a aac aif aiff wma mid midi",
    "3D": "blend blend1 fbx obj mtl stl gltf glb dae ply 3ds max ma mb c4d abc usd usda usdc usdz 3mf step stp iges igs x3d zpr ztl spp sbs sbsar bvh vrm",
    "Documents": "pdf doc docx dotx odt rtf txt md csv tsv xls xlsx ods ppt pptx odp epub html htm json xml yaml yml log ini py js ts css c cpp h cs rs go java sh ino",
    "Archives": "zip 7z rar tar gz tgz bz2 xz iso cab",
    "Programs": "exe msi apk appx msix dmg deb rpm jar bat cmd ps1 lnk dll",
}
_KIND = {ending: kind for kind, endings in _KINDS.items() for ending in endings.split()}
# How ffmpeg must read each kind of sound or film; naming it keeps it from following playlists.
_READ = {"mp4": "mov", "mov": "mov", "m4v": "mov", "m4a": "mov", "webm": "matroska", "mkv": "matroska", "avi": "avi", "mp3": "mp3", "wav": "wav",
         "ogg": "ogg", "opus": "ogg", "flac": "flac", "aac": "aac", "wmv": "asf", "wma": "asf", "aif": "aiff", "aiff": "aiff", "mpg": "mpeg", "mpeg": "mpeg"}
_LINK = re.compile(r"https?://\S+", re.I)


def ending(name):
    return name.rsplit(".", 1)[1].lower() if "." in name else ""


def kind(name):
    return _KIND.get(ending(name), "Other")


def clean_name(name):
    """A name that Windows and Linux both accept, with its ending kept."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', "_", name).strip(" .") or "file"
    stem, dot, end = name.rpartition(".")
    return (stem[:120 - len(end)].rstrip(" .") + dot + end) if dot and stem and len(end) <= 12 else name[:120].rstrip(" .")


def media_type(name):
    """Only pictures, films and sound are named as such: anything else is just a file to save."""
    guess = mimetypes.guess_type(name)[0] or ""
    return guess if guess.split("/")[0] in ("image", "video", "audio") else "application/octet-stream"


def shared_path(row_id, name, what, saved):
    return f"Quick Board/{what}/" + time.strftime("%Y-%m-%d_%H%M%S_", time.localtime(saved)) + row_id[:6] + "_" + clean_name(name)


def clean_folder(folder):
    """A path inside a dropped folder, each part a safe name."""
    return "/".join(clean_name(part) for part in re.split(r"[/\\]+", folder or "") if part.strip(" ."))


def add(db, page, name, blob, size, sha256, folder=""):
    """Give a page a file. `folder` is where it was inside a dropped folder, such as robot/textures."""
    now, fid, name = time.time(), uuid.uuid4().hex, clean_name(name)
    if not db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, page)).rowcount:
        raise KeyError(page)
    folder = clean_folder(folder)
    stem, dot, end = name.rpartition(".")
    first, number = name, 2
    while db.execute("SELECT 1 FROM prompt_files WHERE page=? AND folder=? AND name=? COLLATE NOCASE", (page, folder, name)).fetchone():
        name, number = f"{stem} ({number}).{end}" if dot and stem else f"{first} ({number})", number + 1
    db.execute("INSERT INTO prompt_files VALUES(?,?,?,?,?,?,?,?,?,?)", (fid, page, blob, folder.split("/")[0], folder, name, kind(name), size, sha256, now))
    return fid


def get(db, fid):
    return db.execute("SELECT * FROM prompt_files WHERE id=?", (fid,)).fetchone()


def copy(db, page, to):
    """{old file id: its id on the copy}"""
    made = {}
    for row in db.execute("SELECT * FROM prompt_files WHERE page=? ORDER BY rowid", (page,)).fetchall():
        made[row["id"]] = add(db, to, row["name"], row["blob"], row["size"], row["sha256"], row["folder"])
    from . import models
    models.copy_metadata(db, made)
    return made


def of_page(db, page, top=None):
    """Every file on a page, or in one of its folders."""
    return db.execute("SELECT * FROM prompt_files WHERE page=?" + ("" if top is None else " AND top=?") + " ORDER BY folder,rowid",
                      (page,) if top is None else (page, top)).fetchall()


def remove(db, rows):
    """Forget these files. Returns the stored ones that no other page uses, to delete once this is committed."""
    now, unused = time.time(), []
    for row in rows:
        from . import models
        models.remove_metadata(db, row["id"])
        db.execute("DELETE FROM prompt_files WHERE id=?", (row["id"],))
        db.execute("DELETE FROM file_looks WHERE file=?", (row["id"],))
        db.execute("INSERT INTO prompt_erased(id,file,erased_at) VALUES(?,NULL,?)", ("file:" + row["id"], now))
        db.execute("UPDATE prompts SET updated_at=?,thumbnail=CASE WHEN thumbnail=? THEN NULL ELSE thumbnail END WHERE id=?", (now, row["id"], row["page"]))
        if not db.execute("SELECT 1 FROM prompt_files WHERE blob=?", (row["blob"],)).fetchone():
            unused.append(row["blob"])
    return unused


def remove_page(db, page):
    """Before a page is deleted for good: its files, and the copy of its words in the shared folder."""
    if db.execute("SELECT 1 FROM prompts WHERE id=? AND board=1", (page,)).fetchone():
        db.execute("INSERT INTO prompt_erased(id,file,erased_at) VALUES(?,NULL,?)", (page, time.time()))
    return remove(db, db.execute("SELECT * FROM prompt_files WHERE page=?", (page,)).fetchall())


def folder_path(page, top, saved):
    return "Quick Board/Folders/" + time.strftime("%Y-%m-%d_%H%M%S_", time.localtime(saved)) + page.split(":")[1][:6] + "_" + top


def discard(folder, blobs):
    for blob in blobs:
        try:
            (Path(folder) / blob).unlink(missing_ok=True)
        except OSError:
            pass


def words(row):
    """A pasted link or text as the file it becomes in the shared folder."""
    text = row["text"].strip()
    link = _LINK.fullmatch(text)
    title = row["title"] or (re.sub(r"^https?://(www\.)?", "", text) if link else text.split("\n")[0])
    name = title[:60].strip() + (".url" if link else ".txt")
    data = f"[InternetShortcut]\r\nURL={text}\r\n" if link else text + "\n"
    return name, "Links" if link else "Notes", data.encode("utf-8")


def shared(db):
    """Everything that belongs in the shared folder, and where."""
    items = [{"id": "file:" + r["id"], "sha256": r["sha256"], "size": r["size"],
              "path": folder_path(r["page"], r["top"], r["logged_at"]) + r["folder"][len(r["top"]):] + "/" + r["name"] if r["top"]
              else shared_path(r["id"], r["name"], r["kind"], r["saved_at"])}
             for r in db.execute("SELECT f.*,p.logged_at FROM prompt_files f JOIN prompts p ON p.id=f.page ORDER BY f.rowid")]
    for row in db.execute("SELECT id,text,title,logged_at FROM prompts WHERE board=1 AND text!='' ORDER BY seq"):
        name, what, data = words(row)
        items.append({"id": row["id"], "path": shared_path(row["id"].split(":")[1], name, what, row["logged_at"]),
                      "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
    return items


_STILL = {"png": "png_pipe", "jpeg": "jpeg_pipe", "webp": "webp_pipe", "gif": "gif", "bmp": "bmp_pipe", "tiff": "tiff_pipe"}
_drawing = threading.Semaphore(2)  # a long list asks for many at once


def look(path, name, seconds=None, crop=None, ffmpeg="ffmpeg"):
    """A small JPEG that stands for a picture or a film: the frame at `seconds`, and of it the part `crop` (x, y, width, height from 0 to 1)."""
    film = kind(name) == "Videos"
    how = _READ.get(ending(name)) if film else _STILL.get(pictures.format_of(path) or ending(name))
    if not how or kind(name) not in ("Pictures", "Videos"):
        return None
    x, y, w, h = crop or (0, 0, 1, 1)
    shape = f"crop=w='max(2,iw*{w:.6f})':h='max(2,ih*{h:.6f})':x='iw*{x:.6f}':y='ih*{y:.6f}'," if crop else ""
    # Near its end a film has no further frame, and a very short one has none at half a second.
    for at in dict.fromkeys([.5, 0.0] if seconds is None else [seconds, max(0.0, seconds - .25), 0.0]) if film else [None]:
        with _drawing:
            made = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-f", how, *(["-ss", f"{at:.3f}"] if at else []), "-i", str(path), "-an", "-frames:v", "1",
                                   "-vf", shape + "scale=w='min(640,iw)':h=-2,format=yuvj420p", "-c:v", "mjpeg", "-q:v", "4", "-f", "image2pipe", "pipe:1"], capture_output=True, timeout=60)
        if made.stdout[:3] == b"\xff\xd8\xff":
            return made.stdout
    return None


def can_hear(name):
    return ending(name) in _READ


def sound(path, name, ffmpeg="ffmpeg"):
    """A film's or recording's sound in pieces of at most four minutes (16 kHz mono PCM), cut where it is quiet."""
    command = [ffmpeg, "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-f", _READ[ending(name)], "-i", str(path),
               "-vn", "-t", "10800", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
    second, rest, heard = 32000, b"", False
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        raise RuntimeError("Spark's sound tools (ffmpeg) are missing")
    try:
        while True:
            more = process.stdout.read(240 * second - len(rest))
            rest += more
            if len(rest) < 240 * second:  # the end
                break
            step, start = 3200, 230 * second  # a tenth of a second at a time, over the last ten seconds
            loud = [sum(map(abs, array("h", rest[at:at + step])[::8])) for at in range(start, 240 * second, step)]
            cut = start + loud.index(min(loud)) * step
            heard = True
            yield rest[:cut]
            rest = rest[cut:]
        if len(rest) >= second // 5:
            heard = True
            yield rest
    finally:
        process.kill()
        process.wait()
        process.stdout.close()
    if not heard:
        raise ValueError("There is no sound in that file")
