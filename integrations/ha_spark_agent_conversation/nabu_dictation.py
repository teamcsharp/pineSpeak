"""Nabu Voice PE triple-press PineLink dictation mode controller."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import ClientError

from homeassistant.components import conversation
from homeassistant.components.assist_pipeline import pipeline as assist_pipeline_mod
from homeassistant.components.assist_pipeline import vad as assist_vad_mod
from homeassistant.components.esphome import assist_satellite as esphome_sat_mod
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event

_LOGGER = logging.getLogger(__name__)

CONF_NABU_DICTATION_MODE = "nabu_dictation_mode"
CONF_PRIOR_VAD_SENSITIVITY = "nabu_prior_vad_sensitivity"
NABU_BUTTON_ENTITY = "event.home_assistant_voice_09f8a8_button_press"
NABU_SATELLITE_ENTITY = "assist_satellite.home_assistant_voice_09f8a8_assist_satellite"
NABU_LED_ENTITY = "light.home_assistant_voice_09f8a8_led_ring"
NABU_VAD_SELECT_ENTITY = "select.home_assistant_voice_09f8a8_finished_speaking_detection"
DEFAULT_NABU_DEVICE_ID = "a1bd33cc8ed13ad7fe50ef34d9e1955d"
PINESPEAK_URL = "http://127.0.0.1:8179"
PINESPEAK_TOKEN_PATH = Path("/config/.pinespeak_nabu.token")
DICTATION_LED_RGB = [34, 211, 138]  # PineLink emerald green
DICTATION_LED_BRIGHTNESS = 180

# Dictation mode dead-air tolerance:
# Double the silence wait before cutting to transcription + allow slightly more
# natural breathing/dead-air pauses and up to 60s continuous dictation.
DICTATION_SILENCE_MULTIPLIER = 2.0
DICTATION_MIN_SILENCE_SECONDS = 2.0
DICTATION_IN_COMMAND_SPEECH_THRESHOLD = 0.38
DICTATION_RESET_SECONDS = 1.6
DICTATION_TIMEOUT_SECONDS = 60.0

_ORIG_SEGMENTER_CLS = assist_vad_mod.VoiceCommandSegmenter
_ORIG_ABORT_PIPELINE = esphome_sat_mod.EsphomeAssistSatellite._abort_pipeline


class NabuDictationController:
    """Switches the desk Nabu Voice PE between Assistant Mode and PineLink Dictation Mode.

    - Triple-pressing the physical Nabu button toggles dictation mode on/off.
    - While dictation mode is active:
      * Switches Voice PE finished-speaking detection to "relaxed" and doubles
        the VAD silence cutoff (min 2.0s, ~2.5s when relaxed) with gentler
        mid-sentence dead-air tolerance and a 60s utterance cap.
      * Single-pressing and speaking sends transcribed speech directly to
        PineSpeak/PineLink for history + active-PC text-box injection, bypassing
        the Spark Agent LLM and staying silent.
      * Keeps the Nabu LED ring glowing PineLink emerald green.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.enabled: bool = bool(entry.options.get(CONF_NABU_DICTATION_MODE, False))
        self.prior_vad_option: str = str(entry.options.get(CONF_PRIOR_VAD_SENSITIVITY, "default") or "default")
        self._listeners: set[Callable[[], None]] = set()
        self._unsubs: list[Callable[[], None]] = []
        self._last_toggle_mono: float = 0.0
        self._token_cache: str | None = None
        # (finished_monotonic, wait_ms, engine) from stt.py for the latency profiler.
        self.last_asr: tuple[float, float, str] | None = None
        self._led_refresh_task: asyncio.Task | None = None
        self._vad_patched: bool = False
        self._abort_patched: bool = False
        self._graceful_task_ids: set[int] = set()

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                _LOGGER.debug("Nabu dictation listener error", exc_info=True)

    async def _async_read_token(self) -> str:
        if self._token_cache:
            return self._token_cache

        def _load() -> str:
            if PINESPEAK_TOKEN_PATH.is_file():
                return PINESPEAK_TOKEN_PATH.read_text(encoding="utf-8").strip()
            return ""

        try:
            tok = await self.hass.async_add_executor_job(_load)
            if tok:
                self._token_cache = tok
                return tok
        except OSError as err:
            _LOGGER.warning("Could not read PineSpeak Nabu token: %s", err)
        return ""

    def _nabu_device_id(self) -> str:
        try:
            reg = er.async_get(self.hass)
            ent = reg.async_get(NABU_SATELLITE_ENTITY)
            if ent and ent.device_id:
                return ent.device_id
        except Exception:
            pass
        return DEFAULT_NABU_DEVICE_ID

    def should_intercept(self, user_input: conversation.ConversationInput) -> bool:
        """Return True when this utterance came from the Nabu in dictation mode."""
        if not self.enabled:
            return False
        dev_id = getattr(user_input, "device_id", None)
        nabu_dev = self._nabu_device_id()
        if dev_id:
            return dev_id == nabu_dev
        sat_state = self.hass.states.get(NABU_SATELLITE_ENTITY)
        if sat_state and sat_state.state in ("listening", "processing", "responding"):
            return True
        return False

    def _install_vad_hook(self) -> None:
        """Extend Assist VAD silence tolerance only while Nabu dictation mode is active."""
        if self._vad_patched:
            return
        controller = self

        def _segmenter_factory(*args: Any, **kwargs: Any):
            if controller.enabled:
                base_silence = kwargs.get("silence_seconds")
                if base_silence is None:
                    base_silence = 1.25
                kwargs["silence_seconds"] = max(
                    DICTATION_MIN_SILENCE_SECONDS,
                    round(float(base_silence) * DICTATION_SILENCE_MULTIPLIER, 2),
                )
                kwargs.setdefault(
                    "in_command_speech_threshold",
                    DICTATION_IN_COMMAND_SPEECH_THRESHOLD,
                )
                kwargs.setdefault("reset_seconds", DICTATION_RESET_SECONDS)
                kwargs.setdefault("timeout_seconds", DICTATION_TIMEOUT_SECONDS)
            return _ORIG_SEGMENTER_CLS(*args, **kwargs)

        assist_pipeline_mod.VoiceCommandSegmenter = _segmenter_factory  # type: ignore[assignment]
        self._vad_patched = True

    def _uninstall_vad_hook(self) -> None:
        if self._vad_patched:
            assist_pipeline_mod.VoiceCommandSegmenter = _ORIG_SEGMENTER_CLS
            self._vad_patched = False

    def _install_abort_to_transcribe_hook(self) -> None:
        """Convert 2nd button press during dictation from cancel -> immediate transcribe.

        On Home Assistant Voice PE, pressing the button a second time while listening
        sends VoiceAssistantRequest(start=False) with abort=True, which normally
        calls EsphomeAssistSatellite._abort_pipeline() and cancels STT. In dictation
        mode we instead end the audio stream cleanly (_stop_pipeline), flushing all
        captured audio immediately into Whisper -> PineSpeak -> active PC paste with
        0 ms silence wait.
        """
        if self._abort_patched:
            return
        controller = self

        def _abort_or_transcribe(sat: Any) -> None:
            task = getattr(sat, "_pipeline_task", None)
            if (
                controller.enabled
                and getattr(sat, "_is_running", False)
                and getattr(sat, "entity_id", None) == NABU_SATELLITE_ENTITY
                and task is not None
                and not task.done()
            ):
                sat_state = controller.hass.states.get(NABU_SATELLITE_ENTITY)
                if sat_state is not None and sat_state.state in ("listening", "processing"):
                    tid = id(task)
                    if tid not in controller._graceful_task_ids:
                        controller._graceful_task_ids.add(tid)
                        if len(controller._graceful_task_ids) > 64:
                            controller._graceful_task_ids = {tid}
                        _LOGGER.info(
                            "Nabu dictation 2nd button press -> flushing audio straight to transcription"
                        )
                        sat._stop_pipeline()
                    return
            _ORIG_ABORT_PIPELINE(sat)

        esphome_sat_mod.EsphomeAssistSatellite._abort_pipeline = _abort_or_transcribe  # type: ignore[method-assign]
        self._abort_patched = True

    def _uninstall_abort_to_transcribe_hook(self) -> None:
        if self._abort_patched:
            esphome_sat_mod.EsphomeAssistSatellite._abort_pipeline = _ORIG_ABORT_PIPELINE  # type: ignore[method-assign]
            self._abort_patched = False

    async def _apply_vad_select(self, dictation_on: bool) -> None:
        """Switch Nabu finished-speaking detection to relaxed in dictation mode, restore on exit."""
        st = self.hass.states.get(NABU_VAD_SELECT_ENTITY)
        if st is None:
            return
        options = st.attributes.get("options") or []
        try:
            if dictation_on:
                cur = st.state
                if cur in ("default", "aggressive") and cur != self.prior_vad_option:
                    self.prior_vad_option = cur
                    entry_opts = dict(self.entry.options)
                    entry_opts[CONF_PRIOR_VAD_SENSITIVITY] = cur
                    self.hass.config_entries.async_update_entry(self.entry, options=entry_opts)
                if "relaxed" in options and st.state != "relaxed":
                    await self.hass.services.async_call(
                        "select",
                        "select_option",
                        {"entity_id": NABU_VAD_SELECT_ENTITY, "option": "relaxed"},
                        blocking=False,
                    )
            else:
                restore = self.prior_vad_option if self.prior_vad_option in options else "default"
                if restore in options and st.state != restore:
                    await self.hass.services.async_call(
                        "select",
                        "select_option",
                        {"entity_id": NABU_VAD_SELECT_ENTITY, "option": restore},
                        blocking=False,
                    )
        except Exception as err:
            _LOGGER.debug("Could not update Nabu finished-speaking sensitivity: %s", err)

    async def async_start(self) -> None:
        """Attach Home Assistant event listeners for Nabu button & satellite state."""
        self._install_vad_hook()
        self._install_abort_to_transcribe_hook()
        self._unsubs.append(
            async_track_state_change_event(
                self.hass, [NABU_BUTTON_ENTITY], self._handle_button_state_change
            )
        )
        self._unsubs.append(
            async_track_state_change_event(
                self.hass, [NABU_SATELLITE_ENTITY], self._handle_satellite_state_change
            )
        )
        self.hass.async_create_task(self._sync_mode_to_pinespeak(self.enabled))
        if self.enabled:
            self.hass.async_create_task(self._apply_vad_select(True))
            self._schedule_led_refresh(1.0)
        _LOGGER.info(
            "Nabu triple-press dictation controller active (mode=%s)",
            "dictation" if self.enabled else "assistant",
        )

    async def async_stop(self) -> None:
        self._uninstall_vad_hook()
        self._uninstall_abort_to_transcribe_hook()
        for unsub in self._unsubs:
            try:
                unsub()
            except Exception:
                pass
        self._unsubs.clear()
        if self._led_refresh_task and not self._led_refresh_task.done():
            self._led_refresh_task.cancel()

    @callback
    def _handle_button_state_change(self, event: Event) -> None:
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in ("unknown", "unavailable"):
            return
        if old_state is None or old_state.state == new_state.state:
            return
        event_type = new_state.attributes.get("event_type")
        if event_type != "triple_press":
            return
        now = time.monotonic()
        if now - self._last_toggle_mono < 0.8:
            return
        self._last_toggle_mono = now
        target = not self.enabled
        _LOGGER.info(
            "Nabu triple_press detected -> switching to %s mode",
            "dictation" if target else "assistant",
        )
        self.hass.async_create_task(self.async_set_mode(target, announce=True))

    @callback
    def _handle_satellite_state_change(self, event: Event) -> None:
        if not self.enabled:
            return
        new_state = event.data.get("new_state")
        if new_state is not None and new_state.state == "idle":
            self._schedule_led_refresh(0.5)

    def _schedule_led_refresh(self, delay_s: float) -> None:
        if self._led_refresh_task and not self._led_refresh_task.done():
            self._led_refresh_task.cancel()

        async def _run() -> None:
            try:
                await asyncio.sleep(delay_s)
                if self.enabled:
                    await self._set_led(True)
            except asyncio.CancelledError:
                pass
            except Exception:
                _LOGGER.debug("Nabu LED refresh failed", exc_info=True)

        self._led_refresh_task = self.hass.async_create_task(_run())

    async def _set_led(self, dictation_on: bool) -> None:
        if not self.hass.states.get(NABU_LED_ENTITY):
            return
        try:
            if dictation_on:
                await self.hass.services.async_call(
                    "light",
                    "turn_on",
                    {
                        "entity_id": NABU_LED_ENTITY,
                        "rgb_color": DICTATION_LED_RGB,
                        "brightness": DICTATION_LED_BRIGHTNESS,
                    },
                    blocking=False,
                )
            else:
                await self.hass.services.async_call(
                    "light",
                    "turn_off",
                    {"entity_id": NABU_LED_ENTITY},
                    blocking=False,
                )
        except Exception as err:
            _LOGGER.debug("Could not update Nabu LED ring: %s", err)

    async def _announce(self, message: str) -> None:
        if not self.hass.states.get(NABU_SATELLITE_ENTITY):
            return
        try:
            await self.hass.services.async_call(
                "assist_satellite",
                "announce",
                {
                    "entity_id": NABU_SATELLITE_ENTITY,
                    "message": message,
                },
                blocking=False,
            )
        except Exception as err:
            _LOGGER.debug("Could not announce Nabu mode change: %s", err)

    async def _sync_mode_to_pinespeak(self, enabled: bool) -> None:
        token = await self._async_read_token()
        if not token:
            return
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(
                f"{PINESPEAK_URL}/api/v1/pinespeak/nabu/mode",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={
                    "mode": "dictation" if enabled else "assistant",
                    "device_id": "Nabu_09f8a8",
                },
                timeout=4,
            ) as resp:
                if resp.status >= 300:
                    _LOGGER.warning("PineSpeak nabu/mode returned HTTP %s", resp.status)
        except (ClientError, TimeoutError) as err:
            _LOGGER.warning("Could not notify PineSpeak of Nabu mode: %s", err)

    async def async_set_mode(self, enabled: bool, *, announce: bool = False) -> None:
        self.enabled = bool(enabled)
        options = dict(self.entry.options)
        options[CONF_NABU_DICTATION_MODE] = self.enabled
        self.hass.config_entries.async_update_entry(self.entry, options=options)
        self._notify()

        await self._apply_vad_select(self.enabled)
        await self._sync_mode_to_pinespeak(self.enabled)
        await self._set_led(self.enabled)
        if announce:
            await self._announce("Dictation mode." if self.enabled else "Assistant mode.")
            if self.enabled:
                self._schedule_led_refresh(2.6)

    async def async_send_dictation(self, text: str) -> tuple[bool, str | None]:
        """Deliver spoken text straight to PineSpeak for history + active-PC injection."""
        token = await self._async_read_token()
        if not token:
            return False, "PineSpeak Nabu token file is missing."
        session = async_get_clientsession(self.hass)
        payload = {
            "text": text,
            "source": "nabu",
            "device_id": "Nabu_09f8a8",
            "inject": True,
            "asr_model": "wyoming-whisper",
        }
        if self.last_asr and time.monotonic() - self.last_asr[0] < 5:
            payload["asr_ms"] = round(self.last_asr[1], 1)
            payload["asr_model"] = self.last_asr[2]
            self.last_asr = None
        try:
            async with session.post(
                f"{PINESPEAK_URL}/api/v1/pinespeak/dictations/ingest",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=6,
            ) as resp:
                if resp.status >= 300:
                    body = await resp.text()
                    return False, f"HTTP {resp.status}: {body[:160]}"
                data = await resp.json()
                self._schedule_led_refresh(0.8)
                return True, data.get("target_pc")
        except (ClientError, TimeoutError, ValueError) as err:
            return False, str(err)[:160]
