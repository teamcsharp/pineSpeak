#!/usr/bin/env python3
"""Direct local Windows Bluetooth LE bridge for ReSpeaker Clip inside PineLink.

Supports:
- Scanning nearby ReSpeaker Clip peripherals (Service UUID 6E400001-...) and reporting RSSI.
- Direct BLE connection + AT+START=rtc real-time 20ms Opus streaming over local PC Bluetooth
  when the Clip is paired/bonded to this Windows PC (giving ~-45 dBm zero-drop link and
  in-process PyAV Opus decoding -> local Handy Parakeet V3 -> instant Win32 paste!).
- Safe coexistence: never triggers AT+PAIR=reset or disturbs Spark's single BLE bond
  (Clip firmware CONFIG_BT_MAX_PAIRED=1) unless explicitly connected locally.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import struct
import threading
import time
import uuid
import wave
from collections import deque
from typing import Any, Callable

log = logging.getLogger("pinelink.local_ble")

SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
CMD_RECV_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RESP_SEND_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
FILE_DATA_UUID = "6e400004-b5a3-f393-e0a9-e50e24dcca9e"
AUDIO_VIS_UUID = "6e400005-b5a3-f393-e0a9-e50e24dcca9e"

FRAME_STREAM_START = 0x13
FRAME_STREAM_DATA = 0x14
FRAME_STREAM_END = 0x15


def _pcm16_to_wav(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


class _PyAvOpusDecoder:
    """In-process raw Opus packet -> 16 kHz mono int16 PCM decoder via PyAV."""

    def __init__(self) -> None:
        import av  # type: ignore

        self._av = av
        self._ctx = av.CodecContext.create("opus", "r")
        self._ctx.sample_rate = 16000
        self._ctx.layout = "mono"
        self._resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)

    def decode(self, packet_bytes: bytes) -> bytes:
        pkt = self._av.Packet(packet_bytes)
        out = bytearray()
        for frame in self._ctx.decode(pkt):
            for resampled in self._resampler.resample(frame):
                out.extend(bytes(resampled.planes[0]))
        return bytes(out)


class _LocalPhraseBuffer:
    def __init__(self, silence_seconds: float = 0.9, threshold: float = 420.0) -> None:
        self.silence_seconds = silence_seconds
        self.threshold = threshold
        self.pre: deque[bytes] = deque(maxlen=10)
        self.data = bytearray()
        self.segment_id: str | None = None
        self.started_at: float | None = None
        self.silence = 0.0
        self.voiced = 0.0

    @staticmethod
    def rms(pcm: bytes) -> float:
        if len(pcm) < 2:
            return 0.0
        samples = memoryview(pcm).cast("h")
        return math.sqrt(sum(int(x) * int(x) for x in samples) / max(1, len(samples)))

    def feed(self, pcm: bytes, at: float) -> dict[str, Any] | None:
        dur = len(pcm) / 32000.0
        voice = self.rms(pcm) >= self.threshold
        if self.segment_id is None:
            if not voice:
                self.pre.append(pcm)
                return None
            self.segment_id = "lble_" + uuid.uuid4().hex[:12]
            self.started_at = at
            self.data = bytearray(b"".join(self.pre))
            self.pre.clear()
        self.data.extend(pcm)
        if voice:
            self.voiced += dur
            self.silence = 0.0
        else:
            self.silence += dur
        if self.silence + 1e-9 >= self.silence_seconds:
            return self.flush("silence")
        if len(self.data) >= 8 * 32000:
            return self.flush("max_duration")
        return None

    def flush(self, boundary: str = "stop") -> dict[str, Any] | None:
        if self.segment_id is None:
            return None
        out = {
            "segment_id": self.segment_id,
            "started_at": self.started_at or time.time(),
            "flushed_at": time.time(),
            "pcm": bytes(self.data),
            "boundary": boundary,
            "voiced_seconds": self.voiced,
        }
        self.data.clear()
        self.segment_id = None
        self.started_at = None
        self.silence = self.voiced = 0.0
        return out


class LocalBleBridge:
    """Manages optional direct Windows BLE scanning & RTC streaming to ReSpeaker Clip."""

    def __init__(self, on_phrase: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._on_phrase = on_phrase
        self._lock = threading.Lock()
        self._bleak_available = False
        try:
            import bleak  # noqa: F401
            self._bleak_available = True
        except Exception:
            self._bleak_available = False

        self.connected = False
        self.streaming = False
        self.address: str | None = None
        self.device_name: str | None = None
        self.rssi: int | None = None
        self.last_scan_at: float = 0.0
        self.last_seen_devices: list[dict[str, Any]] = []
        self.last_error: str | None = None
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def available(self) -> bool:
        return self._bleak_available

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "available": self._bleak_available,
                "connected": self.connected,
                "streaming": self.streaming,
                "address": self.address,
                "device_name": self.device_name,
                "rssi": self.rssi,
                "last_scan_at": self.last_scan_at or None,
                "discovered": list(self.last_seen_devices),
                "error": self.last_error,
                "note": (
                    "Clip firmware supports 1 BLE bond at a time (CONFIG_BT_MAX_PAIRED=1). "
                    "When bonded to Spark, PineLink streams via Spark BLE -> LAN -> local Parakeet V3."
                ),
            }

    def scan(self, timeout: float = 3.0) -> dict[str, Any]:
        if not self._bleak_available:
            return {"ok": False, "error": "bleak_not_installed", **self.status()}

        async def _scan() -> list[dict[str, Any]]:
            from bleak import BleakScanner

            devs = await BleakScanner.discover(timeout=timeout, return_adv=True)
            found: list[dict[str, Any]] = []
            for addr, (dev, adv) in devs.items():
                name = dev.name or adv.local_name or ""
                uuids = [u.lower() for u in (adv.service_uuids or [])]
                if "clip" in name.lower() or SERVICE_UUID in uuids or addr.upper().startswith("F9:6B:1C"):
                    found.append({
                        "address": addr,
                        "name": name or "Clip",
                        "rssi": adv.rssi,
                    })
            return found

        try:
            found = asyncio.run(_scan())
            with self._lock:
                self.last_scan_at = time.time()
                self.last_seen_devices = found
                self.last_error = None
                if found:
                    self.rssi = found[0].get("rssi")
            return {"ok": True, "found": found, **self.status()}
        except Exception as exc:
            with self._lock:
                self.last_error = str(exc)[:200]
            return {"ok": False, "error": self.last_error, **self.status()}

    def start_direct_rtc(self, address: str | None = None, silence_seconds: float = 0.9) -> dict[str, Any]:
        if not self._bleak_available:
            return {"ok": False, "error": "bleak_not_installed"}
        with self._lock:
            if self.connected and self.streaming:
                return {"ok": True, **self.status()}
            self._stop_ev.clear()
            self.last_error = None
        t = threading.Thread(
            target=self._run_direct_rtc_thread,
            args=(address, silence_seconds),
            name="pinelink-local-ble",
            daemon=True,
        )
        self._thread = t
        t.start()
        return {"ok": True, "starting": True, **self.status()}

    def disconnect(self) -> dict[str, Any]:
        self._stop_ev.set()
        with self._lock:
            self.connected = False
            self.streaming = False
        return {"ok": True, **self.status()}

    def _run_direct_rtc_thread(self, address: str | None, silence_seconds: float) -> None:
        try:
            asyncio.run(self._direct_rtc_main(address, silence_seconds))
        except Exception as exc:
            with self._lock:
                self.last_error = str(exc)[:200]
                self.connected = False
                self.streaming = False
            log.warning("Direct local BLE session ended: %s", exc)

    async def _direct_rtc_main(self, address: str | None, silence_seconds: float) -> None:
        from bleak import BleakClient, BleakScanner

        target = address
        if not target:
            devs = await BleakScanner.discover(timeout=4.0, return_adv=True)
            for addr, (dev, adv) in devs.items():
                name = dev.name or adv.local_name or ""
                uuids = [u.lower() for u in (adv.service_uuids or [])]
                if "clip" in name.lower() or SERVICE_UUID in uuids:
                    target = addr
                    with self._lock:
                        self.device_name = name or "Clip"
                        self.rssi = adv.rssi
                    break
        if not target:
            raise RuntimeError("No advertising Clip found on local PC Bluetooth (may be connected to Spark).")

        decoder = _PyAvOpusDecoder()
        phrase_buf = _LocalPhraseBuffer(silence_seconds=silence_seconds)
        resp_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        resp_buf = bytearray()
        loop = asyncio.get_running_loop()

        def _on_resp(_sender: Any, data: bytearray) -> None:
            resp_buf.extend(data)
            try:
                txt = resp_buf.decode("utf-8").strip()
                if txt.startswith("{") and txt.endswith("}"):
                    obj = json.loads(txt)
                    resp_buf.clear()
                    if isinstance(obj, dict) and "ok" in obj:
                        loop.call_soon_threadsafe(resp_queue.put_nowait, obj)
            except Exception:
                if len(resp_buf) > 4096:
                    resp_buf.clear()

        def _on_file(_sender: Any, data: bytearray) -> None:
            if not data:
                return
            ftype = data[0]
            if ftype == FRAME_STREAM_DATA and len(data) >= 5:
                _seq, plen = struct.unpack_from("<HH", data, 1)
                payload = bytes(data[5 : 5 + plen])
                try:
                    pcm = decoder.decode(payload)
                    done = phrase_buf.feed(pcm, time.time())
                    if done and done["voiced_seconds"] >= 0.18 and self._on_phrase:
                        done["wav_bytes"] = _pcm16_to_wav(done["pcm"])
                        threading.Thread(target=self._on_phrase, args=(done,), daemon=True).start()
                except Exception:
                    pass
            elif ftype == FRAME_STREAM_END:
                done = phrase_buf.flush("stream_end")
                if done and done["voiced_seconds"] >= 0.18 and self._on_phrase:
                    done["wav_bytes"] = _pcm16_to_wav(done["pcm"])
                    threading.Thread(target=self._on_phrase, args=(done,), daemon=True).start()

        async with BleakClient(target, timeout=12.0) as client:
            with self._lock:
                self.connected = True
                self.address = target
            await client.start_notify(RESP_SEND_UUID, _on_resp)
            await client.start_notify(FILE_DATA_UUID, _on_file)

            async def send_at(cmd: str) -> dict[str, Any]:
                await client.write_gatt_char(CMD_RECV_UUID, cmd.encode("utf-8"))
                return await asyncio.wait_for(resp_queue.get(), timeout=6.0)

            res = await send_at("AT+START=rtc")
            sid = str((res.get("data") or {}).get("session") or res.get("session") or "")
            if not res.get("ok") or not sid:
                raise RuntimeError("Clip rejected local AT+START=rtc")
            dl = await send_at("AT+DOWNLOAD=" + sid)
            if not dl.get("ok"):
                raise RuntimeError("Clip rejected local AT+DOWNLOAD")
            with self._lock:
                self.streaming = True
            while not self._stop_ev.is_set() and client.is_connected:
                await asyncio.sleep(0.1)
            try:
                if client.is_connected:
                    await send_at("AT+STOP")
            except Exception:
                pass
        with self._lock:
            self.connected = False
            self.streaming = False
