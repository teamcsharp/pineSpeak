"""Authenticated PineBox routes for the local PineSpeak service.

Install with `install(app, globals())`. The browser uses its existing PineBox
authorization. A separate PineSpeak credential stays in the server's data
directory; neither credential is exchanged with the other service's clients.
"""
import base64
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, Path as RoutePath, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field, field_validator

API = "/api/v1/pinespeak"
PREFIX = "/api/pinespeak"
IDENTIFIER = r"^[A-Za-z0-9_-]{1,80}$"
SESSION_ID = r"^[0-9]{14}$"
CONTENT_LIMIT = 32 * 1024 * 1024
SINGLE_RANGE = re.compile(r"bytes=(?:[0-9]{1,20}-[0-9]{0,20}|-[0-9]{1,20})")
CONTENT_RANGE = re.compile(r"bytes (?:[0-9]+-[0-9]+|\*)/(?:[0-9]+|\*)")


class LatestExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TranscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recording_id: str = Field(min_length=1, max_length=80, pattern=IDENTIFIER)
    force: bool = False



class DeliveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination_id: str = Field(min_length=1, max_length=80, pattern=IDENTIFIER)
    text: str = Field(min_length=1, max_length=100000)
    recording_id: str | None = Field(default=None, min_length=1, max_length=80, pattern=IDENTIFIER)


class LiveStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["dictation", "clipboard"] = "dictation"
    silence_seconds: float = Field(default=1.5, ge=0.02, le=4.0, allow_inf_nan=False, strict=True)


class ButtonStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_instance: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    silence_seconds: float = Field(default=1.5, ge=0.02, le=4.0, allow_inf_nan=False, strict=True)


class HistoryWakePollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_instance: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    observer_instance: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class LiveSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    silence_seconds: float = Field(ge=0.02, le=4.0, allow_inf_nan=False, strict=True)


class TranscriptEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edited_text: str = Field(max_length=200000)


class SessionReferenceEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_reference: str | None = Field(max_length=160)


class DeviceDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]
    session_id: str = Field(pattern=SESSION_ID, min_length=14, max_length=14)

    @field_validator("confirm", mode="before")
    @classmethod
    def explicit_confirmation(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation is required")
        return value


def _client():
    # There are deliberately no automatic retries, redirects or environment
    # proxies, including for record-control POSTs.
    return httpx.AsyncClient(
        timeout=httpx.Timeout(8.0, connect=2.0),
        trust_env=False,
        follow_redirects=False,
    )


def _settings():
    base = os.environ.get("PINESPEAK_SERVICE_URL", "http://127.0.0.1:8179").rstrip("/")
    parsed = urlsplit(base)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path):
        raise ValueError("PineSpeak service address is not configured correctly.")
    token_file = Path(os.environ.get(
        "PINESPEAK_TOKEN_FILE",
        str(Path(__file__).resolve().parent / "data/integrations/pinespeak.token"),
    ))
    try:
        token = token_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise ValueError("PineSpeak connection is not configured.") from None
    if not token or len(token) > 4096 or any(char.isspace() for char in token):
        raise ValueError("PineSpeak connection is not configured.")
    return base, token


def _safe_detail(response, token):
    messages = {
        400: "PineSpeak could not process this request.",
        401: "PineSpeak connection credentials need attention.",
        403: "The PineSpeak connection does not permit this action.",
        404: "This PineSpeak recording or session is no longer available.",
        409: "PineSpeak is busy or this action is not currently available.",
        422: "PineSpeak rejected the request.",
        429: "PineSpeak is busy. Try again shortly.",
        503: "PineSpeak or the Clip is currently unavailable.",
    }
    fallback = messages.get(response.status_code, "PineSpeak could not complete this request.")
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return fallback
    # Do not relay provider traces, credentials, URLs or filesystem paths.
    if (not isinstance(detail, str) or not detail or len(detail) > 300
            or token in detail or re.search(
                r"[/\\\r\n]|bearer|authorization|password|secret|token|traceback",
                detail, re.IGNORECASE)):
        return fallback
    return detail


def _response(payload, status=200):
    return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})


def install(app, namespace):
    """Register only concrete, authenticated routes; never a general proxy."""
    def auth(request: Request):
        namespace["require_auth"](request.headers.get("authorization"))

    private = Depends(auth)

    async def forward(method, path, *, params=None, body=None, presence=False, timeout=8.0):
        def failure(detail, status=503):
            if presence:
                return _response({
                    "service_connected": False, "connected": False,
                    "items": [], "error": detail, "detail": detail,
                }, status)
            return _response({"detail": detail}, status)

        try:
            base, token = _settings()
        except (ValueError, OSError):
            return failure("PineSpeak connection is not configured.")
        try:
            async with _client() as client:
                response = await client.request(
                    method, base + API + path, params=params, json=body,
                    headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
                    timeout=httpx.Timeout(timeout, connect=2.0),
                )
        except httpx.TimeoutException:
            return failure("PineSpeak did not respond in time. Check status before retrying.")
        except httpx.RequestError:
            return failure("PineSpeak is currently unavailable.")
        if not 200 <= response.status_code < 300:
            # A redirect cannot turn the fixed service endpoint into another
            # destination. Return a safe error instead of forwarding it.
            status = response.status_code if 400 <= response.status_code <= 599 else 502
            return failure(_safe_detail(response, token), status)
        try:
            payload = response.json()
        except (ValueError, UnicodeError):
            return failure("PineSpeak returned an invalid response.", 502)
        if not isinstance(payload, dict):
            return failure("PineSpeak returned an invalid response.", 502)
        if presence:
            if not isinstance(payload.get("items"), list):
                return failure("PineSpeak returned an invalid device status.", 502)
            payload["service_connected"] = True
            payload["connected"] = any(
                isinstance(item, dict) and item.get("connected") is True
                for item in payload["items"]
            )
            clip = next((item for item in payload["items"] if isinstance(item, dict) and item.get("id") == "Clip_B1FB"), None)
            if clip and isinstance(clip.get("automation"), dict):
                payload["automation"] = clip["automation"]
        return _response(payload, response.status_code)

    async def open_download(path, *, params=None, byte_range=None):
        try:
            base, token = _settings()
        except (ValueError, OSError):
            return _response({"detail": "PineSpeak connection is not configured."}, 503)
        headers = {"Authorization": "Bearer " + token, "Accept-Encoding": "identity"}
        if byte_range:
            headers["Range"] = byte_range
        client = _client()
        response = None

        async def close():
            try:
                if response is not None:
                    await response.aclose()
            finally:
                await client.aclose()

        try:
            request = client.build_request("GET", base + API + path, params=params,
                                           headers=headers, timeout=httpx.Timeout(8.0, connect=2.0))
            response = await client.send(request, stream=True)
            if response.status_code == 206 and not byte_range:
                await close()
                return _response({"detail": "PineSpeak returned an incomplete download."}, 502)
            if response.status_code not in (200, 206):
                error = bytearray()
                async for chunk in response.aiter_bytes(16384):
                    error.extend(chunk[:65536-len(error)])
                    if len(error) >= 65536:
                        break
                safe = httpx.Response(response.status_code, content=bytes(error))
                status = response.status_code if 400 <= response.status_code <= 599 else 502
                result = _response({"detail": _safe_detail(safe, token)}, status)
                content_range = response.headers.get("content-range", "")
                if status == 416 and CONTENT_RANGE.fullmatch(content_range):
                    result.headers["Content-Range"] = content_range
                await close()
                return result
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                await close()
                return _response({"detail": "PineSpeak returned an unsupported download encoding."}, 502)
            return response, close
        except httpx.TimeoutException:
            await close()
            return _response({"detail": "PineSpeak did not respond in time."}, 503)
        except httpx.RequestError:
            await close()
            return _response({"detail": "PineSpeak is currently unavailable."}, 503)

    async def download(path, *, filename, media_type, disposition="attachment",
                       params=None, byte_range=None):
        result = await open_download(path, params=params, byte_range=byte_range)
        if isinstance(result, JSONResponse):
            return result
        upstream, close = result
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                   "Content-Disposition": disposition + '; filename="' + filename + '"'}
        length = upstream.headers.get("content-length", "")
        if re.fullmatch(r"[0-9]{1,20}", length):
            headers["Content-Length"] = length
        content_range = upstream.headers.get("content-range", "")
        if CONTENT_RANGE.fullmatch(content_range):
            headers["Content-Range"] = content_range
        if upstream.headers.get("accept-ranges") == "bytes":
            headers["Accept-Ranges"] = "bytes"

        async def chunks():
            try:
                async for chunk in upstream.aiter_bytes(65536):
                    yield chunk
            finally:
                await close()
        return StreamingResponse(chunks(), status_code=upstream.status_code,
                                 media_type=media_type, headers=headers,
                                 background=BackgroundTask(close))

    @app.get(PREFIX + "/status")
    async def status(_=private):
        return await forward("GET", "/devices", presence=True)

    @app.get(PREFIX + "/history")
    async def history(q: str = Query("", max_length=500), limit: int = Query(100, ge=1, le=500),
                      offset: int = Query(0, ge=0), _=private):
        return await forward("GET", "/history", params={"q":q,"limit":limit,"offset":offset})

    @app.get(PREFIX + "/history/{history_id}")
    async def history_entry(history_id: str = RoutePath(pattern=r"^(recording|capture):[A-Za-z0-9_-]{1,80}$"), _=private):
        return await forward("GET", "/history/" + history_id)

    @app.post(PREFIX + "/extract/latest")
    async def extract_latest(body: LatestExtractRequest, _=private):
        return await forward("POST", "/extract/latest", body=body.model_dump())

    @app.get(PREFIX + "/extract/{request_id}")
    async def extraction(request_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("GET", "/extract/" + request_id)

    @app.get(PREFIX + "/entries")
    async def entries(
        q: str = Query("", max_length=500),
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        trash: Literal["exclude", "only"] = "exclude",
        session_reference: str | None = Query(None, max_length=160),
        away: bool = False,
        _=private,
    ):
        params = {"q": q, "limit": limit, "offset": offset, "trash": trash}
        if session_reference is not None:
            params["session_reference"] = session_reference
        if away:
            params["away"] = "true"
        return await forward("GET", "/entries", params=params)

    @app.get(PREFIX + "/entries/{recording_id}")
    async def entry(recording_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("GET", "/entries/" + recording_id)

    @app.get(PREFIX + "/jobs")
    async def jobs(
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        _=private,
    ):
        return await forward("GET", "/jobs", params={"limit": limit, "offset": offset})

    @app.get(PREFIX + "/sessions")
    async def sessions(
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        _=private,
    ):
        return await forward("GET", "/sessions", params={"limit": limit, "offset": offset})

    @app.post(PREFIX + "/sync")
    async def sync(_=private):
        return await forward("POST", "/sync")

    @app.post(PREFIX + "/jobs/transcribe")
    async def transcribe(body: TranscribeRequest, _=private):
        return await forward("POST", "/jobs/transcribe", body=body.model_dump())

    @app.post(PREFIX + "/sessions/{session_id}/sync")
    async def sync_session(session_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/sessions/" + session_id + "/sync")

    @app.post(PREFIX + "/devices/Clip_B1FB/record/{action}")
    async def record(action: Literal["start", "stop", "pause", "resume", "bookmark"], _=private):
        return await forward("POST", "/devices/Clip_B1FB/record/" + action)


    @app.get(PREFIX + "/destinations")
    async def destinations(
        kind: Literal["pinebox", "agent"] | None = None,
        limit: int = Query(200, ge=1, le=500),
        offset: int = Query(0, ge=0),
        _=private,
    ):
        params = {"limit": limit, "offset": offset}
        if kind:
            params["kind"] = kind
        return await forward("GET", "/destinations", params=params)

    @app.post(PREFIX + "/deliveries")
    async def deliver(body: DeliveryRequest, _=private):
        return await forward("POST", "/deliveries", body=body.model_dump(exclude_none=True))

    @app.get(PREFIX + "/deliveries/{delivery_id}")
    async def receipt(delivery_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("GET", "/deliveries/" + delivery_id)


    @app.get(PREFIX + "/live-link")
    async def live_status(_=private):
        return await forward("GET", "/live-link")

    @app.post(PREFIX + "/live-link/start")
    async def live_start(body: LiveStartRequest, _=private):
        return await forward("POST", "/live-link/start", body=body.model_dump(), timeout=40.0)

    @app.post(PREFIX + "/live-link/{lease_id}/heartbeat")
    async def live_heartbeat(lease_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/live-link/" + lease_id + "/heartbeat")

    @app.post(PREFIX + "/live-link/{lease_id}/stop")
    async def live_stop(lease_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/live-link/" + lease_id + "/stop", timeout=40.0)

    @app.get(PREFIX + "/live-link/{lease_id}/events")
    async def live_events(lease_id: str = RoutePath(pattern=IDENTIFIER),
                          after: int = Query(0, ge=0), _=private):
        return await forward("GET", "/live-link/" + lease_id + "/events", params={"after": after})


    @app.get(PREFIX + "/button-link")
    async def button_status(_=private):
        return await forward("GET", "/button-link")

    @app.post(PREFIX + "/button-link/history-wake/poll")
    async def history_wake_poll(body: HistoryWakePollRequest, _=private):
        return await forward("POST", "/button-link/history-wake/poll", body=body.model_dump())

    @app.post(PREFIX + "/button-link/start")
    async def button_start(body: ButtonStartRequest, _=private):
        return await forward("POST", "/button-link/start", body=body.model_dump())

    @app.post(PREFIX + "/button-link/{lease_id}/settings")
    async def button_settings(body: LiveSettingsRequest, lease_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/button-link/" + lease_id + "/settings", body=body.model_dump())

    @app.post(PREFIX + "/button-link/{lease_id}/heartbeat")
    async def button_heartbeat(lease_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/button-link/" + lease_id + "/heartbeat")

    @app.post(PREFIX + "/button-link/{lease_id}/stop")
    async def button_stop(lease_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/button-link/" + lease_id + "/stop")

    @app.get(PREFIX + "/button-link/{lease_id}/events")
    async def button_events(lease_id: str = RoutePath(pattern=IDENTIFIER),
                            after: int = Query(0, ge=0), _=private):
        return await forward("GET", "/button-link/" + lease_id + "/events", params={"after": after})

    @app.post(PREFIX + "/entries/{recording_id}/transcript")
    @app.patch(PREFIX + "/entries/{recording_id}")
    async def edit_transcript(body: TranscriptEdit, recording_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("PATCH", "/entries/" + recording_id, body=body.model_dump())

    @app.post(PREFIX + "/entries/{recording_id}/session-reference")
    async def edit_session_reference(body: SessionReferenceEdit, recording_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("PATCH", "/entries/" + recording_id, body=body.model_dump())

    @app.post(PREFIX + "/entries/{recording_id}/trash")
    async def trash_entry(recording_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/entries/" + recording_id + "/trash", body={})

    @app.post(PREFIX + "/entries/{recording_id}/restore")
    async def restore_entry(recording_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/entries/" + recording_id + "/restore", body={})

    @app.get(PREFIX + "/entries/{recording_id}/export")
    async def export_entry(recording_id: str = RoutePath(pattern=IDENTIFIER),
                           format: Literal["txt", "json"] = "txt", _=private):
        return await download("/entries/" + recording_id + "/export",
                              params={"format": format}, filename="pinespeak-" + recording_id + "." + format,
                              media_type="text/plain; charset=utf-8" if format == "txt" else "application/json")

    @app.get(PREFIX + "/recordings/{recording_id}/audio")
    async def recording_audio(request: Request, recording_id: str = RoutePath(pattern=IDENTIFIER),
                              download_file: bool = Query(False, alias="download"), _=private):
        byte_range = request.headers.get("range")
        if byte_range is not None and not SINGLE_RANGE.fullmatch(byte_range):
            return _response({"detail": "Use a single valid byte range."}, 422)
        return await download("/recordings/" + recording_id + "/audio",
                              filename="pinespeak-" + recording_id + ".ogg", media_type="audio/ogg",
                              disposition="attachment" if download_file else "inline", byte_range=byte_range)

    @app.get(PREFIX + "/recordings/{recording_id}/content")
    async def recording_content(recording_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        result = await open_download("/recordings/" + recording_id + "/audio")
        if isinstance(result, JSONResponse):
            return result
        upstream, close = result
        try:
            length = upstream.headers.get("content-length", "")
            if length.isdigit() and int(length) > CONTENT_LIMIT:
                return _response({"detail": "This recording is too large for browser playback. Use native audio export."}, 413)
            content = bytearray()
            async for chunk in upstream.aiter_bytes(65536):
                if len(content) + len(chunk) > CONTENT_LIMIT:
                    return _response({"detail": "This recording is too large for browser playback. Use native audio export."}, 413)
                content.extend(chunk)
            return _response({"data": base64.b64encode(content).decode("ascii"),
                              "mime": "audio/ogg", "filename": "pinespeak-" + recording_id + ".ogg"})
        except httpx.TimeoutException:
            return _response({"detail": "PineSpeak did not respond in time."}, 503)
        except httpx.RequestError:
            return _response({"detail": "PineSpeak audio download was interrupted."}, 503)
        finally:
            await close()

    @app.post(PREFIX + "/devices/Clip_B1FB/sessions/{session_id}/delete")
    async def delete_device_session(body: DeviceDelete,
                                    session_id: str = RoutePath(pattern=SESSION_ID), _=private):
        if body.session_id != session_id:
            return _response({"detail": "Confirm the exact Clip session being deleted."}, 422)
        return await forward("POST", "/devices/Clip_B1FB/sessions/" + session_id + "/delete",
                             body=body.model_dump(), timeout=40.0)

    @app.post(PREFIX + "/live-link/{lease_id}/settings")
    async def live_settings(body: LiveSettingsRequest,
                            lease_id: str = RoutePath(pattern=IDENTIFIER), _=private):
        return await forward("POST", "/live-link/" + lease_id + "/settings", body=body.model_dump())
