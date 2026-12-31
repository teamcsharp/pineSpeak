"""The on-screen bubble follows a Nabu dictation on the one PC that receives the words."""
import sys
import time
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pinespeak.api import BASE
from pinespeak.nabu_dictation import ExternalDictationRouter
from pinespeak.store import Store
from tests.test_nabu_dictation import _auth, nabu_app  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))


def test_steps_reach_only_the_active_pc_and_late_ones_are_dropped(tmp_path):
    router = ExternalDictationRouter(Store(tmp_path / "n.sqlite"))
    phase = lambda pc, idle: (router.poll(pc, idle_seconds=idle)["activity"] or {}).get("phase")
    router.poll("desk", idle_seconds=0.1)
    router.note_activity("listening", 100)
    assert phase("desk", 0.1) == "listening" and phase("couch", 50) is None
    first = router.activity["seq"]
    router.note_activity("transcribing", 100)
    assert router.activity["seq"] > first and phase("desk", 0.1) == "transcribing"
    router.ingest("Hello there.")
    assert router.note_activity("transcribing", 100)["accepted"] is False  # arrived after the words
    assert router.step()["step"] == "inserted"  # no longer "transcribing" for ever
    assert router.note_activity("listening", 101)["accepted"] is True
    assert router.step()["step"] == "listening"
    router.note_activity("transcribing", 101)
    router.activity["at"] -= 80
    assert router.step()["step"] == "failed"  # no words came


def test_a_pause_counts_down_and_the_next_words_end_it(tmp_path):
    router = ExternalDictationRouter(Store(tmp_path / "p.sqlite"))
    router.note_activity("listening", 100)
    seq, now = router.activity["seq"], time.time()
    router.expect_music(2.0)
    assert router.note_activity("pause", 100, quiet=.6, silence=2.5, at=now)["music"] == 2.0
    step = router.step()
    assert step["step"] == "pause" and .6 <= step["quiet"] < .8 and 1.7 < step["left"] <= 1.9 and step["takes"] == 2
    assert router.activity["seq"] == seq and router.activity["phase"] == "listening"  # the bubble and the muting go on
    router.note_activity("listening", 100, at=now + .3)
    assert router.step()["step"] == "listening"
    assert not router.note_activity("pause", 100, quiet=.6, at=now + .2)["accepted"]  # overtaken on the way
    router.note_activity("pause", 100, quiet=.6, at=now + 1)
    router.note_activity("transcribing", 100, ran_out=True)
    step = router.step()
    assert step["step"] == "transcribing" and step["ran_out"] and 0 < step["soon"] <= 1.15 and step["left"] is None
    assert not router.note_activity("pause", 100, quiet=2, at=now + 2)["accepted"]
    router.expect_music(None)
    assert router.note_activity("listening", 101)["music"] is None and not router.step()["ran_out"]


def test_route_needs_write_and_a_known_step(nabu_app):  # noqa: F811
    app, _ = nabu_app
    with TestClient(app) as c:
        url = BASE + "/nabu/activity"
        assert c.post(url, headers=_auth("nabu-reader-tok"), json={"phase": "listening"}).status_code == 403
        assert c.post(url, headers=_auth("nabu-voice-tok"), json={"phase": "dancing"}).status_code == 422
        assert c.post(url, headers=_auth("nabu-voice-tok"), json={"phase": "listening", "turn": 5}).json()["accepted"]


def test_pinelink_publishes_each_step_once():
    service_mod = pytest.importorskip("pinelink_service")
    base = {"ok": True, "nabu_mode": "assistant", "active_pc": True, "items": [], "next_cursor": 0}
    step = lambda seq, phase, age=0.1: {"seq": seq, "phase": phase, "age": age}
    word = {"id": 1, "capture_id": "nabu_1", "session_id": "nabu_1", "text": "Hello there."}
    on = {**base, "nabu_mode": "dictation"}
    replies = [{**on, "activity": step(1, "transcribing", 900)}, base, on, {**on, "activity": step(2, "listening")},
               {**on, "activity": step(2, "listening")}, {**on, "activity": None}, {**on, "activity": step(3, "transcribing")},
               {**on, "activity": step(3, "transcribing"), "items": [word], "next_cursor": 1, "notebook": {"source": "pendant"}, "close_history": True}]
    shown = []

    class Stop:
        done = False
        def is_set(self): return self.done
        def wait(self, _s): return None
    stop = Stop()

    def post(route, body, timeout=0):
        if route != "/dictations/poll":
            return 200, {}
        if not replies:
            stop.done = True
            return 500, {}
        return 200, replies.pop(0)
    me = types.SimpleNamespace(
        _stop=stop, spark=types.SimpleNamespace(configured=True, post=post), effective_client_instance="x",
        capture_mute=types.SimpleNamespace(hold=lambda *a: None, release=lambda *a: None), _ext_dictation_cursor=0, _nabu_activity_seq=None, _seen_ext_ids=set(), nabu_mode="assistant", last_transcript=None,
        events=types.SimpleNamespace(publish=lambda n, d: shown.append(d["phase"] if n == "nabu.activity" else n) if n in ("nabu.activity", "notebook.open", "history.close") else None),
        win32=types.SimpleNamespace(idle_seconds=lambda: 0, can_insert=lambda: True, foreground_info=dict, set_clipboard=lambda t: None,
                                    probe_paste_target=lambda: {"ok": True, "editable": True, "target": "t"},
                                    _helper_request=lambda *a, **k: {"ok": True}))
    cls = next(v for v in vars(service_mod).values() if hasattr(v, "_external_dictation_loop"))
    cls._external_dictation_loop(me)
    assert shown == ["mode_assistant", "mode_dictation", "listening", "transcribing", "notebook.open", "history.close", "inserting", "inserted"]
