"""Tests for PineSpeak MCP radio commands, trigger matching, and history isolation."""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from pinespeak import archive, commands
from pinespeak.api import BASE, create_app
from pinespeak.config import Config
from pinespeak.store import Store


def _make_app(tmp_path: Path, targets_payload: dict | None = None):
    roots = [tmp_path / n for n in ("data", "audio", "legacy")]
    for r in roots:
        r.mkdir(parents=True, exist_ok=True)
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({
        "reader": {"token": "tok-read", "scopes": ["read"]},
        "writer": {"token": "tok-write", "scopes": ["read", "write", "device"]},
    }), encoding="utf-8")
    cfg = Config(*roots, clients, scheduler=False)
    app = create_app(cfg, start_worker=False, mount_mcp=False)
    if targets_payload is not None:
        tpath = roots[0] / "targets.json"
        tpath.write_text(json.dumps(targets_payload), encoding="utf-8")
        app.state.worker.commands.targets_file = tpath
        app.state.worker.commands._stamp = None
    return app


def test_radio_triggers_match_all_four_commands(tmp_path):
    store = Store(tmp_path / "ps.sqlite")
    with store.connection() as db:
        items = commands.listing(db)

    cases = [
        ("Add topic why do pigeons love FM towers", "radio", "why do pigeons love FM towers"),
        ("Topic cold coffee in the studio", "radio", "cold coffee in the studio"),
        ("From the manager's office rip out all the water pipes", "manager", "rip out all the water pipes"),
        ("From the manager put in copper cooling wires", "manager", "put in copper cooling wires"),
        ("Play song marsh pipe by macroblank", "song", "marsh pipe by macroblank"),
        ("Play song X and Y", "song", "X and Y"),
        ("Call in the studio reverb is out of control", "callin", "the studio reverb is out of control"),
        ("Callin hey DJs play something weird", "callin", "hey DJs play something weird"),
    ]
    for phrase, expected_id, expected_rest in cases:
        hit = commands.match(items, phrase)
        assert hit is not None, f"Did not match: {phrase}"
        assert hit[0]["id"] == expected_id, f"Wrong command for {phrase}: {hit[0]['id']}"
        assert hit[1] == expected_rest


def test_radio_commands_isolated_from_prompt_history(tmp_path):
    store = Store(tmp_path / "ps.sqlite")
    store.save_capture("ordinary1", "nabu", [("s1", "Normal note for my project")])
    store.save_capture("radio1", "nabu", [("s2", "From the manager rip out all the water pipes")])
    store.save_capture("topic1", "nabu", [("s3", "Add topic copper cooling wires")])

    center = commands.CommandCenter(store, tmp_path / "targets.json")
    (tmp_path / "targets.json").write_text(json.dumps({"targets": [{"id": "pinebox", "url": "http://box"}]}))

    async def mark():
        r_mgr = await center.consider("capture:radio1", "From the manager rip out all the water pipes", time.time())
        r_top = await center.consider("capture:topic1", "Add topic copper cooling wires", time.time())
        assert r_mgr and r_mgr["target"] == "manager"
        assert r_top and r_top["target"] == "radio"
    asyncio.run(mark())

    # Unified history (/history) excludes radio commands by default, keeps ordinary captures
    hist = store.list_history()
    assert [x["id"] for x in hist["items"]] == ["capture:ordinary1"]

    # Explicit include_commands=True still exposes all raw captures if needed
    hist_all = store.list_history(include_commands=True)
    assert len(hist_all["items"]) == 3

    # Notebook views: hidden from 'all' and 'requests', preserved under 'commands' with target metadata!
    with store.connection() as db:
        all_ids = [x["id"] for x in archive.listing(db, view="all")["items"]]
        req_ids = [x["id"] for x in archive.listing(db, view="requests")["items"]]
        cmd_items = archive.listing(db, view="commands")["items"]
    assert all_ids == ["capture:ordinary1"]
    assert req_ids == ["capture:ordinary1"]
    assert {x["id"] for x in cmd_items} == {"capture:radio1", "capture:topic1"}
    assert all(x["command"]["target"] in commands.ON_AIR for x in cmd_items)


def test_rest_radio_and_run_endpoints_end_to_end(tmp_path, monkeypatch):
    received: list[dict] = []

    def fake_box(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/radio/voice-command":
            return httpx.Response(200, json={"kinds": ["manager", "callin", "song", "topic"]})
        if request.method == "POST" and request.url.path == "/api/radio/voice-command":
            raw = request.read().decode("utf-8", "replace")
            received.append({"path": request.url.path, "body": raw})
            return httpx.Response(200, json={"reply": "Queued on Pine Box FM"})
        return httpx.Response(404, json={"detail": "Not found"})

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        commands.httpx,
        "AsyncClient",
        lambda **kw: real_async_client(transport=httpx.MockTransport(fake_box), headers=kw.get("headers")),
    )

    app = _make_app(tmp_path, {"targets": [{"id": "pinebox", "url": "http://box"}]})
    read_h = {"Authorization": "Bearer tok-read"}
    write_h = {"Authorization": "Bearer tok-write"}

    async def fake_recorded(prompt_id, triggers):
        assert prompt_id == "recording:rec42"
        return b"ID3fake-mp3-payload"

    app.state.worker.commands.recorded = fake_recorded

    with TestClient(app) as client:
        # 1. Inspect command targets (read scope)
        t_resp = client.get(BASE + "/commands/targets", headers=read_h)
        assert t_resp.status_code == 200
        assert set(t_resp.json()["radio_kinds"]) == {"topic", "manager", "song", "callin"}

        # 2. Write scope enforced on /commands/radio and /commands/run
        assert client.post(BASE + "/commands/radio", headers=read_h, json={"kind": "topic", "text": "Nope"}).status_code == 403
        assert client.post(BASE + "/commands/run", headers=read_h, json={"text": "add topic Nope"}).status_code == 403

        # 3. Direct typed radio command: manager with recording_id attaches MP3!
        m_resp = client.post(
            BASE + "/commands/radio",
            headers=write_h,
            json={
                "kind": "manager",
                "text": "Rip out the water pipes and put in copper cooling wires",
                "recording_id": "rec42",
                "source": "mcp",
            },
        )
        assert m_resp.status_code == 200
        m_body = m_resp.json()
        assert m_body["state"] == "done"
        assert m_body["icon"] == "radio"
        assert "Queued on Pine Box FM" in m_body["reply"]
        assert "ID3fake-mp3-payload" in received[-1]["body"]
        assert "message.mp3" in received[-1]["body"]

        # 4. Spoken phrase command via /commands/run: song request
        s_resp = client.post(
            BASE + "/commands/run",
            headers=write_h,
            json={"text": "play song X and Y", "source": "mcp"},
        )
        assert s_resp.status_code == 200
        s_body = s_resp.json()
        assert s_body["state"] == "done"
        assert s_body["icon"] == "radio"
        assert "X and Y" in received[-1]["body"]

        # 5. Verify MCP/REST radio runs did NOT pollute ordinary prompt history!
        hist = client.get(BASE + "/history", headers=read_h).json()
        assert hist["total"] == 0
        # Yet they ARE recorded in /commands/runs!
        runs = client.get(BASE + "/commands/runs", headers=read_h).json()["items"]
        assert len(runs) == 2
        assert {r["target"] for r in runs} == {"manager", "djs"}
