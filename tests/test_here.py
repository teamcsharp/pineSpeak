"""The mouse on the desktop widget takes the pendant and Nabu for that computer; a stuck Bluetooth link is freed."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from pinespeak.api import BASE, create_app
from pinelink import pinelink_service
from test_service import auth, config  # noqa: F401 (config is a fixture)

ONE, TWO = "private-desktop-one-instance", "private-desktop-two-instance"
spec = importlib.util.spec_from_file_location("pendant_link_check", Path(__file__).parents[1] / "scripts/pendant_link_check.py")
link = importlib.util.module_from_spec(spec)
spec.loader.exec_module(link)


def test_the_computer_with_the_mouse_takes_both_devices(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        button, worker, state = app.state.button_link, app.state.button_link.worker, {"now": None}

        async def look():
            return state["now"]
        button.look = look
        go = lambda who: client.post(BASE + "/button-link/here", json={"client_instance": who}, headers=auth("device-test-token"))
        worker.connected, worker.checking, worker.next_presence = False, False, 9e12
        got = go(ONE)
        assert got.status_code == 200, got.text
        assert got.json()["pendant"] == {"connected": False, "state": None} and got.json()["claimed"] is True
        assert worker.next_presence == 0  # looked for at once, not at the next turn
        state["now"], worker.next_presence = "IDLE", 9e12
        assert go(TWO).json()["pendant"] == {"connected": True, "state": "IDLE"} and worker.next_presence == 9e12
        assert button.history_recipient["client_hash"] == button.instance_hash(TWO)
        assert set(got.json()["nabu"]) == {"ready", "reason"}
        assert client.post(BASE + "/button-link/here", json={"client_instance": ONE}).status_code == 401


def test_pinelink_links_up_at_once_only_when_it_has_to():
    for answer, at in (({"already_active": True}, 5.0), ({"already_active": False}, 0.0)):
        mine = SimpleNamespace(effective_client_instance=ONE, last_claim_at=5.0, transferred_away_at=5.0,
                               spark=SimpleNamespace(post=lambda path, body, timeout: (200, answer)))
        assert pinelink_service.PineLinkService.take_devices(mine) == (200, answer)
        assert (mine.last_claim_at, mine.transferred_away_at) == (at, at)


def test_only_a_link_that_is_not_there_is_freed():
    bad = {"bluez": [link.PENDANT], "radio": "CONNECTIONS:\n", "served": False}
    assert link.stuck(bad)
    for change in ({"bluez": []}, {"bluez": None}, {"bluez": [link.PENDANT, "AA:AA:AA:AA:AA:AA"]}, {"radio": "CONNECTIONS:\n< LE " + link.PENDANT},
                   {"radio": None}, {"served": True}, {"served": None}):
        assert not link.stuck({**bad, **change}), change
    done, looks = [], iter([bad, {**bad, "served": True}, bad, bad])
    run = lambda: link.check(lambda: next(looks), lambda s: None, done.append)
    assert run() is False and done == []  # it was only on its way
    assert run() is True and done == ["bluetooth", "respeaker"]
