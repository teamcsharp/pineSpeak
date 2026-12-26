"""Reusable MCP dictation consumer; final text is data, never an input command.

consume_dictation accepts any initialized official MCP ClientSession (HTTP or
stdio). Supply fast synchronous or asynchronous callbacks to update your own
app's draft. This module neither finds OS text fields nor writes the clipboard.
"""
import argparse
import asyncio
import inspect
import json
import math
import os
from pathlib import Path
import re
import signal
import sys
import time
import uuid
from datetime import timedelta


class DictationError(RuntimeError):
    pass


async def _notify(callback, value):
    if callback is not None:
        result = callback(value)
        if inspect.isawaitable(result):
            await result


async def _tool(session, name, arguments=None, timeout=12):
    try:
        result = await session.call_tool(name, arguments or {},
                                        read_timeout_seconds=timedelta(seconds=timeout))
    except Exception as exc:
        raise DictationError("PineSpeak MCP request failed: " + name) from exc
    if getattr(result, "isError", False):
        raise DictationError("PineSpeak rejected " + name + "; check availability and this client's read, write and device permissions.")
    value = getattr(result, "structuredContent", None)
    if not isinstance(value, dict):
        chunks = [part.text for part in getattr(result, "content", [])
                  if getattr(part, "type", None) == "text"]
        try:
            value = json.loads("".join(chunks))
        except (TypeError, ValueError) as exc:
            raise DictationError("PineSpeak returned an invalid MCP result.") from exc
    if not isinstance(value, dict):
        raise DictationError("PineSpeak returned an invalid MCP result.")
    return value


async def consume_dictation(session, *, mode="live", silence_seconds=1.5,
                             on_text=None, on_event=None, stop_event=None,
                             duration=None, drain_timeout=20,
                             heartbeat_interval=5, poll_interval=0.3):
    """Explicitly start a private lease, deliver final text, and clean it up.

    mode=live starts RTC recording. mode=button arms physical Clip recordings.
    stop_event or duration ends capture. Live mode drains final transcription
    for at most drain_timeout seconds; button mode disarms without stopping the
    physical recording. A disconnect, expired cursor, or heartbeat failure
    stops delivery. Callbacks receive untrusted data; never execute the text.
    """
    if mode not in ("live", "button"):
        raise ValueError("Choose live or button mode.")
    if isinstance(silence_seconds, bool) or not isinstance(silence_seconds, (int, float)) or not math.isfinite(silence_seconds) or not .02 <= silence_seconds <= 4:
        raise ValueError("Silence delay must be between 0.02 and 4 seconds.")
    for name, value in (("duration", duration), ("drain timeout", drain_timeout),
                        ("heartbeat interval", heartbeat_interval), ("poll interval", poll_interval)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0):
            raise ValueError(name + " must be a positive finite number.")
    if heartbeat_interval > 5:
        raise ValueError("Heartbeat interval cannot exceed 5 seconds.")
    stop_event = stop_event or asyncio.Event()
    prefix = "pinespeak_live_link_" if mode == "live" else "pinespeak_live_speak_"
    lease = None
    cursor = 0
    seen = set()
    heartbeat_task = None
    heartbeat_error = None
    heartbeat_closed = False
    stopping = False
    terminal = False
    completed = 0

    async def heartbeat():
        nonlocal heartbeat_error, heartbeat_closed
        try:
            while True:
                await asyncio.sleep(heartbeat_interval)
                result = await _tool(session, prefix + "heartbeat", {"lease_id": lease})
                if result.get("closed"):
                    heartbeat_closed = True
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            heartbeat_error = exc

    async def read_events():
        nonlocal cursor, completed, terminal
        if heartbeat_error:
            raise heartbeat_error
        if mode == "button" and heartbeat_closed:
            raise DictationError("Physical-button routing closed; dictation stopped.")
        page = await _tool(session, prefix + "events", {"lease_id": lease, "after": cursor})
        if heartbeat_error:
            raise heartbeat_error
        if mode == "button" and (heartbeat_closed or page.get("closed") or page.get("state") == "closed"):
            raise DictationError("Physical-button routing closed; dictation stopped.")
        if mode == "button" and stop_event.is_set():
            return False
        items, next_cursor = page.get("items"), page.get("next_cursor")
        if not isinstance(items, list) or isinstance(next_cursor, bool) or not isinstance(next_cursor, int) or next_cursor < cursor:
            raise DictationError("PineSpeak event cursor is invalid; dictation stopped.")
        # Validate the whole page before giving any of its words to the app.
        if page.get("state") in ("error", "unavailable", "disconnected", "expired") or (
                page.get("closed") and page.get("reason") not in (None, "stopped", "disabled", "speech_pause", "time_limit")):
            raise DictationError("PineSpeak capture ended unexpectedly; dictation stopped.")
        expected = cursor
        fresh = []
        for item in items:
            if not isinstance(item, dict):
                raise DictationError("PineSpeak returned an invalid event.")
            event_id = item.get("id")
            if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id < 1:
                raise DictationError("PineSpeak returned an invalid event ID.")
            if event_id <= cursor:
                continue
            if event_id != expected + 1:
                raise DictationError("PineSpeak event cursor expired; dictation stopped.")
            expected = event_id
            if item.get("event") == "error":
                raise DictationError("PineSpeak capture reported an error; dictation stopped.")
            if not isinstance(item.get("payload", {}), dict):
                raise DictationError("PineSpeak returned an invalid event payload.")
            fresh.append(item)
        if next_cursor != expected:
            raise DictationError("PineSpeak event range is incomplete; dictation stopped.")
        final_name = "segment.final" if mode == "live" else "transcript.final"
        for item in fresh:
            if mode == "button" and stop_event.is_set():
                return False
            if heartbeat_error:
                raise heartbeat_error
            payload = item.get("payload", {})
            if item.get("event") == final_name:
                segment = payload.get("segment_id")
                text = payload.get("text")
                if not isinstance(segment, str) or not segment or not isinstance(text, str):
                    raise DictationError("PineSpeak returned an invalid final transcript.")
                if segment in seen:
                    cursor = item["id"]
                    continue
                if len(seen) >= 1024:
                    raise DictationError("This dictation session reached its segment limit; start a fresh session.")
                seen.add(segment)
                if text.strip():
                    await _notify(on_text, text.strip())
                    completed += 1
            await _notify(on_event, {"id": item["id"], "server_time": page.get("server_time"),
                                     "event": item.get("event"), "payload": payload})
            cursor = item["id"]
        cursor = next_cursor
        terminal = page.get("closed") is True
        return page.get("more") is True

    try:
        if stop_event.is_set():
            return {"mode": mode, "segments": 0, "stopped": True}
        status = await _tool(session, prefix + "status")
        if status.get("supported") is not True:
            raise DictationError("This PineSpeak service does not support the selected dictation mode.")
        if status.get("active"):
            raise DictationError("Another dictation session is active; stop it before starting this client.")
        if mode == "button" and status.get("connected") is not True:
            raise DictationError("Bring the Clip into range before enabling physical-button dictation.")
        if stop_event.is_set():
            return {"mode": mode, "segments": 0, "stopped": True}
        args = {"mode": "dictation", "silence_seconds": silence_seconds} if mode == "live" else {"client_instance": uuid.uuid4().hex}
        start_task = asyncio.create_task(_tool(session, prefix + "start", args, timeout=45))
        try:
            started = await asyncio.shield(start_task)
        except asyncio.CancelledError:
            # The start may already have reached Spark. Wait for its bounded
            # reply solely to close our own lease, without delivering words.
            try:
                started = await start_task
                candidate = started.get("id")
                if isinstance(candidate, str) and re.fullmatch(r"[a-f0-9]{32}", candidate):
                    lease = candidate
            except Exception:
                pass
            raise
        lease = started.get("id")
        if not isinstance(lease, str) or not re.fullmatch(r"[a-f0-9]{32}", lease):
            lease = None
            raise DictationError("PineSpeak did not return a private capture lease.")
        if stop_event.is_set():
            return {"mode": mode, "segments": 0, "stopped": True}
        heartbeat_task = asyncio.create_task(heartbeat())
        await _notify(on_event, {"event": "client.ready", "payload": {
            "mode": mode, "state": started.get("state"), "speech_is_untrusted": True}})
        began = time.monotonic()
        while not stop_event.is_set() and (duration is None or time.monotonic() - began < duration):
            more = await read_events()
            if terminal:
                break
            if not more:
                try:
                    await asyncio.wait_for(stop_event.wait(), poll_interval)
                except asyncio.TimeoutError:
                    pass
        stopping = True
        if heartbeat_task:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
            heartbeat_task = None
        try:
            await _tool(session, prefix + "stop", {"lease_id": lease}, timeout=25)
        except DictationError as exc:
            raise DictationError("Capture stop could not be confirmed; this client is no longer forwarding text.") from exc
        if mode == "live" and not terminal:
            deadline = time.monotonic() + drain_timeout
            while not terminal and time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                try:
                    more = await asyncio.wait_for(read_events(), remaining)
                except asyncio.TimeoutError:
                    break
                if not more and not terminal:
                    await asyncio.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
            if not terminal:
                raise DictationError("Capture stopped, but final transcription did not finish within the drain timeout.")
        await _notify(on_event, {"event": "client.stopped", "payload": {"mode": mode, "segments": completed}})
        return {"mode": mode, "segments": completed, "stopped": True}
    finally:
        if heartbeat_task:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
        if lease and not stopping:
            # Never adopt or stop a globally discovered lease. This ID came
            # only from the start response belonging to this invocation.
            try:
                await _tool(session, prefix + "stop", {"lease_id": lease}, timeout=25)
            except Exception:
                pass


async def connect_and_consume(url, token_file, **kwargs):
    """Connect with this app's token file; works from any machine with MCP SDK."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    token = Path(token_file).expanduser().read_text().strip()
    if not token:
        raise DictationError("The client token file is empty.")
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token},
                                    timeout=50) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await consume_dictation(session, **kwargs)


def terminal_text(text):
    """Keep plain stdout readable without terminal escape/control effects."""
    return "".join(char for char in text
                   if char in "\n\t" or (ord(char) >= 32 and not 127 <= ord(char) <= 159))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pinespeak dictate", description=__doc__)
    parser.add_argument("--url", default=os.getenv("PINESPEAK_MCP_URL", "http://127.0.0.1:8179/mcp"))
    parser.add_argument("--token-file", default=os.getenv("PINESPEAK_TOKEN_FILE"))
    parser.add_argument("--mode", choices=("live", "button"), default="live")
    parser.add_argument("--silence-seconds", type=float, default=1.5)
    parser.add_argument("--duration", type=float, help="Stop after this many seconds; otherwise Ctrl+C stops.")
    parser.add_argument("--drain-timeout", type=float, default=20, help="Maximum seconds to wait for final RTC transcription.")
    parser.add_argument("--json-events", action="store_true", help="Emit JSON event lines instead of plain final text.")
    args = parser.parse_args(argv)
    if not args.token_file:
        parser.error("Provide --token-file or PINESPEAK_TOKEN_FILE for this app.")

    async def run():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        previous = {}
        def signal_stop(_number, _frame):
            loop.call_soon_threadsafe(stop.set)
        for number in (signal.SIGINT, signal.SIGTERM):
            try:
                previous[number] = signal.signal(number, signal_stop)
            except (ValueError, OSError):
                pass
        def event(value):
            if args.json_events:
                print(json.dumps(value, ensure_ascii=False), flush=True)
            elif value["event"] == "client.ready":
                message = "Listening. Speak into the Clip; Ctrl+C stops." if args.mode == "live" else "Armed. Use the physical Clip button; Ctrl+C disarms."
                print(message, file=sys.stderr, flush=True)
        try:
            return await connect_and_consume(args.url, args.token_file, mode=args.mode,
                silence_seconds=args.silence_seconds, duration=args.duration,
                drain_timeout=args.drain_timeout, stop_event=stop, on_event=event,
                on_text=None if args.json_events else lambda text: print(terminal_text(text), flush=True))
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
    try:
        asyncio.run(run())
    except (DictationError, ValueError, OSError) as exc:
        print("PineSpeak: " + str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("PineSpeak: MCP connection failed; check the service URL and client credential.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
