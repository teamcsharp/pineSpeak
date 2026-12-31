"""Pictures in documents: upright, in a format every browser shows, and never over 5 MB."""
import logging
import re
import shutil
import struct
import subprocess
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)
MOST = 5_000_000
LONG = 6000  # the longest side, in pixels, of one that has to be made smaller
_ONE = threading.BoundedSemaphore(2)
_WINDOWS = b"PineSpeak windows\0"  # where the windows are in a screenshot, for cropping to one of them


def tool():
    return shutil.which("magick") if sys.platform == "win32" else shutil.which("convert")  # Windows' own convert is for disks


def format_of(path):
    """What the file really is, whatever it is called."""
    with Path(path).open("rb") as file:
        head = file.read(4096)
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return None if b"acTL" in head else "png"  # a moving one would lose its movement
    if head[:4] == b"GIF8":
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return None if head[12:16] == b"VP8X" and head[20] & 2 else "webp"
    if head[4:8] == b"ftyp":
        brands = head[8:max(16, min(64, struct.unpack(">I", head[:4])[0]))]
        return "avif" if b"avif" in brands else "heic" if re.search(b"heic|heix|heim|heis|mif1", brands) else None
    if head[:4] in (b"II*\0", b"MM\0*"):
        return "tiff"
    return "bmp" if head[:2] == b"BM" else None


def _run(*command):
    done = subprocess.run([str(c) for c in command], capture_output=True, timeout=150, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise RuntimeError(done.stderr.decode(errors="replace")[-300:] or "failed")
    return done.stdout


def _windows(path):
    """The note about the windows in one of PineLink's own screenshots."""
    data, at = Path(path).read_bytes(), 8
    while at + 12 <= len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        if kind == b"tEXt" and data[at + 8:at + 8 + size].startswith(_WINDOWS):
            return data[at + 8:at + 8 + size]
        at += 12 + size
    return b""


def fit(path, name):
    """Make the picture at `path` fit for a document, in place. Returns the name it has now.

    A picture that is small enough and that browsers can show is left exactly as it came. If it cannot be made
    smaller, it stays as it was: nothing is ever lost."""
    path = Path(path)
    kind, convert = format_of(path), tool()
    if kind is None or convert is None or path.stat().st_size <= MOST and kind not in ("heic", "tiff", "bmp"):
        return name
    out = path.with_name(path.name + ".fit")
    try:
        with _ONE:
            if kind == "gif":
                end = _gif(path, out)
            else:
                end = _still(convert, path, out, kind)
        if not out.is_file() or not 0 < out.stat().st_size <= MOST:
            raise RuntimeError("it stayed too large")
        out.replace(path)
        stem = name.rpartition(".")[0] or name
        return name if name.lower().endswith((".jpg", ".jpeg") if end == "jpg" else "." + end) else f"{stem}.{end}"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        log.warning("A picture for a document could not be made smaller: %s", exc)
        return name
    finally:
        out.unlink(missing_ok=True)


def _still(convert, path, out, kind):
    source, upright = f"{kind}:{path}[0]", ["-auto-orient", "-resize", f"{LONG}x{LONG}>"]
    clear = kind in ("png", "webp", "tiff", "avif") and _run(convert, source, "-format", "%[opaque]", "info:").strip().lower() != b"true"
    if clear:  # see-through parts stay see-through
        for quality, side in ((90, LONG), (85, 4000), (80, 2800), (75, 2000)):
            _run(convert, source, "-auto-orient", "-resize", f"{side}x{side}>", "-quality", quality, f"webp:{out}")
            if out.stat().st_size <= MOST:
                break
        return "webp"
    _run(convert, source, *upright, "-quality", 92, f"jpeg:{out}")
    if out.stat().st_size > MOST - 70_000:
        _run(convert, source, *upright, "-define", "jpeg:extent=4800KB", f"jpeg:{out}")
    if kind == "png" and (note := _windows(path)) and len(note) < 65_000 and max(struct.unpack(">II", path.read_bytes()[16:24])) <= LONG:
        made = out.read_bytes()
        out.write_bytes(made[:2] + b"\xff\xfe" + struct.pack(">H", len(note) + 2) + note + made[2:])
    return "jpg"


def _gif(path, out):
    """A smaller moving picture: as many pixels as fit."""
    scale = min(.95, (MOST / path.stat().st_size) ** .5)
    for _ in range(6):
        _run("ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "gif", "-i", path, "-filter_complex",
             f"scale=trunc(iw*{scale:.4f}/2)*2:-2:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", "-f", "gif", out)
        size = out.stat().st_size
        if size <= MOST:
            break
        scale *= min(.9, (MOST / size) ** .5 * .97)
    return "gif"
