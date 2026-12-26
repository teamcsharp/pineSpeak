"""MCP client tests use fake tool results; never connect to a device."""
import asyncio
from types import SimpleNamespace
import pytest

from pinespeak.dictation_client import consume_dictation, DictationError, _tool

LEASE = "a" * 32


def event(number, name, **payload):
    return {"id": number, "event": name, "payload": payload}


def page(items=(), *, cursor=None, closed=False, state="listening", reason=None, more=False):
    return {"items": list(items), "next_cursor": cursor if cursor is not None else (items[-1]["id"] if items else 0),
            "closed": closed, "state": state, "reason": reason, "more": more}


class MCP:
    def __init__(self, pages=None):
        self.pages = list(pages or [])
        self.calls = []
        self.supported = True
        self.active = False
        self.stopped = False
        self.start_event = asyncio.Event()
        self.heartbeat_error = False
        self.events_hook = None
        self.stop_hook = None
        self.status_hook = None

    async def call_tool(self, name, arguments, **kwargs):
        self.calls.append((name, dict(arguments)))
        action = name.rsplit("_", 1)[-1]
        if action == "status":
            if self.status_hook: self.status_hook()
            result = {"supported": self.supported, "connected": True, "active": self.active}
        elif action == "start":
            self.start_event.set()
            result = {"id": LEASE, "state": "listening"}
        elif action == "heartbeat":
            if self.heartbeat_error: raise RuntimeError("synthetic heartbeat failure")
            result = {"closed": False}
        elif action == "stop":
            self.stopped = True
            if self.stop_hook: self.stop_hook()
            result = {"closed": False}
        elif action == "events":
            if self.events_hook:
                result = await self.events_hook(arguments)
            else:
                result = self.pages.pop(0) if self.pages else page(cursor=arguments["after"])
        else:
            raise AssertionError("Unexpected MCP operation")
        return SimpleNamespace(isError=False, structuredContent=result, content=[])

    def actions(self, action):
        return [(name, args) for name, args in self.calls if name.endswith("_" + action)]


def test_live_final_is_delivered_once_and_only_returned_lease_is_used():
    async def scenario():
        client = MCP([page([
            event(1, "state", state="listening"),
            event(2, "segment.final", segment_id="one", text="A synthetic phrase"),
            event(3, "segment.final", segment_id="one", text="A synthetic phrase")],
            closed=True, state="closed", reason="stopped")])
        texts, events = [], []
        result = await consume_dictation(client, on_text=texts.append, on_event=events.append)
        assert texts == ["A synthetic phrase"] and result["segments"] == 1
        assert client.actions("start")[0][1] == {"mode": "dictation", "silence_seconds": 1.5}
        assert client.actions("stop")[0][1] == {"lease_id": LEASE}
        assert all(args.get("lease_id") == LEASE for name, args in client.calls if name.endswith(("_events", "_heartbeat", "_stop")))
        assert LEASE not in str(events)
    asyncio.run(scenario())


def test_live_stop_drains_final_phrase_after_stop_response():
    async def scenario():
        stop = asyncio.Event()
        client = MCP()
        async def read(args):
            if not client.stopped:
                stop.set()
                return page([event(1, "state", state="listening")])
            return page([event(2, "segment.final", segment_id="tail", text="Final words")],
                        closed=True, state="closed", reason="stopped")
        client.events_hook = read
        texts = []
        result = await consume_dictation(client, stop_event=stop, on_text=texts.append, drain_timeout=.1)
        assert texts == ["Final words"] and result["segments"] == 1
        assert len(client.actions("stop")) == 1
    asyncio.run(scenario())


def test_button_stop_does_not_deliver_late_words_or_stop_hardware_recording():
    async def scenario():
        stop = asyncio.Event()
        client = MCP([page([
            event(1, "recording.started", segment_id="physical"),
            event(2, "transcript.final", segment_id="physical", text="Should not deliver after disarm")])])
        texts = []
        def callback(item):
            if item["event"] == "recording.started": stop.set()
        await consume_dictation(client, mode="button", stop_event=stop, on_text=texts.append, on_event=callback)
        assert texts == []
        assert all(name.startswith("pinespeak_live_speak_") for name, args in client.calls)
        assert len(client.actions("start")[0][1]["client_instance"]) == 32
        assert len(client.actions("stop")) == 1
    asyncio.run(scenario())


def test_button_final_uses_app_callback_and_fresh_instance_per_run():
    async def scenario():
        instances = []
        for _ in range(2):
            stop = asyncio.Event()
            client = MCP([page([event(1, "transcript.final", segment_id="physical", text="Host draft")])])
            texts = []
            async def text(value):
                texts.append(value)
                stop.set()
            await consume_dictation(client, mode="button", stop_event=stop, on_text=text)
            instances.append(client.actions("start")[0][1]["client_instance"])
            assert texts == ["Host draft"]
        assert instances[0] != instances[1]
    asyncio.run(scenario())


def test_heartbeats_continue_during_slow_event_requests():
    async def scenario():
        client = MCP()
        async def read(args):
            await asyncio.sleep(.065)
            return page(closed=True, state="closed", reason="stopped")
        client.events_hook = read
        await consume_dictation(client, heartbeat_interval=.01)
        assert len(client.actions("heartbeat")) >= 3
        assert client.stopped
    asyncio.run(scenario())


def test_heartbeat_failure_prevents_returned_transcript_delivery_and_cleans_up():
    async def scenario():
        client = MCP()
        client.heartbeat_error = True
        async def read(args):
            await asyncio.sleep(.04)
            return page([event(1, "segment.final", segment_id="one", text="Must not deliver")])
        client.events_hook = read
        texts = []
        with pytest.raises(DictationError, match="request failed"):
            await consume_dictation(client, heartbeat_interval=.01, on_text=texts.append)
        assert texts == [] and client.stopped
    asyncio.run(scenario())


@pytest.mark.parametrize("items", [
    [event(1, "segment.final", segment_id="one", text="No partial delivery"), event(3, "state")],
    [event(1, "segment.final", segment_id="one", text="No partial delivery"), event(2, "error", reason="disconnected")]
])
def test_entire_page_is_checked_before_delivering_words(items):
    async def scenario():
        client = MCP([page(items)])
        texts = []
        with pytest.raises(DictationError):
            await consume_dictation(client, on_text=texts.append)
        assert not texts and client.stopped
    asyncio.run(scenario())


def test_disconnect_state_rejects_partial_transcript():
    async def scenario():
        client = MCP([page([event(1, "segment.final", segment_id="one", text="Partial")],
                           closed=True, state="error", reason="disconnected")])
        texts = []
        with pytest.raises(DictationError, match="unexpectedly"):
            await consume_dictation(client, on_text=texts.append)
        assert not texts and client.stopped
    asyncio.run(scenario())


def test_task_cancellation_stops_its_own_capture_lease():
    async def scenario():
        client = MCP()
        async def forever(_args):
            await asyncio.Event().wait()
        client.events_hook = forever
        task = asyncio.create_task(consume_dictation(client))
        await client.start_event.wait()
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert client.actions("stop") == [("pinespeak_live_link_stop", {"lease_id": LEASE})]
    asyncio.run(scenario())


def test_no_capture_when_cancelled_before_or_during_readonly_preflight():
    async def scenario():
        stop = asyncio.Event()
        stop.set()
        client = MCP()
        await consume_dictation(client, stop_event=stop)
        assert client.calls == []
        stop.clear()
        client.status_hook = stop.set
        await consume_dictation(client, stop_event=stop)
        assert [name for name, _ in client.calls] == ["pinespeak_live_link_status"]
    asyncio.run(scenario())


@pytest.mark.parametrize("attribute", ["supported", "active"])
def test_unsupported_or_busy_service_never_adopts_another_capture(attribute):
    async def scenario():
        client = MCP()
        setattr(client, attribute, attribute == "active")
        with pytest.raises(DictationError):
            await consume_dictation(client)
        assert not client.actions("start") and not client.actions("stop")
    asyncio.run(scenario())


def test_final_drain_timeout_is_bounded_after_recording_stops():
    async def scenario():
        stop = asyncio.Event()
        client = MCP()
        async def read(args):
            stop.set()
            return page(cursor=args["after"], state="finishing")
        client.events_hook = read
        with pytest.raises(DictationError, match="drain timeout"):
            await consume_dictation(client, stop_event=stop, drain_timeout=.02, poll_interval=.005)
        assert len(client.actions("stop")) == 1
    asyncio.run(scenario())


def test_callback_failure_always_stops_capture():
    async def scenario():
        client = MCP([page([event(1, "segment.final", segment_id="one", text="Synthetic")])])
        def broken(_text):
            raise RuntimeError("app draft rejected")
        with pytest.raises(RuntimeError, match="app draft"):
            await consume_dictation(client, on_text=broken)
        assert client.stopped
    asyncio.run(scenario())


def test_tool_json_text_fallback_and_rejection():
    async def scenario():
        class TextMCP:
            async def call_tool(self, *args, **kwargs):
                return SimpleNamespace(isError=False, structuredContent=None,
                    content=[SimpleNamespace(type="text", text='{"supported":true}')])
        assert await _tool(TextMCP(), "fixture") == {"supported": True}
        class BadMCP:
            async def call_tool(self, *args, **kwargs):
                return SimpleNamespace(isError=True)
        with pytest.raises(DictationError, match="permissions"):
            await _tool(BadMCP(), "fixture")
    asyncio.run(scenario())


@pytest.mark.parametrize("kwargs", [
    {"mode": "invalid"}, {"silence_seconds": .01}, {"silence_seconds": float("nan")},
    {"duration": -1}, {"drain_timeout": 0}, {"heartbeat_interval": 6}, {"poll_interval": float("inf")}
])
def test_invalid_settings_never_start_a_capture(kwargs):
    async def scenario():
        client = MCP()
        with pytest.raises(ValueError):
            await consume_dictation(client, **kwargs)
        assert not client.calls
    asyncio.run(scenario())


@pytest.mark.parametrize("closed,state,reason", [
    (True, "closed", None), (True, "closed", "disabled"), (False, "closed", "disabled")
])
def test_physical_closed_pages_never_deliver_even_if_they_include_final_words(closed, state, reason):
    async def scenario():
        client = MCP([page([event(1, "transcript.final", segment_id="physical", text="Late draft")],
                           closed=closed, state=state, reason=reason)])
        texts = []
        with pytest.raises(DictationError, match="routing closed"):
            await consume_dictation(client, mode="button", on_text=texts.append)
        assert not texts and client.stopped
    asyncio.run(scenario())


def test_physical_heartbeat_closure_blocks_inflight_event_delivery():
    async def scenario():
        client = MCP()
        original = client.call_tool
        async def call(name, args, **kwargs):
            if name.endswith("_heartbeat"):
                client.calls.append((name, args))
                return SimpleNamespace(isError=False, structuredContent={"closed": True}, content=[])
            return await original(name, args, **kwargs)
        client.call_tool = call
        async def read(args):
            await asyncio.sleep(.04)
            return page([event(1, "transcript.final", segment_id="physical", text="Late draft")])
        client.events_hook = read
        texts = []
        with pytest.raises(DictationError, match="routing closed"):
            await consume_dictation(client, mode="button", heartbeat_interval=.01, on_text=texts.append)
        assert not texts and client.stopped
    asyncio.run(scenario())


@pytest.mark.parametrize("cancellation", ["task", "stop_event"])
def test_cancellation_during_start_cleans_up_returned_lease_without_delivery(cancellation):
    async def scenario():
        client = MCP()
        request_started, release = asyncio.Event(), asyncio.Event()
        stop = asyncio.Event()
        original = client.call_tool
        async def call(name, args, **kwargs):
            if name.endswith("_start"):
                request_started.set()
                await release.wait()
            return await original(name, args, **kwargs)
        client.call_tool = call
        texts, events = [], []
        task = asyncio.create_task(consume_dictation(client, stop_event=stop,
            on_text=texts.append, on_event=events.append))
        await request_started.wait()
        if cancellation == "task": task.cancel()
        else: stop.set()
        release.set()
        if cancellation == "task":
            with pytest.raises(asyncio.CancelledError): await task
        else:
            assert (await task)["segments"] == 0
        assert not texts and not events and not client.actions("events")
        assert client.actions("stop") == [("pinespeak_live_link_stop", {"lease_id": LEASE})]
    asyncio.run(scenario())


def test_duration_stops_button_routing_without_capture_commands():
    async def scenario():
        client = MCP()
        result = await consume_dictation(client, mode="button", duration=.015, poll_interval=.003)
        assert result["stopped"] and client.stopped
        assert all(name.startswith("pinespeak_live_speak_") for name, args in client.calls)
    asyncio.run(scenario())


def test_heartbeat_continues_during_async_app_callback():
    async def scenario():
        client = MCP([page([event(1, "segment.final", segment_id="one", text="Draft")],
                           closed=True, state="closed", reason="time_limit")])
        async def slow_app(_text):
            await asyncio.sleep(.04)
        await consume_dictation(client, on_text=slow_app, heartbeat_interval=.01)
        assert len(client.actions("heartbeat")) >= 2
    asyncio.run(scenario())


def test_plain_terminal_output_removes_escape_and_control_characters():
    from pinespeak.dictation_client import terminal_text
    assert terminal_text("One\x1b[31m\x00\x85 two\nthree\tfour") == "One[31m two\nthree\tfour"


def test_app_event_callback_preserves_event_id_server_time_and_payload():
    async def scenario():
        data = page([event(1, "recording.started", segment_id="physical", started_at=500.0)])
        data["server_time"] = 500.125
        client = MCP([data])
        stop = asyncio.Event()
        received = []
        def callback(item):
            received.append(item)
            if item["event"] == "recording.started": stop.set()
        await consume_dictation(client, mode="button", stop_event=stop, on_event=callback)
        item = next(item for item in received if item["event"] == "recording.started")
        assert item == {"id": 1, "server_time": 500.125, "event": "recording.started",
                        "payload": {"segment_id": "physical", "started_at": 500.0}}
    asyncio.run(scenario())
