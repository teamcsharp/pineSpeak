"""Pictures of documents: small enough, upright, and shown by every browser."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import zlib

import pytest
from fastapi.testclient import TestClient

from pinespeak import board, pictures
from pinespeak.api import BASE, create_app
from test_service import auth, config  # noqa: F401 (config is a fixture)

WRITER = auth("write-test-token")
needs = pytest.mark.skipif(not pictures.tool() or not shutil.which("ffmpeg"), reason="ImageMagick and ffmpeg are on Spark")


def png(wide, high, clear=False, note=None):
    n = 4 if clear else 3
    raw = os.urandom(wide * high * n)
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    lines = b"".join(b"\0" + raw[y * wide * n:(y + 1) * wide * n] for y in range(high))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 6 if clear else 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(lines, 1))
            + (part(b"tEXt", b"PineSpeak windows\0" + json.dumps(note).encode()) if note else b"") + part(b"IEND", b""))


def about(path):
    return subprocess.run([pictures.tool(), "identify", str(path)] if pictures.tool().endswith("magick.exe") else ["identify", "-format", "%m %w %h %[EXIF:Orientation]|", str(path)],
                          capture_output=True, text=True, check=True).stdout


def test_what_a_file_really_is(tmp_path):
    for head, kind in ((b"\xff\xd8\xff\xe0", "jpeg"), (b"GIF89a", "gif"), (b"\0\0\0\x18ftypheic\0\0\0\0mif1heic", "heic"), (b"\0\0\0\x18ftypavif\0\0\0\0mif1", "avif"),
                       (b"\0\0\0\x18ftypisom\0\0\0\0mp42", None), (b"<svg>", None), (b"", None), (b"RIFF\0\0\0\0WEBPVP8X\x0a\0\0\0\x02", None)):
        (tmp_path / "a").write_bytes(head)
        assert pictures.format_of(tmp_path / "a") == kind, head


def test_a_small_picture_is_left_alone(tmp_path):
    data = png(40, 30)
    (tmp_path / "a").write_bytes(data)
    assert pictures.fit(tmp_path / "a", "a.png") == "a.png" and (tmp_path / "a").read_bytes() == data


@needs
def test_large_pictures_become_small_ones(tmp_path):
    at = tmp_path / "a"
    at.write_bytes(png(2600, 1400, note=[[0, 0, 5, 5, 15]]))
    assert at.stat().st_size > 10_000_000
    assert pictures.fit(at, "Screen shot.png") == "Screen shot.jpg" and at.stat().st_size <= pictures.MOST
    assert about(at).startswith("JPEG 2600 1400") and b"PineSpeak windows\0[[0, 0, 5, 5, 15]]" in at.read_bytes()[:200]
    at.write_bytes(png(1700, 1100, clear=True))
    assert pictures.fit(at, "logo.png") == "logo.webp" and at.stat().st_size <= pictures.MOST and about(at).startswith("WEBP")
    assert not (tmp_path / "a.fit").exists()


@needs
def test_a_photo_stands_upright(tmp_path):
    subprocess.run([pictures.tool(), "-size", "3600x2400", "xc:gray", "+noise", "Random", "-quality", "97", f"jpeg:{tmp_path / 'a'}"], check=True)
    turned = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"  # held upright, as a phone writes it
    data = (tmp_path / "a").read_bytes()
    (tmp_path / "a").write_bytes(data[:2] + b"\xff\xe1" + struct.pack(">H", len(turned) + 2) + turned + data[2:])
    assert (tmp_path / "a").stat().st_size > pictures.MOST
    assert pictures.fit(tmp_path / "a", "IMG_1.JPG") == "IMG_1.JPG"
    assert about(tmp_path / "a").startswith("JPEG 2400 3600") and not about(tmp_path / "a").endswith("6|") and (tmp_path / "a").stat().st_size <= pictures.MOST


@needs
def test_a_moving_picture_keeps_moving(tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "nullsrc=s=1000x700:r=10:d=2,geq=random(1)*255:128:128", "-f", "gif", str(tmp_path / "a")], check=True)
    assert (tmp_path / "a").stat().st_size > pictures.MOST
    assert pictures.fit(tmp_path / "a", "a.gif") == "a.gif" and (tmp_path / "a").stat().st_size <= pictures.MOST
    assert about(tmp_path / "a").count("|") == 20


def test_what_cannot_be_read_is_kept_as_it_came(tmp_path):
    data = b"\xff\xd8\xff" + os.urandom(6_000_000)
    (tmp_path / "a").write_bytes(data)
    assert pictures.fit(tmp_path / "a", "a.jpg") == "a.jpg" and (tmp_path / "a").read_bytes() == data


def test_only_documents_are_fitted(config, monkeypatch):
    def fit(path, name):
        path.write_bytes(b"small")
        return "a.jpg"
    monkeypatch.setattr(pictures, "fit", fit)
    with TestClient(create_app(config, start_worker=False, mount_mcp=False)) as web:
        put = lambda data=b"large", **q: web.post(BASE + "/notebook/board", params={"name": "a.png", **q}, content=data, headers=WRITER).json()
        shared = put()
        assert shared["files"][0]["name"] == "a.png" and shared["files"][0]["size"] == 5  # handed on as it is
        sizes = lambda page: {f["name"]: f["size"] for f in page["files"]}
        assert sizes(put(b"larger", page=shared["id"])) == {"a.png": 5, "a (2).png": 6}
        assert "a.jpg" in sizes(put(page=shared["id"], fit="true"))
        note = web.post(BASE + "/notebook/pages", json={"title": "A page", "page": "<p>x</p>"}, headers=WRITER).json()
        got = put(b"larger", page=note["id"])["files"][0]
        assert got["name"] == "a.jpg" and got["size"] == 5
        assert web.get(f"{BASE}/notebook/files/{got['id']}", headers=WRITER).content == b"small"
        with web.app.state.store.connection() as db:
            assert board.get(db, got["id"])["sha256"] == hashlib.sha256(b"small").hexdigest()
        assert set(sizes(put(page=note["id"], name="a.mp4"))) == {"a.jpg", "a.mp4"}
