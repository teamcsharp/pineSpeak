import ctypes
import os
import struct
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))
import pinelink_service as pinelink  # noqa: E402


@pytest.mark.skipif(os.name != "nt", reason="Windows keeps copied files its own way")
def test_copied_files_are_read_with_every_letter():
    paths = ["C:\\Music\\Ünïcode 音.mp3", "D:\\a folder", "\\\\nas\\share\\film.mkv"]
    data = struct.pack("<IiiII", 20, 0, 0, 0, 1) + ("\0".join(paths) + "\0\0").encode("utf-16-le")
    k32 = ctypes.WinDLL("kernel32")
    k32.GlobalAlloc.argtypes, k32.GlobalAlloc.restype = [ctypes.c_uint, ctypes.c_size_t], ctypes.c_void_p
    k32.GlobalLock.argtypes, k32.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
    k32.GlobalUnlock.argtypes = k32.GlobalFree.argtypes = [ctypes.c_void_p]
    drop = k32.GlobalAlloc(2, len(data))
    ctypes.memmove(k32.GlobalLock(drop), data, len(data))
    k32.GlobalUnlock(drop)
    try:
        assert pinelink.names_in(drop) == paths and pinelink.names_in(None) == []
    finally:
        k32.GlobalFree(drop)


@pytest.mark.parametrize("paths, name", [([], ""), (["C:\\a\\song.mp3"], "song.mp3"), (["C:\\a", "C:\\b"], "2 items")])
def test_copied_files_go_into_pineshare(monkeypatch, paths, name):
    sent = []
    monkeypatch.setattr(pinelink, "copied_files", lambda: paths)
    me = types.SimpleNamespace(sender=types.SimpleNamespace(paths=sent.append))
    if os.name != "nt" and paths:
        pytest.skip("Windows paths")
    assert pinelink.PineLinkService.share_copied(me) == {"name": name} and sent == ([paths] if paths else [])
