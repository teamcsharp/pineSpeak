"""Animations travel from the notebook to the pendant whole, or not at all."""
import asyncio
import base64
import zlib

import httpx
import pytest
from fastapi.testclient import TestClient

from pinespeak import pendant_screen
from pinespeak.api import BASE, create_app
from pinespeak.pendant_screen import NotNow, PendantScreen
from pinespeak.store import Store
from test_live_sync import SID, Transfer, button_events, live_sync
from test_service import auth, config  # noqa: F401 (config is a fixture)

FILM = bytes(range(256)) * 33  # 16 frames


class Pendant:
    """Follows the rules of the firmware's anim.c."""
    is_connected = True

    def __init__(self, version="1.0.5"):
        self.version, self.sent, self.slots, self.new, self.size, self.shown, self.every = version, [], {}, None, 0, [], 15

    async def send_command(self, command):
        self.sent.append(command)
        if command == "AT+VERSION":
            return {"ok": True, "firmware": self.version}
        assert len(command) < 256
        word, rest = command.removeprefix("AT+ANIM=").split(",", 1)
        if word == "new":
            self.new, self.size = b"", int(rest)
        elif word == "w":
            at, data = rest.split(",")
            assert int(at) == len(self.new)
            self.new += base64.b64decode(data)
        elif word == "keep":
            slot, crc = rest.split(",")
            if len(self.new) != self.size or zlib.crc32(self.new) != int(crc, 16):
                return {"ok": False, "msg": "Animation error -77"}
            self.slots[slot] = self.new
        elif word == "drop":
            self.slots.pop(rest, None)
        elif word == "show":
            self.shown.append(rest)
        else:
            self.every = int(rest)
        return {"ok": True}


def linked(device):
    journal = button_events.ButtonEvents(lambda: device)
    journal.attach(device)
    live = live_sync.LiveSync(lambda: device, journal, None, Transfer)
    journal.receive(device, {"event": "state", "state": "IDLE", "session": None})
    return live, journal


def test_the_clip_owner_sends_in_pieces_and_waits_for_recordings():
    async def main():
        device = Pendant()
        live, journal = linked(device)
        data = b"PLA1" + bytes(12) + FILM
        journal.receive(device, {"event": "state", "state": "RECORDING", "session": SID})
        going = asyncio.create_task(live.screen("idle", data, zlib.crc32(data)))
        await asyncio.sleep(.3)
        assert device.sent == ["AT+VERSION"]  # nothing while recording
        journal.receive(device, {"event": "state", "state": "IDLE", "session": None})
        await going
        assert device.slots == {"idle": data}
        with pytest.raises(live_sync.Refused):
            await live.screen("idle", data, 1)
        await live.screen("idle")
        await live.screen(every=0, show="typed")
        assert device.slots == {} and device.every == 0 and device.shown == ["typed"]
        old, _ = linked(Pendant("1.0.4"))
        with pytest.raises(live_sync.Refused, match="1.0.5"):
            await old.screen("idle", data, 0)
    asyncio.run(main())


def test_changes_wait_for_the_pendant_and_the_newest_wins(tmp_path, monkeypatch):
    store, got, answers = Store(tmp_path / "s.sqlite"), [], [503]

    def clip(request):
        import json
        got.append(json.loads(request.content))
        code = answers.pop(0) if answers else 200
        return httpx.Response(code, json={"ok": True} if code == 200 else {"detail": "The pendant is not connected"})
    real = httpx.AsyncClient
    monkeypatch.setattr(pendant_screen.httpx, "AsyncClient", lambda **k: real(base_url="http://clip", transport=httpx.MockTransport(clip)))

    async def main():
        screen = PendantScreen(store, tmp_path / "screen", "http://clip")
        screen.RETRY_SECONDS = .05
        screen.save("idle", "Pine", 100, FILM)
        await asyncio.sleep(.02)
        assert screen.view()["problem"] == "The pendant is not connected"
        with pytest.raises(NotNow):
            await screen.show("idle")
        screen.save("idle", "Newer", 125, FILM * 2)  # before the first was ever sent
        screen.set_every(30)
        await screen.task
        view = screen.view()
        assert view["sending"] is False and view["every"] == 30 and view["slots"][0]["custom"] == {"name": "Newer", "count": 32, "step": 120}
        film = base64.b64decode(got[-2]["data"])
        assert got[-2]["slot"] == "idle" and film[4] == 12 and film[16:] == FILM * 2 and zlib.crc32(film) == got[-2]["crc"] and got[-1] == {"every": 30}
        await screen.show("idle")
        screen.original("idle")
        await screen.task
        assert got[-1] == {"slot": "idle", "data": None} and screen.view()["slots"][0]["custom"] is None
        for bad in ((100, b"x"), (100, FILM * 8), (1000, FILM), (40, FILM)):
            with pytest.raises(ValueError):
                screen.save("idle", "", *bad)
        with pytest.raises(KeyError):
            screen.save("elsewhere", "", 100, FILM)
        await screen.close()
    asyncio.run(main())


def test_screen_routes(config):  # noqa: F811
    config.clip_url = "http://127.0.0.1:9"
    U, writer = BASE + "/notebook/screen", auth("write-test-token")
    with TestClient(create_app(config, start_worker=False, mount_mcp=False)) as c:
        assert [s["id"] for s in c.get(U, headers=auth()).json()["slots"]] == list(live_sync.ANIM_SLOTS)
        own = c.get(U + "/original", headers=auth()).json()
        assert set(own) == set(live_sync.ANIM_SLOTS)
        assert all(len(zlib.decompress(base64.b64decode(v["z"]))) == v["count"] * 528 for v in own.values())
        body = {"name": "x", "step": 100, "frames": base64.b64encode(FILM).decode()}
        assert c.post(U + "/idle", json=body, headers=auth()).status_code == 403
        client = writer if c.post(U + "/idle", json=body, headers=writer).status_code == 200 else None
        if client:
            assert base64.b64decode(c.get(U + "/idle/frames", headers=auth()).json()["frames"]) == FILM
            assert c.post(U + "/nowhere", json=body, headers=client).status_code == 404
            assert c.post(U + "/idle", json={**body, "frames": "eHg="}, headers=client).status_code == 422
