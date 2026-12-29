"""Icons people give their own tags: a square cut from a picture, GIF or video, kept small and animated."""
import re
import subprocess
import tempfile
from pathlib import Path

MAX_FILE = 60_000_000
SIDE, SECONDS = 96, 6
# How ffmpeg must read each kind. Naming the format keeps it from following playlists or other files.
_READ = {"gif": "gif", "mp4": "mov", "webm": "matroska", "png": "png_pipe", "jpg": "jpeg_pipe", "webp": "webp_pipe"}
MIME = {"gif": "image/gif", "mp4": "video/mp4", "webm": "video/webm", "png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def kind(head):
    if head[:4] == b"GIF8":
        return "gif"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:3] == b"\xff\xd8\xff":
        return "jpg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    raise ValueError("Use a picture, GIF, MP4 or WebM")


def product_id(name):
    """Tags that differ only in spacing, case or punctuation are the same product."""
    return re.sub(r"[\W_]+", "", name.lower())[:40]


def words(name):
    """A pattern for the name as speech engines write it, valid in both Python and JavaScript."""
    return r"[\s&'./-]{0,3}".join(re.findall(r"[^\W_]+", name.lower())) + "(?:s|es)?"


def make(source, x, y, size, start=0.0, ffmpeg="ffmpeg"):
    """Cut the icon. x, y and size are parts of the square that the whole picture fits in, centred."""
    source = Path(source)
    with source.open("rb") as file:
        what = kind(file.read(16))
    moving = what in ("gif", "mp4", "webm")
    square = ("format=rgba,pad='max(iw,ih)':'max(iw,ih)':(ow-iw)/2:(oh-ih)/2:color=black@0,"
              f"crop='max(2,iw*{size:.5f})':'max(2,ih*{size:.5f})':'iw*{x:.5f}':'ih*{y:.5f}',scale={SIDE}:{SIDE}:flags=lanczos,format=yuva420p")
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "icon.webp"
        for fps, quality in ((15, 70), (10, 45), (6, 30)):
            command = [ffmpeg, "-v", "error", "-nostdin", "-y", "-threads", "4", "-protocol_whitelist", "file,pipe", "-f", _READ[what]]
            if moving and start > 0:
                command += ["-ss", f"{start:.2f}"]
            command += ["-i", str(source), "-map", "0:v:0", "-an", "-sn", "-dn"]
            command += ["-t", str(SECONDS)] if moving else ["-frames:v", "1"]
            command += ["-vf", (f"fps={fps}," if moving else "") + square, "-c:v", "libwebp_anim" if moving else "libwebp",
                        "-q:v", str(quality), "-loop", "0", str(out)]
            try:
                done = subprocess.run(command, capture_output=True, timeout=60)
            except FileNotFoundError:
                raise RuntimeError("Spark's video tools (ffmpeg) are missing")
            except subprocess.TimeoutExpired:
                raise ValueError("That file takes too long to read. Try a shorter one.")
            if done.returncode or not out.is_file() or not out.stat().st_size:
                raise ValueError("That file could not be read. Try a GIF, MP4, PNG or JPEG.")
            if out.stat().st_size <= 600_000:
                break
        return out.read_bytes()
