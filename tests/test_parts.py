"""The pendant's button, pressed while it records: a picture, or the start of another request."""
import array
import asyncio
import math
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "integrations"))
sys.path.insert(0, str(ROOT / "pinelink"))
import pinelink_service as service  # noqa: E402
from pinespeak import archive, parts  # noqa: E402
from pinespeak.store import Store  # noqa: E402

from pinespeak_button_events import ButtonEvents  # noqa: E402


def sound(*pieces):
    """(seconds, loudness) one after the other."""
    out = array.array("h")
    for seconds, loud in pieces:
        out.extend(int(loud * math.sin(n * .3)) for n in range(int(seconds * parts.RATE)))
    return out.tobytes()


def test_the_cut_is_in_the_pause_and_not_in_a_word():
    pcm = sound((4, 8000), (.5, 20), (4, 8000))  # the pause is at 4.0 to 4.5
    assert 4.1 <= parts.quietest(pcm, 5.0) <= 4.4 and 4.1 <= parts.quietest(pcm, 4.3) <= 4.4
    assert len(parts.cuts(pcm, [5.0, 5.2])) == 2  # twice in the same pause
    assert parts.cuts(pcm, []) == [0.0] and parts.cuts(pcm, [0.2, 8.5, 99]) [0] == 0.0
    assert parts.cuts(sound((3, 0)), [2.95])[0] == 0.0


class Pendant:
    is_connected = True
    event_callback = None


def test_a_press_while_it_records_is_told():
    b, d = ButtonEvents(lambda: None), Pendant()
    b.attach(d)
    sid = "20261230203007"
    tell = d.event_callback
    tell({"event": "mark", "session": sid})  # nothing records
    tell({"event": "state", "state": "IDLE"})
    tell({"event": "state", "state": "RECORDING", "session": sid})
    tell({"event": "mark", "session": sid, "mark_count": 1})
    tell({"event": "mark", "session": "20200101000000", "mark_count": 1})  # another one
    tell({"event": "state", "state": "IDLE", "session": sid})
    tell({"event": "mark", "session": sid})
    assert [e["type"] for e in b.events] == ["recording.started", "recording.marked", "recording.stopped"]


SID, RID = "20260101100000", "r1"


@pytest.fixture
def kept(tmp_path):
    store = Store(tmp_path / "db")
    with store.connection() as db:
        cols = {"id": RID, "device_id": "Clip_B1FB", "session_id": SID, "path": "x", "digest": "d", "size": 1, "duration": 9.0,
                "metadata": "{}", "machine_text": "For vidBox a new idea and then for PineSpeak another thing"}
        have = {r[1]: r for r in db.execute("PRAGMA table_info(recordings)")}
        for name, info in have.items():  # whatever else has to be there
            if info[3] and info[4] is None and name not in cols:
                cols[name] = 1
        db.execute(f"INSERT INTO recordings({','.join(cols)}) VALUES({','.join('?' * len(cols))})", list(cols.values()))
        store.archive(db)
    said = ["For vidBox: idea, draw a border.", "And for PineSpeak: make the list longer."]

    async def transcribe(pcm):
        return {"text": said.pop(0)}

    async def get(rid):
        return sound((4, 8000), (.5, 20), (4, 8000))
    p = parts.Parts(store, transcribe, get)
    p.said = said
    return p


ROW = {"id": RID, "session_id": SID, "metadata": {}}


def test_each_part_is_a_request_of_its_own_under_the_conversation(kept):
    kept.switch(True)
    began = time.time() - 20
    kept.began(SID, began)
    kept.marked(SID, began + 4.9)
    with kept.store.connection() as db:
        assert kept.page(db, SID, 1) is None  # not yet
    asyncio.run(kept._begin(ROW, None))
    with kept.store.connection() as db:
        one, two = (archive.get(db, f"capture:{SID}-part{n}") for n in (1, 2))
        whole = archive.get(db, "recording:" + RID)
        assert kept.page(db, SID, 1) == one["id"]
    assert one["parent"] == two["parent"] == whole["id"] and one["day"] == two["day"] == whole["day"]
    assert "vidbox" in map(str.lower, one["projects"]) and "vidbox" not in map(str.lower, two["projects"]) and two["projects"]
    assert one["idea"] and not two["idea"] and whole["spoken_at"] <= one["spoken_at"] < two["spoken_at"]
    assert "vidBox" in whole["text"] and "PineSpeak" in whole["text"]  # the conversation stays whole
    assert asyncio.run(kept.split(ROW)) == []  # once only


@pytest.mark.parametrize("why", ["off", "no press", "a command", "one part silent"])
def test_it_stays_in_one_piece(kept, why):
    kept.switch(why != "off")
    kept.began(SID, 100)
    if why != "no press":
        kept.marked(SID, 104.9)
    if why == "one part silent":
        kept.said[1] = ""
    asyncio.run(kept._begin(ROW, {"id": 1} if why == "a command" else None))
    with kept.store.connection() as db:
        assert not db.execute("SELECT 1 FROM capture_history").fetchone() and kept.page(db, SID, 1) is False


def test_presses_made_away_from_home_count_as_well(kept):
    kept.switch(True)
    assert len(asyncio.run(kept.split({**ROW, "metadata": {"bookmarks.json": [{"offset": 4}]}}))) == 2


def test_a_picture_for_each_press_after_the_words():
    did, ages, began = [], [], time.time()
    pixels = bytes(3 * 2 * 4)

    def ask(asked):
        return {"session": "s1", "ago": time.time() - began, "page": f"part{asked.get('mark')}", "pc": None}
    s = service.Snapshots(True, "paste", ask, lambda name, page, png: did.append(page) or "f", lambda *a: None)
    s.when, s.look, s.pause, s.settle = "press", .02, .05, .01
    s.presses = lambda: {"session": "s1", "ages": [time.time() - at for at in ages]}
    s.borders, s.flash, s.front = (lambda *_: []), (lambda *a: None), (lambda: 7)
    s.grab = lambda: did.append("grab") or (0, 0, 3, 2, pixels)
    s.clip, s.paste = (lambda png: True), (lambda w: did.append("paste") or True)
    ages.append(began - 30)  # of the recording before
    s.hold("pendant", 5)
    time.sleep(.15)
    assert did == []
    ages[:] = [time.time()]
    time.sleep(.15)
    ages.append(time.time())
    time.sleep(.15)
    assert did == ["grab", "grab"]
    s.release("pendant")
    assert s.delivered("s1", "inserted", 7) == "pasted" and did.count("paste") == 2
    end = time.monotonic() + 5
    while s._shots and time.monotonic() < end:
        time.sleep(.02)
    assert sorted(d for d in did if d.startswith("part")) == ["part1", "part2"]
