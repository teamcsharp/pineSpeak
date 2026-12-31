"""PineNote for the other devices in the house: let in once with a code, remembered, and shut out again."""
import asyncio
import json
import time

import httpx
import pytest

from pinespeak.api import create_app
from pinespeak.qr import matrix
from pinespeak.share import Share
from test_service import auth, config  # noqa: F401 (config is a fixture)

BASE = "/api/v1/pinespeak/notebook"


@pytest.fixture
def app(config):  # noqa: F811
    app = create_app(config, start_worker=False, mount_mcp=False)
    app.state.share.port, app.state.share.announce, app.state.share.address = 0, False, "127.0.0.1"
    return app


def test_a_device_is_let_in_with_the_code_and_shut_out_again(app, config):  # noqa: F811
    async def go():
        share = app.state.share
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://computer:8179", headers=auth("write-test-token")) as computer:
            assert (await computer.get(BASE + "/share")).json()["on"] is True  # unless somebody switched it off
            assert (await computer.post(BASE + "/share/code", json={})).status_code == 409
            assert (await computer.post(BASE + "/share", json={"on": True})).json()["open"] is True
            await asyncio.sleep(0.2)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{share.port_now}") as phone:
                page = await phone.get("/")
                assert 'name="notebook-api"' in page.text and (await phone.get(BASE + "/share")).status_code == 401
                assert (await phone.get(BASE + "/share/join")).json() == {"known": False}
                shown = (await computer.post(BASE + "/share/code", json={})).json()
                assert len(shown["code"]) == 6 and shown["link"].startswith("http://pine.local/#join=") and len(shown["dots"]) >= 25
                assert (await phone.post(BASE + "/share/join", json={"code": "nothing"})).status_code == 403
                assert (await phone.post(BASE + "/share/join", json={"code": shown["code"]}, headers={"Origin": "http://elsewhere"})).status_code == 403
                spaced = shown["code"][:3] + " " + shown["code"][3:]
                joined = await phone.post(BASE + "/share/join", json={"code": spaced, "name": "iPad"})
                assert joined.status_code == 200 and "HttpOnly" in joined.headers["set-cookie"] and "SameSite=strict" in joined.headers["set-cookie"]
                assert (await phone.get(BASE + "/share/join")).json() == {"known": True}
                mine = (await phone.get(BASE + "/share")).json()
                assert mine["mine"] == mine["devices"][0]["id"] and mine["devices"][0]["name"] == "iPad"
                assert (await phone.post(BASE + "/share/join", json={"code": shown["code"]})).status_code == 403  # used once
                assert (await phone.get("/mcp")).status_code == 401
                # It may use PineNote, not let others in or switch it off.
                assert (await phone.post(BASE + "/share", json={"on": False})).status_code == 403
                assert (await phone.post(BASE + "/share/code", json={})).status_code == 403
                assert (await phone.post(BASE + "/share", json={"on": False}, headers={"Origin": "http://elsewhere"})).status_code == 403
                kept = (config.data_dir / "share.json").read_text()
                assert phone.cookies["pinenote"].split(".", 1)[1] not in kept
                did = mine["mine"]
                assert (await computer.post(f"{BASE}/share/devices/{did}/remove", json={})).json()["devices"] == []
                assert (await phone.get(BASE + "/share")).status_code == 401
            assert (await computer.post(BASE + "/share", json={"on": False})).json()["open"] is False
            with pytest.raises(httpx.ConnectError):
                await httpx.AsyncClient().get(f"http://127.0.0.1:{share.port_now}/")
    asyncio.run(go())


def test_a_device_asks_and_is_let_in_only_when_somebody_allows_it(config):  # noqa: F811
    app = create_app(config, start_worker=False, mount_mcp=False)
    share = app.state.share
    share.port, share.announce, share.address, share.kept["on"] = 0, False, "127.0.0.1", True

    async def go():
        await share.start()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://spark", headers=auth("write-test-token")) as computer:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{share.port_now}") as phone:
                news = lambda: computer.get("/api/v1/pinespeak/notebook/news", params={"asks": "none"})
                asked = (await phone.post(BASE + "/share/ask", json={"name": "iPhone"})).json()
                got = (await news()).json()
                assert [(a["name"], a["number"]) for a in got["asks"]] == [("iPhone", asked["number"])] and "secret" not in str(got["asks"])
                assert (await phone.post(BASE + "/share/asked", json={"secret": asked["secret"]})).json() == {"ok": False, "state": "waiting"}
                aid = got["asks"][0]["id"]
                assert (await phone.post(f"{BASE}/share/asks/{aid}", json={"allow": True})).status_code == 401  # not by itself
                assert (await phone.post(BASE + "/share/ask", json={}, headers={"Origin": "http://elsewhere"})).status_code == 403
                assert (await computer.post(f"{BASE}/share/asks/{aid}", json={"allow": True})).json() == {"asks": []}
                assert (await phone.post(BASE + "/share/asked", json={"secret": "x" * 30})).json()["state"] == "over" and not share.kept["devices"]
                let = await phone.post(BASE + "/share/asked", json={"secret": asked["secret"]})
                assert let.json() == {"ok": True} and "HttpOnly" in let.headers["set-cookie"]
                assert (await phone.get(BASE + "/share")).json()["devices"][0]["name"] == "iPhone"
                assert (await phone.post(BASE + "/share/asked", json={"secret": asked["secret"]})).json()["state"] == "over"  # the key goes once
                assert (await phone.post(f"{BASE}/share/asks/{aid}", json={"allow": True})).status_code == 403  # nor for others
                assert (await phone.get(BASE + "/news", params={"asks": "none"})).json()["asks"] == []
        await share.close()
    asyncio.run(go())


def test_who_may_ask_and_how_often(tmp_path, monkeypatch):
    share = Share(tmp_path, "127.0.0.1", 0, announce=False)
    monkeypatch.setattr(Share, "open", property(lambda s: s.kept["on"]))
    for where in ("8.8.8.8", "", "nonsense"):
        with pytest.raises(ValueError):
            share.ask("x", where)
    share.ask("Mac", "10.0.0.5")
    again = share.ask("Mac", "10.0.0.5")
    assert len(share.asking()) == 1  # the page was loaded again
    assert share.asked(again["secret"], "10.0.0.6")[0] == "over"  # only where it was asked from
    share.answer(share.asking()[0]["id"], False)
    assert share.asked(again["secret"], "10.0.0.5")[0] == "turned" and not share.kept["devices"]
    with pytest.raises(ValueError):
        share.ask("Mac", "10.0.0.5")
    for n in range(6):
        share.ask("x", f"10.0.1.{n}")
    with pytest.raises(ValueError):
        share.ask("x", "10.0.1.9")
    share.new_code()
    share.join(share.code["typed"], "x", "10.0.1.0")
    assert len(share.asking()) == 5  # in with the digits: it no longer asks
    for a in share.asks.values():
        a["heard"] -= 60
    assert share.asking() == []  # gone away


def test_codes_run_out_and_cannot_be_guessed(tmp_path):
    share = Share(tmp_path, "127.0.0.1", 0, announce=False)
    share.kept["on"] = True
    good = {"typed": "123456", "scanned": "abcdefghijkl", "until": time.time() + 60, "wrong": 0}
    share.code = dict(good, until=time.time() - 1)
    with pytest.raises(ValueError):
        share.join("123456", "")
    share.tries.clear()
    share.code = dict(good)
    for n in range(5):
        with pytest.raises(ValueError):
            share.join(f"00000{n}", "")
    with pytest.raises(ValueError):  # five wrong ones, and the code itself is gone
        share.join("123456", "")
    share.tries[:] = [time.time()] * 10
    share.code = dict(good)
    with pytest.raises(ValueError, match="minute"):
        share.join("123456", "")
    share.tries.clear()
    device, key = share.join("abcdefghijkl", "  Phone\n ")
    assert device["name"] == "Phone" and share.known(key)["device"] == device["id"]
    assert share.known(key + "x") is None and share.known("") is None and share.known("a.b") is None
    again = Share(tmp_path, "127.0.0.1", 0, announce=False)
    assert again.known(key)
    again.kept["on"] = False
    assert again.known(key) is None
    assert json.loads((tmp_path / "share.json").read_text())["devices"][0]["name"] == "Phone"


def test_a_port_that_is_taken_is_said(tmp_path):
    import socket
    with socket.socket() as other:
        other.bind(("0.0.0.0", 0))
        other.listen()
        share = Share(tmp_path, "127.0.0.1", other.getsockname()[1], announce=False)
        asyncio.run(share.switch(True))
        assert not share.open and share.view()["error"]


def test_the_restart_command_knows_the_service_file():
    from pinespeak.service_control import ROOT_UNIT, UNIT_TEXT
    assert ROOT_UNIT.read_text(encoding="utf-8") == UNIT_TEXT


def test_the_picture_to_scan():
    dots = matrix("http://pine.local/#join=aB3dE5gH1jK2mN4p")
    assert len(dots) == len(dots[0]) == 29 and dots[0][:8] == [True] * 7 + [False]
    with pytest.raises(ValueError):
        matrix("x" * 90)


def test_it_is_on_by_itself_opens_when_the_port_is_free_again_and_stays_off_once_switched_off(tmp_path, monkeypatch):
    import socket
    monkeypatch.setattr("pinespeak.share.AGAIN", 0.05)

    async def app(scope, receive, send):
        pass

    async def go():
        taken = socket.socket()
        taken.bind(("0.0.0.0", 0))
        taken.listen()
        share = Share(tmp_path, "127.0.0.1", taken.getsockname()[1], announce=False)
        share.app = app
        await share.start()
        assert share.kept["on"] and not share.open and "taken" in share.error
        taken.close()
        await asyncio.sleep(0.4)
        assert share.open and not share.error
        await share.switch(False)
        await asyncio.sleep(0.2)
        assert not share.open
        later = Share(tmp_path, "127.0.0.1", 0, announce=False)
        later.app = app
        await later.start()
        assert not later.kept["on"] and not later.open
        await share.close()
    asyncio.run(go())
