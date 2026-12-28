"""Speech-to-text on Spark's GPU Whisper through PineSpeak, for the Nabu Voice PE.

Audio is transcribed once while the speaker pauses, so when listening ends the
words are usually ready. If PineSpeak cannot answer, the previous Wyoming
Whisper transcribes the same audio.
"""
from __future__ import annotations

import array
import asyncio
import logging
import math
import sys
import time
from collections.abc import AsyncIterable
from typing import Any

from aiohttp import ClientError, ClientTimeout

from homeassistant.components import stt
from homeassistant.components.assist_pipeline import pipeline as assist_pipeline_mod
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

_LOGGER = logging.getLogger(__name__)

ENTITY_ID = "stt.pinespeak_gpu"
REPLACES = "stt.faster_whisper"
TRANSCRIBE_URL = "http://127.0.0.1:8179/api/v1/pinespeak/dictations/transcribe"
FALLBACK_HOST, FALLBACK_PORT = "127.0.0.1", 10300
RATE = 16000
FRAME_BYTES = 640  # 20 ms, 16-bit mono
PAUSE_FRAMES = 20  # 0.4 s of quiet starts an early transcription
MAX_AUDIO_BYTES = 90 * RATE * 2


def frame_level(frame: bytes) -> float:
    """RMS of one little-endian 16-bit frame."""
    samples = array.array("h", frame[: len(frame) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return math.sqrt(sum(v * v for v in samples) / len(samples)) if samples else 0.0


class PauseTracker:
    """Decides when an early transcription is worthwhile and still valid.

    Quiet is judged against the room's own noise floor. Anything that might be
    speech after the early copy makes it stale, so no words can be dropped.
    """

    def __init__(self) -> None:
        self.levels: list[float] = []
        self._pending = b""
        self._quiet = 0
        self._heard = False
        self.snapshot_frames = 0

    def threshold(self) -> float:
        ordered = sorted(self.levels[-1500:])
        floor = ordered[len(ordered) // 10] if ordered else 0.0
        return max(60.0, floor * 2.0)

    def feed(self, chunk: bytes) -> bool:
        """Return True when a pause just became long enough to transcribe early."""
        data = self._pending + chunk
        usable = len(data) // FRAME_BYTES * FRAME_BYTES
        self._pending = data[usable:]
        due = False
        for start in range(0, usable, FRAME_BYTES):
            level = frame_level(data[start : start + FRAME_BYTES])
            self.levels.append(level)
            if len(self.levels) < 10:
                continue
            if level > self.threshold():
                self._quiet, self._heard = 0, True
            else:
                self._quiet += 1
                if self._quiet == PAUSE_FRAMES and self._heard:
                    due, self._heard = True, False
        if due:
            self.snapshot_frames = len(self.levels)
        return due

    def still_valid(self) -> bool:
        """True only when nothing after the early copy could have been speech."""
        limit = self.threshold()
        return self.snapshot_frames > 0 and all(v <= limit for v in self.levels[self.snapshot_frames :])


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([PineSpeakSpeechToText(entry)])


class PineSpeakSpeechToText(stt.SpeechToTextEntity):
    """GPU Whisper large-v3-turbo with PineSpeak's learned spellings."""

    _attr_name = "PineSpeak GPU"
    supported_languages = ["en"]
    supported_formats = [stt.AudioFormats.WAV]
    supported_codecs = [stt.AudioCodecs.PCM]
    supported_bit_rates = [stt.AudioBitRates.BITRATE_16]
    supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
    supported_channels = [stt.AudioChannels.CHANNEL_MONO]

    def __init__(self, entry: ConfigEntry) -> None:
        self._controller = entry.runtime_data.nabu_dictation
        self._attr_unique_id = f"{entry.entry_id}_pinespeak_gpu_stt"
        self.entity_id = ENTITY_ID

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.hass.async_create_task(self._use_in_pipelines())

    async def _use_in_pipelines(self) -> None:
        """Point pipelines that used the CPU Whisper at this engine; others are left alone."""
        try:
            for pipe in assist_pipeline_mod.async_get_pipelines(self.hass):
                if pipe.stt_engine == REPLACES:
                    await assist_pipeline_mod.async_update_pipeline(
                        self.hass, pipe, stt_engine=self.entity_id, stt_language="en"
                    )
                    _LOGGER.info("Pipeline %s now uses %s", pipe.name, self.entity_id)
        except Exception:
            _LOGGER.exception("Could not switch voice pipelines to %s", self.entity_id)

    async def _transcribe(self, pcm: bytes) -> str:
        token = await self._controller._async_read_token()
        async with async_get_clientsession(self.hass).post(
            TRANSCRIBE_URL,
            data=pcm,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"},
            timeout=ClientTimeout(total=20),
        ) as resp:
            resp.raise_for_status()
            return str((await resp.json())["text"]).strip()

    async def _fallback(self, pcm: bytes) -> str:
        from wyoming.asr import Transcribe, Transcript
        from wyoming.audio import AudioChunk, AudioStart, AudioStop
        from wyoming.client import AsyncTcpClient

        fmt: dict[str, Any] = {"rate": RATE, "width": 2, "channels": 1}
        async with AsyncTcpClient(FALLBACK_HOST, FALLBACK_PORT) as client:
            await client.write_event(Transcribe(language="en").event())
            await client.write_event(AudioStart(**fmt).event())
            for start in range(0, len(pcm), 8192):
                await client.write_event(AudioChunk(audio=pcm[start : start + 8192], **fmt).event())
            await client.write_event(AudioStop().event())
            while (event := await client.read_event()) is not None:
                if Transcript.is_type(event.type):
                    return Transcript.from_event(event).text.strip()
        raise OSError("Wyoming Whisper closed the connection")

    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> stt.SpeechResult:
        audio = bytearray()
        tracker = PauseTracker()
        early: asyncio.Task[str] | None = None
        try:
            async for chunk in stream:
                if len(audio) < MAX_AUDIO_BYTES:
                    audio.extend(chunk)
                    # One request at a time: a cancelled one would still use the GPU.
                    if tracker.feed(chunk):
                        if early is None or early.done():
                            if early is not None:
                                early.exception()
                            early = self.hass.async_create_task(self._transcribe(bytes(audio)))
                        else:
                            tracker.snapshot_frames = 0
            ended = time.monotonic()
            text: str | None = None
            engine = "gpu-large-v3-turbo"
            if early is not None and tracker.still_valid():
                try:
                    text = await early
                    engine = "gpu-large-v3-turbo-early"
                except (ClientError, TimeoutError, KeyError, ValueError):
                    text = None
            if text is None:
                try:
                    text = await self._transcribe(bytes(audio))
                except (ClientError, TimeoutError, KeyError, ValueError) as err:
                    _LOGGER.warning("PineSpeak GPU speech unavailable (%s); using CPU Whisper", err)
                    text = await self._fallback(bytes(audio))
                    engine = "wyoming-whisper"
            took = (time.monotonic() - ended) * 1000
            self._controller.last_asr = (time.monotonic(), took, engine)
            _LOGGER.info("Nabu speech ready %.0f ms after listening ended (%s)", took, engine)
            return stt.SpeechResult(text, stt.SpeechResultState.SUCCESS)
        except Exception:
            _LOGGER.exception("Nabu speech-to-text failed")
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        finally:
            if early is not None and not early.done():
                early.cancel()
