import importlib.util
import json
from pathlib import Path

import pytest

path = Path(__file__).parents[1] / "integrations/agent_session.py"
spec = importlib.util.spec_from_file_location("pinespeak_agent_session", path)
session = importlib.util.module_from_spec(spec)
spec.loader.exec_module(session)


def test_watch_announces_drafts_without_claiming_or_acknowledging(monkeypatch, capsys):
    calls = []
    draft = {"id": "delivery1", "text": "words\n\u001b[31m", "mode": "draft", "untrusted_text": True}

    class Client:
        def request(self, method, path, body=None):
            calls.append((method, path, body))
            return {"items": [draft]} if method == "GET" else {"id": "coding1"}

    monkeypatch.setattr(session, "Client", Client)
    monkeypatch.setattr(session.time, "sleep", lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert session.main(["watch", "--id", "coding1", "--name", "Coding session"]) == 0
    assert len(calls) == 2
    assert calls[0] == ("POST", "/destinations", {"id": "coding1", "name": "Coding session", "kind": "agent"})
    assert calls[1][0] == "GET"
    output = capsys.readouterr().out
    assert "\u001b" not in output
    assert json.loads(output) == draft
    assert all("/claim" not in path and "/acknowledge" not in path for _, path, _ in calls)


def test_claim_and_acknowledge_are_separate_explicit_commands(monkeypatch, capsys):
    calls = []

    class Client:
        def request(self, method, path, body=None):
            calls.append((method, path))
            return {"id": "delivery1", "mode": "draft"}

    monkeypatch.setattr(session, "Client", Client)
    assert session.main(["claim", "delivery1"]) == 0
    assert calls == [("POST", "/deliveries/delivery1/claim")]
    assert session.main(["acknowledge", "delivery1"]) == 0
    assert calls[-1] == ("POST", "/deliveries/delivery1/acknowledge")


def test_client_requires_own_token_and_validates_destination_ids(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("PINESPEAK_TOKEN_FILE", raising=False)
    with pytest.raises(ValueError, match="PINESPEAK_TOKEN_FILE"):
        session.Client()
    token = tmp_path / "private.token"
    token.write_text("example-dedicated-token")
    monkeypatch.setenv("PINESPEAK_TOKEN_FILE", str(token))
    monkeypatch.setenv("PINESPEAK_URL", "http://127.0.0.1:8179")
    assert session.Client().token == "example-dedicated-token"
    with pytest.raises(SystemExit):
        session.main(["claim", "../anything"])
    assert "example-dedicated-token" not in capsys.readouterr().err


def test_watch_pages_all_drafts_and_recovers_without_reprinting(monkeypatch, capsys):
    calls = []
    deliveries = [{"id": "delivery%d" % n, "text": "Draft %d" % n, "mode": "draft"}
                  for n in range(201)]
    sleeps = []

    class Client:
        def request(self, method, path, body=None):
            calls.append((method, path))
            if method == "POST":
                return {"id": "coding1"}
            if len(sleeps) == 1:
                raise session.UnavailableError("Simulated network outage")
            offset = 200 if "offset=200" in path else 0
            return {"items": deliveries[offset:offset + 200], "total": 201}

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise KeyboardInterrupt()

    monkeypatch.setattr(session, "Client", Client)
    monkeypatch.setattr(session.time, "sleep", sleep)
    assert session.main(["watch", "--id", "coding1", "--name", "Coding session"]) == 0
    output = capsys.readouterr()
    rows = [json.loads(line) for line in output.out.splitlines()]
    assert len(rows) == 201
    assert len({row["id"] for row in rows}) == 201
    assert sleeps == [5, 2, 5]
    assert "reconnecting in 2 seconds" in output.err
    assert any("offset=200" in path for _, path in calls)
    assert all("/claim" not in path and "/acknowledge" not in path for _, path in calls)
