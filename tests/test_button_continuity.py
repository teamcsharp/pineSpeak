"""Roaming continuity uses synthetic journals, receipts and temporary stores only."""
import asyncio
import json
import time
from unittest.mock import patch

import httpx
import pytest
from test_button_link import fixture, complete, finals, SID, SID2

SID3 = "00000000000073"


def inventory(link, *ids, before_arm=False):
    old = getattr(link.worker, "inventory_receipt", None)
    now = time.monotonic()
    rows = [{"id": sid, "files": 1, "size": 10} for sid in ids]
    link.worker.inventory_receipt = {
        "sequence": (old["sequence"] if old else 0) + 1,
        "started_monotonic": link.current["created_monotonic"] - 1 if before_arm else now,
        "observed_monotonic": now, "observed_at": time.time(),
        "boot_id": "fixture-boot", "connection_epoch": 1, "cursor": 0, "items": rows}
    for row in rows:
        link.worker.store.session(row["id"], row)


def imported(store, sid=SID):
    row = complete(store, sid)
    store.session(sid, state="complete")
    return row


def test_owned_epoch_prefix_is_consumed_before_disconnect_reset(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); journal.add("recording.stopped")
            journal.connected = False; journal.connection_epoch += 1
            await link.poll(link.current)
            assert link.current["pending"][SID]["stopped"]
            complete(store); await link.poll(link.current)
            page = link.events(lease["id"], "pinebox", 0)
            final = next(e for e in page["items"] if e["event"] == "transcript.final")
            assert final["payload"]["clipboard_only"] is True
            assert "observed_capture" in final["payload"]
            assert not any(e["event"] == "recording.started" for e in page["items"])
            assert all(method == "GET" for method, _ in journal.calls)
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_started_here_finished_across_gap_requires_verified_return_inventory(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); await link.poll(link.current)
            original_order = link.current["pending"][SID]["start_event_id"]
            journal.connected = False; journal.connection_epoch += 1
            await link.poll(link.current)
            assert link.current["pending"][SID]["continuity"]
            # A completed import alone does not invent the missing device stop.
            imported(store); await link.poll(link.current)
            assert not finals(link, lease["id"])
            inventory(link, SID); store.session(SID, state="complete")
            journal.connected = True; journal.connection_epoch += 1
            await link.poll(link.current)
            final = finals(link, lease["id"])[0]["payload"]
            proof = final["continuity_capture"]
            assert proof["basis"] == "observed_start" and proof["order_event_id"] == original_order
            assert proof["clipboard_only"] and final["clipboard_only"]
            assert "stopped_at" not in proof and "observed_capture" not in final
            assert store.get("r" + SID)["machine_text"]
            assert not link.current["pending"]
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_wholly_offline_new_ids_require_fresh_post_arm_complete_baseline(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            inventory(link, SID, before_arm=True); await link.poll(link.current)
            assert link.current["inventory_ids"] is None
            # First post-arm inventory is baseline, never a claimed backlog.
            inventory(link, SID); await link.poll(link.current)
            imported(store, SID); await link.poll(link.current)
            assert not finals(link, lease["id"])
            journal.connected = False; await link.poll(link.current)
            inventory(link, SID, SID2); imported(store, SID2)
            journal.connected = True; journal.connection_epoch += 2
            await link.poll(link.current)
            page = link.events(lease["id"], "pinebox", 0)
            result = [e for e in page["items"] if e["event"] == "transcript.final"]
            assert len(result) == 1 and result[0]["payload"]["session_id"] == SID2
            proof = result[0]["payload"]["continuity_capture"]
            assert proof["basis"] == "inventory_delta" and proof["order_event_id"] < result[0]["id"]
            assert "started_at" not in result[0]["payload"]
            assert not any(e["event"] == "recording.started" for e in page["items"])
            journal.connection_epoch += 2; await link.poll(link.current)
            replay = finals(link, lease["id"])[-1]["payload"]
            assert replay["continuity_capture"] == proof
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_no_baseline_reused_ids_and_disabled_lease_remain_history_only(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            complete(store, SID)
            lease = await link.start("pinebox", "computer-one-instance")
            journal.connected = False; await link.poll(link.current)
            inventory(link, SID, SID2); imported(store, SID2)
            await link.poll(link.current)
            assert not finals(link, lease["id"])
            # A pre-existing ID disappearing and coming back is not a new rant.
            inventory(link); await link.poll(link.current)
            inventory(link, SID); await link.poll(link.current)
            assert not link.current["pending"]
            await link.stop(lease["id"], "pinebox")
            inventory(link, SID, SID3); imported(store, SID3)
            await link.poll(link.current)
            assert not finals(link, lease["id"])
            assert store.get("r" + SID3) is not None
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_continuity_is_bounded_without_disarming_or_deleting_history(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); await link.poll(link.current)
            journal.connected = False; await link.poll(link.current)
            deadline = link.current["pending"][SID]["continuity_deadline"]
            with patch("pinespeak.button_link.time.monotonic", return_value=deadline + 1):
                link.process_store(link.current)
            assert link.active and SID not in link.current["pending"]
            inventory(link, SID); imported(store)
            await link.poll(link.current)
            assert not finals(link, lease["id"])
            assert store.get("r" + SID)["machine_text"]
            # Capacity affects routing only, never the watch or durable import.
            link.current["inventory_ids"] = set()
            link.MAX_PENDING = 0
            inventory(link, SID2); await link.poll(link.current)
            assert link.active and not link.current["pending"]
            assert any(e["event"] == "watch.notice" for e in link.events(lease["id"], "pinebox", 0)["items"])
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_exact_owned_recording_can_resume_passively_after_return(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        original = journal.__call__; requests = []
        async def transport(request):
            if request.method == "POST":
                if request.url.path.endswith("/revoke"):
                    return httpx.Response(200, json={"ok": True})
                assert request.url.path == "/api/button-events/resume-observation"
                body = json.loads(request.content); requests.append(body)
                return httpx.Response(200, json={"ok": True, "session_id": SID,
                    "connection_epoch": journal.connection_epoch, "cursor": len(journal.events)})
            response = await original(request); data = response.json()
            data.update(session_id=SID, continuity_resume_supported=True)
            return httpx.Response(200, json=data)
        await link.client.aclose()
        link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(transport))
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            journal.state = "RECORDING"; journal.add("recording.started")
            await link.poll(link.current)
            journal.connected = False; journal.connection_epoch += 1
            await link.poll(link.current)
            journal.connected = True; journal.connection_epoch += 1
            await link.poll(link.current)
            assert len(requests) == 1 and requests[0]["start_cursor"] == 1
            assert requests[0]["start_connection_epoch"] == 1
            assert requests[0]["not_after"] <= link.current["expires_at"]
            assert link.current["observing"] and link.current["pending"][SID]["clipboard_only"]
            assert link.current["state"] == "recording"
            assert not finals(link, lease["id"])
            journal.add("recording.stopped"); journal.state = "IDLE"
            await link.poll(link.current)
            inventory(link, SID); imported(store)
            await link.poll(link.current)
            final = finals(link, lease["id"])[0]["payload"]
            assert "continuity_capture" in final and "observed_capture" not in final
            assert not any("stop" in path or "start" in path for method, path in journal.calls)
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_inventory_return_after_continuity_window_only_saves_to_history(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            inventory(link); await link.poll(link.current)
            journal.connected = False; await link.poll(link.current)
            link.current["gap_started_monotonic"] = time.monotonic() - 3601
            inventory(link, SID); imported(store)
            journal.connected = True; journal.connection_epoch += 2
            await link.poll(link.current)
            assert link.active and not finals(link, lease["id"])
            assert store.get("r" + SID)["machine_text"]
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_reconnect_prefix_pages_do_not_adopt_new_epoch_start(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            journal.page = 1
            journal.add("recording.started"); journal.add("recording.stopped")
            journal.connection_epoch += 2
            journal.add("recording.started", SID2); journal.add("recording.stopped", SID2)
            await link.poll(link.current)
            assert link.current["observing"] and SID in link.current["pending"]
            await link.poll(link.current)
            assert link.current["pending"][SID]["stopped"]
            await link.poll(link.current)
            assert not link.current["observing"] and SID2 not in link.current["pending"]
            complete(store); complete(store, SID2)
            await link.poll(link.current)
            assert [e["payload"]["session_id"] for e in finals(link, lease["id"])] == [SID]
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_offline_batch_ambiguity_saves_all_without_guessing_clipboard_order(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            inventory(link); await link.poll(link.current)
            journal.add("recording.started", SID3); await link.poll(link.current)
            journal.connected = False; await link.poll(link.current)
            # One observed-start capture remains owned; two wholly unseen
            # captures have no reliable speech chronology and stay in History.
            inventory(link, SID, SID2, SID3)
            imported(store, SID); imported(store, SID2); imported(store, SID3)
            journal.connected = True; journal.connection_epoch += 2
            await link.poll(link.current)
            results = finals(link, lease["id"])
            assert [e["payload"]["session_id"] for e in results] == [SID3]
            notices = [e["payload"] for e in link.events(lease["id"], "pinebox", 0)["items"] if e["event"] == "watch.notice"]
            assert {"reason": "history_only_ambiguous_batch", "count": 2} in notices
            assert all(store.get("r" + sid) for sid in (SID, SID2, SID3))
            assert link.active
        finally: await link.close(); await live.close()
    asyncio.run(run())


def test_late_offline_discovery_orders_before_known_newer_live_capture(tmp_path):
    async def run():
        link, live, journal, store = await fixture(tmp_path)
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            inventory(link); await link.poll(link.current)
            journal.connected = False; await link.poll(link.current)
            gap_order = link.current["gap_order_event_id"]
            journal.connected = True; journal.connection_epoch += 2
            await link.poll(link.current)
            journal.add("recording.started", SID2); journal.add("recording.stopped", SID2)
            await link.poll(link.current); complete(store, SID2); await link.poll(link.current)
            newer = finals(link, lease["id"])[0]["payload"]["observed_capture"]["start_event_id"]
            inventory(link, SID, SID2); imported(store, SID)
            await link.poll(link.current)
            older = next(e["payload"] for e in finals(link, lease["id"]) if e["payload"]["session_id"] == SID)
            assert older["continuity_capture"]["order_event_id"] == gap_order < newer
        finally: await link.close(); await live.close()
    asyncio.run(run())
