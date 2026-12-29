"""What one and three presses of the pendant do."""
import asyncio

from fastapi.testclient import TestClient

from pinespeak.api import BASE, create_app
from pinespeak.pendant_buttons import PendantButtons
from test_service import auth, config  # noqa: F401 (config is a fixture)


def test_presses_do_what_was_chosen_once(config):  # noqa: F811
    watched = []
    app = create_app(config, start_worker=False, mount_mcp=False)
    store, center = app.state.store, app.state.worker.commands
    sent, synced = [], []

    async def send(target, words, item=None):
        sent.append((target, words))
        return "ok"
    center.send, center.ready = send, lambda target: True
    U, writer = BASE + "/notebook/buttons", auth("write-test-token")
    with TestClient(app) as c:
        assert c.get(U, headers=auth()).json()["single"] == {"do": "notebook", "text": ""}
        both = lambda do, text="": {"single": {"do": "notebook", "text": ""}, "triple": {"do": do, "text": text}}
        assert c.post(U, json=both("sync"), headers=auth()).status_code == 403
        import pinespeak.nabu_dictation as nd
        nabu = nd.ExternalDictationRouter(store)

        class Gadgets:
            async def act(self, did, action):
                synced.append((did, action))
        assert c.get(U, headers=auth()).json()["triple"]["do"] == "watch"

        class Watch:
            def toggle(self):
                watched.append(1)
        buttons = PendantButtons(store, nabu, center, Gadgets(), Watch())
        for words in ("mow the lawn", "add to idea board milk"):
            try:
                buttons.save(both("command", words)); raise AssertionError(words)
            except ValueError:
                pass

        def press(which, gesture, times=2):
            async def go():
                for _ in range(times):
                    buttons.pressed(which, gesture)
                await asyncio.gather(*buttons.tasks)
                await asyncio.gather(*center.tasks)
            asyncio.run(go())
            return nabu.poll("desk", idle_seconds=0)

        got = press("single", "b:1")
        assert got["notebook"] == {"source": "pendant"} and got["close_history"] is False
        buttons.save({"single": {"do": "notebook", "text": ""}, "triple": {"do": "command", "text": " to the radio,  good morning "}})
        got = press("triple", "b:2")
        assert got["notebook"] is None and got["close_history"] is True
        assert nabu.poll("desk", idle_seconds=0)["close_history"] is False
        assert sent == [("radio", "good morning")]
        assert [r["state"] for r in center.runs()] == ["done"]
        mode = nabu.status()["mode"]
        buttons.save({"triple": {"do": "dictation", "text": ""}})
        press("triple", "b:3")
        assert nabu.status()["mode"] != mode
        buttons.save({"triple": {"do": "watch", "text": ""}})
        assert press("triple", "b:6")["close_history"] is True and watched == [1]
        buttons.save({"triple": {"do": "sync", "text": ""}})
        press("triple", "b:4")
        assert synced == [("pendant", "sync")]
        buttons.save({"triple": {"do": "none", "text": ""}})
        assert press("triple", "b:5")["close_history"] is False  # History, from two presses, stays
        assert buttons.view()["single"]["do"] == "notebook" and len(sent) == 1
