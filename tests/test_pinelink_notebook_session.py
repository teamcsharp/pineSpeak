"""Explicit tray/install linking selects this PC; passive updates never do."""
import http.client
import json
import threading
import time
import types
from http.server import ThreadingHTTPServer

import pytest

from pinelink import pinelink_service as link


@pytest.fixture
def pc(tmp_path, monkeypatch):
    monkeypatch.setattr(link, "pinelink_data_dir", lambda: tmp_path)
    (tmp_path / "config.json").write_text(json.dumps({"backup_dir": "keep", "standalone_live_link": False}))
    me = link.PineLinkService.__new__(link.PineLinkService)
    me.config = {}
    me.client_instance = "this-computer-123456"
    me.pinebox_client_instance = None
    me._state_lock = threading.Lock()
    me._notebook_session_lock = threading.Lock()
    me._notebook_ready = me._nabu_here = False
    me._active_pc_checked_at = 0.0
    me.last_claim_at = me.transferred_away_at = 50.0
    me.standalone_enabled = False
    me.calls, me.shown = [], []

    def get(route, **kwargs):
        me.calls.append(("GET", route))
        return 200, {"books": []}

    def post(route, body, **kwargs):
        me.calls.append(("POST", route, body))
        return 200, {"claimed": True, "pendant": {"connected": True}, "nabu": {"ready": True}}

    me.spark = types.SimpleNamespace(is_direct_pinespeak=True, get=get, post=post)
    me.events = types.SimpleNamespace(publish=lambda name, body: me.shown.append((name, body)))
    me.pair_once = lambda: pytest.fail("A working direct link needs no new sign-in")
    return me


def test_link_selects_this_pc_initializes_session_and_preserves_settings(pc, tmp_path):
    status, reply = pc.start_notebook_session(open_window=True)
    assert status == 200 and reply["ready"] and reply["active_pc"] and reply["linked"]
    assert reply["client_instance"] == pc.client_instance and reply["url"] == "/notebook"
    assert pc.calls == [("GET", "/notebook/kinds"), ("POST", "/button-link/here", {"client_instance": pc.client_instance})]
    assert [name for name, _ in pc.shown] == ["notebook.session", "notebook.open"]
    assert pc.standalone_enabled and pc.last_claim_at == pc.transferred_away_at == 0
    assert json.loads((tmp_path / "config.json").read_text()) == {"backup_dir": "keep", "standalone_live_link": True}
    assert "token" not in json.dumps(reply) and "api_key" not in json.dumps(reply)


def test_status_never_pairs_claims_or_opens_and_active_status_expires(pc):
    assert not pc.notebook_session_status()["active_pc"] and pc.calls == [] and pc.shown == []
    pc._nabu_here, pc._active_pc_checked_at = True, time.monotonic() - 11
    assert not pc.notebook_session_status()["active_pc"]
    pc._active_pc_checked_at = time.monotonic()
    assert pc.notebook_session_status()["active_pc"]


def test_tray_initialization_does_not_emit_another_open_event(pc):
    assert pc.start_notebook_session()[0] == 200
    assert [name for name, _ in pc.shown] == ["notebook.session"]


def test_fresh_install_pairs_before_claiming_and_never_opens_on_refusal(pc):
    pc.spark.is_direct_pinespeak = False
    pc.pair_once = lambda: False
    status, reply = pc.start_notebook_session(True)
    assert status == 503 and "Sign in to Pine Box" in reply["detail"]
    assert not pc.calls and not pc.shown
    def pair():
        pc.spark.is_direct_pinespeak = True
        return True
    pc.pair_once = pair
    assert pc.start_notebook_session(True)[0] == 200


def test_rejected_credentials_or_device_claim_do_not_start_a_session(pc):
    pc.spark.get = lambda *a, **k: (401, {"detail": "expired"})
    pc.pair_once = lambda: False
    assert pc.start_notebook_session(True)[0] == 503
    assert not pc.shown and not pc.standalone_enabled
    pc.spark.get = lambda *a, **k: (200, {})
    pc.spark.post = lambda *a, **k: (403, {"detail": "no device scope"})
    assert pc.start_notebook_session(True)[0] == 503
    assert not pc.shown and not pc.standalone_enabled


def test_pairing_route_works_before_direct_link_but_rejects_other_websites(pc):
    pc.spark.is_direct_pinespeak = False
    calls = []
    pc.start_notebook_session = lambda opened: (200, calls.append(opened) or {"ok": True})
    server = ThreadingHTTPServer(("127.0.0.1", 0), link.make_handler(pc))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def ask(method="POST", **headers):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        connection.request(method, "/notebook/api/local/session", b'{"open":true}' if method == "POST" else None, headers)
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result
    try:
        assert ask("GET")[1]["linked"] is False and not calls
        assert ask(Origin="https://example.com")[0] == 403 and not calls
        assert ask(Host="example.com")[0] == 403 and not calls
        assert ask(**{"Sec-Fetch-Site": "cross-site"})[0] == 403 and not calls
        assert ask()[0] == 200 and calls == [True]
    finally:
        server.shutdown()
        server.server_close()


def test_raw_gesture_observer_does_not_open_on_another_recently_used_pc(pc):
    class Stop:
        done = False
        def is_set(self):
            return self.done
        def wait(self, seconds):
            if seconds == 0.5:
                self.done = True
    pc._stop = Stop()
    pc.spark.configured = True
    pc._overlay_clients = 1
    pc._gesture_cursor = 123
    pc._nabu_here = False
    pc.pinebox_heartbeat_at = time.time()
    pc.win32 = types.SimpleNamespace(idle_seconds=lambda: 0)
    pc._gesture_watch_loop()
    assert pc._gesture_cursor is None and pc.calls == [] and pc.shown == []
