"""A fresh PineLink gets its direct key with the sign-in Pine Box already has, and nobody else does."""
import json
import sys
import types
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from pinespeak import api
from pinespeak.config import Config

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))
import pinelink_service as service  # noqa: E402

PAIR = api.BASE + "/pinelink/pair"
GOOD = {"Authorization": "Bearer pine-box-signin"}


@pytest.fixture
def spark(tmp_path, monkeypatch):
    roots = [tmp_path / n for n in ("data", "audio", "legacy")]
    for root in roots:
        root.mkdir()
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({"pinelink": {"token": "direct-key-123", "scopes": ["read", "write", "device"]}}))
    asked, state = [], {"up": True}

    def pinebox(request):
        asked.append(request.headers.get("authorization"))
        if not state["up"]:
            raise httpx.ConnectError("down")
        return httpx.Response(200 if asked[-1] == GOOD["Authorization"] else 401)
    real = httpx.AsyncClient

    def client(*args, **kwargs):
        if kwargs.get("base_url") == "http://pinebox.test":
            kwargs["transport"] = httpx.MockTransport(pinebox)
        return real(*args, **kwargs)
    monkeypatch.setattr(api.httpx, "AsyncClient", client)
    cfg = Config(*roots, clients, scheduler=False, pinebox_url="http://pinebox.test")
    return types.SimpleNamespace(app=api.create_app(cfg, start_worker=False, mount_mcp=False), asked=asked, state=state)


def test_only_a_pine_box_signin_gets_the_key(spark):
    with TestClient(spark.app) as http:
        assert http.post(PAIR).status_code == 401
        assert http.post(PAIR, headers={"Authorization": "Bearer x"}).status_code == 401
        assert http.post(PAIR, headers={"Authorization": "Basic pine-box-signin"}).status_code == 401
        assert spark.asked == []  # malformed ones never reach Pine Box
        wrong = http.post(PAIR, headers={"Authorization": "Bearer guess-guess"})
        assert wrong.status_code == 401 and "direct-key" not in wrong.text
        assert http.post(PAIR, headers={**GOOD, "Origin": "http://evil.test"}).status_code == 403
        reply = http.post(PAIR, headers=GOOD)
        assert reply.json() == {"pinespeak_token": "direct-key-123"} and reply.headers["cache-control"] == "no-store"
        assert http.get(api.BASE + "/nabu/status").status_code == 401  # nothing else opened up
        key = {"Authorization": "Bearer " + reply.json()["pinespeak_token"]}
        body = {"client_instance": "nuc-0123456789abcdef", "idle_seconds": 0}
        assert http.post(api.BASE + "/dictations/poll", json=body, headers=key).status_code == 200


def test_guessing_is_slowed_and_an_unreachable_pine_box_is_not_a_yes(spark):
    with TestClient(spark.app) as http:
        spark.state["up"] = False
        assert http.post(PAIR, headers=GOOD).status_code == 503
        spark.state["up"] = True
        codes = [http.post(PAIR, headers={"Authorization": f"Bearer guess-{n:04d}"}).status_code for n in range(12)]
        assert codes == [401] * 10 + [429] * 2


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_appdata_dir", lambda: tmp_path)
    monkeypatch.delenv("PINELINK_DATA_DIR", raising=False)
    (tmp_path / "pinebox-desktop").mkdir()
    (tmp_path / "PineLink").mkdir()
    (tmp_path / "pinebox-desktop/pinebox-desktop.json").write_text(
        json.dumps({"baseUrl": "http://127.0.0.1:8096", "apiKey": "pine-box-signin"}))
    return tmp_path


def fresh(cfg):
    me = types.SimpleNamespace(config=cfg, spark=service.SparkClient(cfg["spark_url"], cfg["api_key"], cfg["api_prefix"]))
    me.pair_once = lambda: service.PineLinkService.pair_once(me)
    return me


def test_pinelink_switches_to_the_direct_key_and_keeps_its_other_settings(desk, monkeypatch):
    (desk / "PineLink/config.json").write_text(json.dumps({"auto_walkup_rtc": False, "backup_dir": "X:/keep"}))
    cfg = service.load_config()
    assert cfg["api_prefix"] == "/api/pinespeak" and cfg["api_key"] == "pine-box-signin"
    sent = []

    def post(self, route, body=None, timeout=0):
        sent.append((self.base_url, self.prefix + route, self.api_key))
        return 200, {"pinespeak_token": "direct-key-123"}
    monkeypatch.setattr(service.SparkClient, "post", post)
    me = fresh(cfg)
    assert me.pair_once() is True
    assert sent == [("http://127.0.0.1:8179", PAIR, "pine-box-signin")]
    assert (me.spark.base_url, me.spark.prefix, me.spark.api_key) == ("http://127.0.0.1:8179", "/api/v1/pinespeak", "direct-key-123")
    saved = json.loads((desk / "PineLink/config.json").read_text())
    assert saved["backup_dir"] == "X:/keep" and saved["pinespeak_token"] == "direct-key-123"
    again = service.load_config()
    assert again["api_key"] == "direct-key-123" and again["api_prefix"] == "/api/v1/pinespeak"


@pytest.mark.parametrize("reply", [(401, {"detail": "no"}), (200, {}), (200, {"pinespeak_token": 5}), (503, {})])
def test_a_refused_pairing_changes_nothing(desk, monkeypatch, reply):
    monkeypatch.setattr(service.SparkClient, "post", lambda self, *a, **k: reply)
    me = fresh(service.load_config())
    assert me.pair_once() is False
    assert me.spark.api_key == "pine-box-signin" and not (desk / "PineLink/config.json").exists()


def test_a_signed_out_pine_box_sends_nothing(desk, monkeypatch):
    (desk / "pinebox-desktop/pinebox-desktop.json").write_text(json.dumps({"baseUrl": "http://127.0.0.1:8096", "apiKey": ""}))
    monkeypatch.setattr(service.SparkClient, "post", lambda *a, **k: pytest.fail("nothing to send"))
    assert fresh(service.load_config()).pair_once() is False
