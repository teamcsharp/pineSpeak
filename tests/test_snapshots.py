"""A picture of the screen goes with the words it was taken for, and nowhere else."""
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))
import pinelink_service as service  # noqa: E402

PIXELS = bytes([1, 2, 3, 0, 4, 5, 6, 0, 7, 8, 9, 0] * 2)  # blue, green, red, unused; 3 x 2


def until(true, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def make():
    def build(then="paste", on=True, pc=None, allowed=lambda s: True):
        spark = {"page": None, "pc": pc, "began": time.time(), "asked": []}

        def ask(asked):
            spark["asked"].append(asked)
            ago = time.time() - spark["began"]
            if "ago" in asked and abs(asked["ago"] - ago) > 8:
                return {}
            return {"session": "s1", "ago": ago, "page": spark["page"], "pc": spark["pc"]}

        s = service.Snapshots(on, then, ask, lambda name, page, png: s.did.append(("kept", page, name[-4:])) or "file1",
                              lambda page, file: s.did.append(("open", page, file)), allowed)
        s.did, s.spark, s.window = [], spark, 77
        s.pause, s.settle = 0.05, 0.02
        s.borders = lambda *_: []
        s.grab = lambda: s.did.append("grab") or (0, 0, 3, 2, PIXELS)
        s.flash = lambda *at: s.did.append("flash")
        s.clip = lambda png: s.did.append("clipboard") or True
        s.paste = lambda window: s.did.append(("paste", window)) or True
        s.front = lambda: s.window
        return s
    return build


def test_the_picture_is_whole_and_reads_back_from_the_clipboard():
    png = service.screen_png(3, 2, PIXELS)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (3, 2)
    size = struct.unpack(">I", png[33:37])[0]
    assert zlib.decompress(png[41:41 + size]) == (b"\0" + bytes([3, 2, 1, 6, 5, 4, 9, 8, 7])) * 2
    dib = service.png_as_dib(png)
    assert struct.unpack("<IiiHH", dib[:16]) == (40, 3, 2, 1, 24)
    assert dib[40:] == (bytes(range(1, 10)) + b"\0" * 3) * 2


def test_words_first_then_the_picture_then_the_page(make):
    s = make()
    s.hold("pinebox", 6)
    s.hold("clip", 6)  # another program tells of the same recording
    s.hold("pinebox", 6)
    assert until(lambda: "flash" in s.did) and s.did.count("grab") == 1 and s.did.index("grab") < s.did.index("flash")
    s.release("pinebox")
    s.release("clip")
    assert s.delivered("s1", "inserted", 77) == "pasted"
    assert s.did[2:] == ["clipboard", ("paste", 77)]
    s.spark["page"] = "recording:1"
    assert until(lambda: ("kept", "recording:1", ".png") in s.did) and until(lambda: not s._shots)
    assert s.delivered("s1", "inserted", 77) == "none"  # once only


def test_another_window_in_front_gets_nothing(make):
    s = make()
    s.hold("pinebox", 6)
    s.window = 5
    assert s.delivered("s1", "inserted", 77) == "kept" and "clipboard" not in s.did


def test_words_that_only_reached_the_clipboard_stay_on_it(make):
    for then in ("paste", "copy"):
        s = make(then)
        s.hold("pinebox", 6)
        assert s.delivered("s1", "clipboard", 77) == "kept" and "clipboard" not in s.did


def test_copy_only_fills_the_clipboard(make):
    s = make("copy")
    s.hold("nabu", 3)
    assert s.delivered("s1", "nabu_inserted", 77) == "copied" and ("paste", 77) not in s.did


def test_keep_and_draw_leave_the_clipboard_alone(make):
    for then in ("keep", "draw"):
        s = make(then)
        s.hold("pinebox", 6)
        s.release("pinebox")
        assert s.delivered("s1", "inserted", 77) == "kept"
        s.spark["page"] = "note:9"
        assert until(lambda: ("kept", "note:9", ".png") in s.did) and until(lambda: not s._shots)
        assert "clipboard" not in s.did and (("open", "note:9", "file1") in s.did) == (then == "draw")


def test_words_of_another_recording_or_computer_do_not_take_it(make):
    s = make(pc="PineBox@some-other-pc")
    s.hold("pinebox", 6)
    s.spark["began"] -= 60
    assert s.delivered("old", "inserted", 77) == "none"
    s.spark.update(began=time.time(), page="recording:1")
    s.release("pinebox")
    assert until(lambda: not s._shots) and not [d for d in s.did if d[0] == "kept"]


def test_off_takes_none_and_a_question_to_nabu_neither(make):
    s = make(on=False)
    s.hold("pinebox", 6)
    asked = make(allowed=lambda source: source != "nabu")
    asked.hold("nabu", 3)
    time.sleep(0.1)
    assert s.did == asked.did == []


def test_nothing_said_means_nothing_kept(make):
    s = make()
    s.PATIENCE = 0.3
    s.hold("pinebox", 6)
    s.release("pinebox")
    assert until(lambda: not s._shots) and not [d for d in s.did if d[0] == "kept"]


def test_a_screen_that_cannot_be_read_does_not_stop_the_words(make):
    s = make()
    s.grab = lambda: (_ for _ in ()).throw(OSError("locked"))
    s.hold("pinebox", 6)
    assert until(lambda: not s._shots) and s.delivered("s1", "inserted", 77) == "none"
    assert threading.active_count() < 50


def test_a_picture_carries_where_windows_were_and_still_fits_the_clipboard():
    plain, marked = service.screen_png(3, 2, PIXELS), service.screen_png(3, 2, PIXELS, [[0, 0, 2, 2, 15]])
    assert b"tEXtPineSpeak windows\0[[0, 0, 2, 2, 15]]" in marked and b"tEXt" not in plain
    assert service.png_as_dib(marked) == service.png_as_dib(plain)


def test_a_locked_capture_stays_with_its_window(make, monkeypatch):
    one = lambda hwnd, path, w, title="t": {"hwnd": hwnd, "path": path, "title": title, "left": 0, "top": 0, "width": w, "height": 100}
    monkeypatch.setattr(service, "minimized", lambda hwnd, path: hwnd == 9)
    area = {"kind": "window", "hwnd": 1, "path": "C:\\b.exe", "title": "t"}
    here = [one(5, "C:\\a.exe", 900), one(1, "c:\\B.exe", 200), one(2, "C:\\b.exe", 800, "other")]
    assert service.find_window(area, here)["hwnd"] == 1
    assert service.find_window({**area, "hwnd": 7}, here)["hwnd"] == 1  # closed and opened again: the one with its title
    assert service.find_window({**area, "hwnd": 7, "title": "x"}, here)["hwnd"] == 2  # or the largest of that program
    assert service.find_window({**area, "hwnd": 9}, here) is None  # minimized: nothing else instead
    assert service.find_window(area, here[:1]) is None
    monkeypatch.setattr(service, "open_windows", lambda: here[:1])
    s = service.Snapshots(True, "keep", None, None, None)
    s.area = area
    with pytest.raises(OSError):
        s._grab()
    assert s.locked()["lost"] is True


def test_sides_behind_other_windows_are_known():
    a, b = ({"left": 0, "top": 0, "width": 100, "height": 100}, {"left": 50, "top": 10, "width": 100, "height": 50})
    service.visible_sides([a, b])
    assert a["sides"] == [True] * 4 and b["sides"] == [False, True, True, True]
