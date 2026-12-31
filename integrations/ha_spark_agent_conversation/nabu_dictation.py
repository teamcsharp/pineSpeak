"""Nabu Voice PE double-press PineLink dictation mode controller."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import ClientError

from homeassistant.components import conversation
from homeassistant.components.assist_pipeline import pipeline as assist_pipeline_mod
from homeassistant.components.assist_pipeline import vad as assist_vad_mod
from homeassistant.components.esphome import assist_satellite as esphome_sat_mod
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event

from .nabu_outbox import NabuOutbox
from .nabu_silence import DictationEnd

_LOGGER = logging.getLogger(__name__)

CONF_NABU_DICTATION_MODE = "nabu_dictation_mode"
CONF_PRIOR_VAD_SENSITIVITY = "nabu_prior_vad_sensitivity"
NABU_BUTTON_ENTITY = "event.home_assistant_voice_09f8a8_button_press"
NABU_SATELLITE_ENTITY = "assist_satellite.home_assistant_voice_09f8a8_assist_satellite"
NABU_LED_ENTITY = "light.home_assistant_voice_09f8a8_led_ring"
NABU_MUTE_ENTITY = "switch.home_assistant_voice_09f8a8_mute"
NABU_PLAYER_ENTITY = "media_player.home_assistant_voice_09f8a8_media_player"
NABU_VAD_SELECT_ENTITY = "select.home_assistant_voice_09f8a8_finished_speaking_detection"
DEFAULT_NABU_DEVICE_ID = "a1bd33cc8ed13ad7fe50ef34d9e1955d"
PINESPEAK_URL = "http://127.0.0.1:8179"
PINESPEAK_TOKEN_PATH = Path("/config/.pinespeak_nabu.token")
OUTBOX_PATH = Path("/config/.pinespeak_nabu_outbox")
OUTBOX_RETRY_SECONDS = 5.0
# Later than this the words go to history only: the user has moved on.
OUTBOX_INSERT_SECONDS = 15.0
DICTATION_LED_RGB = [34, 211, 138]  # PineLink emerald green
CASUAL_LED_RGB = [20, 145, 255]  # the blue of the desktop widget during casual speak, as deep as lights need it
DICTATION_LED_BRIGHTNESS = 180  # at full volume; follows the volume down from there
DICTATION_LED_MIN_BRIGHTNESS = 64  # about the dimmest the ring can show clearly
# A press older than this is Home Assistant replaying the last one on reconnect.
PRESS_FRESH_SECONDS = 5.0
READY_CHECK_SECONDS = 1.0
NOT_READY_WORDS = {
    "pc": "Dictation is on, but your computer is not connected.",
    "locked": "Dictation is on, but your computer is locked.",
    "speech": "Dictation is on, but speech recognition is not running.",
    "muted": "Dictation is on, but the microphone is muted.",
}

# Dictation mode dead-air tolerance:
# Double the silence wait before cutting to transcription, each pause counted
# for itself (nabu_silence.py), and up to 5 minutes continuous dictation.
DICTATION_SILENCE_MULTIPLIER = 2.0
DICTATION_MIN_SILENCE_SECONDS = 2.0
DICTATION_TIMEOUT_SECONDS = 300.0

_ORIG_SEGMENTER_CLS = assist_vad_mod.VoiceCommandSegmenter
_ORIG_ABORT_PIPELINE = esphome_sat_mod.EsphomeAssistSatellite._abort_pipeline


class NabuDictationController:
    """Switches the desk Nabu Voice PE between Assistant Mode and PineLink Dictation Mode.

    - Double-pressing the physical Nabu button toggles dictation mode on/off.
    - Triple-pressing it opens the PineSpeak notebook on the active PC, in either mode.
    - While dictation mode is active:
      * Switches Voice PE finished-speaking detection to "relaxed" and doubles
        the VAD silence cutoff (min 2.0s, ~2.5s when relaxed) with gentler
        mid-sentence dead-air tolerance and a 5 minute utterance cap.
      * Single-pressing and speaking sends transcribed speech directly to
        PineSpeak/PineLink for history + active-PC text-box injection, bypassing
        the Spark Agent LLM and staying silent.
      * The LED ring is green only while every link up to the active PC answers.
        Green means: talk now, it lands in the text box.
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
        # The rule that ends the dictation of the moment, and how far into a
        # silence the computer begins to play music, if it does.
        self.end: DictationEnd | None = None
        self.music_from: float | None = None
        self._press_handled: str | None = None
        self.ready = False
        self.not_ready_reason: str | None = "starting"
        self._ready_streak = 0
        self._ready_task: asyncio.Task | None = None
        self._ready_wake = asyncio.Event()
        self.casual = False  # words go into the casual speak document
        self._led_wanted = DICTATION_LED_BRIGHTNESS
        self._led_resend = False
        # On-screen bubble: a turn starts when the button is pressed.
        self._activity_turn = 0
        self._activity_phase: str | None = None
        self._activity_tasks: set[asyncio.Task] = set()
        self.outbox = NabuOutbox(OUTBOX_PATH)
        self._outbox_lock = asyncio.Lock()
        self._outbox_busy: set[str] = set()
        self._outbox_task: asyncio.Task | None = None
        self._delivered: tuple[float, str] | None = None
        # Set by stt.py: turns kept audio into words.
        self.transcriber: Callable[[bytes], Awaitable[str]] | None = None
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
                silence = max(
                    DICTATION_MIN_SILENCE_SECONDS,
                    round(float(base_silence) * DICTATION_SILENCE_MULTIPLIER, 2),
                )
                controller.end = DictationEnd(
                    silence, DICTATION_TIMEOUT_SECONDS, controller.report_pause, lambda: controller.music_from
                )
                return controller.end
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
        self._outbox_task = self.hass.async_create_background_task(
            self._outbox_loop(), "pinespeak_nabu_outbox"
        )
        self.hass.async_create_task(self._sync_mode_to_pinespeak(self.enabled))
        if self.enabled:
            self.hass.async_create_task(self._apply_vad_select(True))
        self._ready_task = self.hass.async_create_background_task(
            self._ready_loop(), "pinespeak_nabu_ready"
        )
        self._unsubs.append(
            self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._handle_stop)
        )
        _LOGGER.info(
            "Nabu button controller active (mode=%s)",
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
        if self._outbox_task and not self._outbox_task.done():
            self._outbox_task.cancel()
        await self._handle_stop()

    async def _handle_stop(self, _event: Event | None = None) -> None:
        """Nothing is checked from here on, so the ring must not stay lit."""
        if self._ready_task and not self._ready_task.done():
            self._ready_task.cancel()
        self.ready = False
        if self._led_is_ours():
            await self._set_led(False)

    def _is_new_press(self, pressed_at: str) -> bool:
        """The state of a button is the time of its last press, and it comes back
        after every reconnect. Taking that for a press switched the mode by itself."""
        if pressed_at == self._press_handled:
            return False
        try:
            age = time.time() - datetime.fromisoformat(pressed_at).timestamp()
        except ValueError:
            return False
        return abs(age) < PRESS_FRESH_SECONDS

    @callback
    def _handle_button_state_change(self, event: Event) -> None:
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in ("unknown", "unavailable"):
            return
        if old_state is None or old_state.state == new_state.state:
            return
        event_type = new_state.attributes.get("event_type")
        if event_type not in ("double_press", "triple_press") or not self._is_new_press(new_state.state):
            return
        self._press_handled = new_state.state
        if event_type == "triple_press":
            self.hass.async_create_task(self.async_open_notebook())
            return
        now = time.monotonic()
        if now - self._last_toggle_mono < 0.8:
            return
        self._last_toggle_mono = now
        target = not self.enabled
        _LOGGER.info(
            "Nabu double_press detected -> switching to %s mode",
            "dictation" if target else "assistant",
        )
        self.hass.async_create_task(self.async_set_mode(target, announce=True))

    async def async_open_notebook(self) -> None:
        """Ask PineSpeak to open the notebook on the PC in use."""
        token = await self._async_read_token()
        if not token:
            return
        try:
            async with async_get_clientsession(self.hass).post(
                f"{PINESPEAK_URL}/api/v1/pinespeak/nabu/notebook",
                headers={"Authorization": f"Bearer {token}"},
                timeout=4,
            ) as resp:
                if resp.status >= 300:
                    _LOGGER.warning("PineSpeak nabu/notebook returned HTTP %s", resp.status)
        except (ClientError, TimeoutError) as err:
            _LOGGER.warning("Could not open the PineSpeak notebook: %s", err)

    @callback
    def report_activity(self, phase: str) -> None:
        """Tell PineSpeak what the speaker is doing. Never delays or fails a dictation."""
        if not self.enabled:
            return
        if phase == "listening":
            self._activity_turn = max(self._activity_turn + 1, int(time.time() * 1000))
            self.end = None
        elif self._activity_phase not in ("listening", "transcribing"):
            return
        self._activity_phase = phase
        step: dict[str, Any] = {"phase": phase, "turn": self._activity_turn}
        if phase == "transcribing":
            step["ran_out"] = bool(self.end and self.end.finished)
        self._send_step(step)

    @callback
    def report_pause(self, quiet: float | None) -> None:
        """The speaker has been silent for so long, or speaks on (None)."""
        if not self.enabled or self._activity_phase != "listening":
            return
        step: dict[str, Any] = {"phase": "listening", "turn": self._activity_turn, "at": time.time()}
        if quiet is not None and self.end is not None:
            step.update(phase="pause", quiet=round(quiet, 2), silence=self.end.silence_seconds)
        self._send_step(step)

    def music_seconds(self) -> float:
        """How long music may have been in the last sound, after a silence that ran out."""
        if self.end is None or not self.end.finished or self.music_from is None:
            return 0.0
        return max(0.0, self.end.last_quiet - self.music_from)

    def _send_step(self, step: dict[str, Any]) -> None:
        async def _send() -> None:
            try:
                token = await self._async_read_token()
                if not token:
                    return
                async with async_get_clientsession(self.hass).post(
                    f"{PINESPEAK_URL}/api/v1/pinespeak/nabu/activity",
                    headers={"Authorization": f"Bearer {token}"},
                    json=step,
                    timeout=2,
                ) as resp:
                    if resp.status == 200:
                        music = (await resp.json()).get("music")
                        self.music_from = float(music) if isinstance(music, (int, float)) else None
            except (ClientError, TimeoutError, ValueError) as err:
                _LOGGER.debug("Could not report Nabu activity: %s", err)

        task = self.hass.async_create_task(_send())
        self._activity_tasks.add(task)
        task.add_done_callback(self._activity_tasks.discard)

    @callback
    def _handle_satellite_state_change(self, event: Event) -> None:
        if not self.enabled:
            return
        new_state = event.data.get("new_state")
        if new_state is not None and new_state.state == "listening":
            old_state = event.data.get("old_state")
            if old_state is None or old_state.state != "listening":
                self.report_activity("listening")
        if new_state is not None and new_state.state == "idle":
            if self._activity_phase == "listening":
                self.report_activity("empty")  # cancelled before any words
            self._led_resend = True  # the ring's own animation has just ended

    def _led_is_green(self) -> bool:
        return self._led_is(DICTATION_LED_RGB)

    def _led_is_ours(self) -> bool:
        return self._led_is(DICTATION_LED_RGB) or self._led_is(CASUAL_LED_RGB)

    def _led_is(self, colour: list[int]) -> bool:
        state = self.hass.states.get(NABU_LED_ENTITY)
        rgb = state.attributes.get("rgb_color") if state and state.state == "on" else None
        if not rgb or not max(rgb):
            return False
        shown = [c * 255 / max(rgb) for c in rgb]
        wanted = [c * 255 / max(colour) for c in colour]
        return all(abs(a - b) < 30 for a, b in zip(shown, wanted))

    def _led_brightness(self) -> int:
        player = self.hass.states.get(NABU_PLAYER_ENTITY)
        volume = player.attributes.get("volume_level") if player else None
        if not isinstance(volume, (int, float)):
            return self._led_wanted  # not reported right now: keep the last level
        span = DICTATION_LED_BRIGHTNESS - DICTATION_LED_MIN_BRIGHTNESS
        return round(DICTATION_LED_MIN_BRIGHTNESS + span * min(1.0, max(0.0, volume)))

    def _led_level_is_off(self) -> bool:
        """True once the dial has settled on a volume the ring does not show yet.

        The speaker draws the volume on the same lights while the dial turns."""
        wanted, before = self._led_brightness(), self._led_wanted
        self._led_wanted = wanted
        state = self.hass.states.get(NABU_LED_ENTITY)
        shown = state.attributes.get("brightness") if state else None
        return wanted == before and shown is not None and abs(shown - wanted) > 3

    async def _check_ready(self) -> str | None:
        """None when words spoken now would reach the text box, else what is missing."""
        if not self.enabled:
            return "assistant"
        satellite = self.hass.states.get(NABU_SATELLITE_ENTITY)
        if satellite is None or satellite.state in ("unknown", "unavailable"):
            return "speaker"
        mute = self.hass.states.get(NABU_MUTE_ENTITY)
        if mute is not None and mute.state == "on":
            return "muted"
        token = await self._async_read_token()
        if not token:
            return "token"
        try:
            async with async_get_clientsession(self.hass).get(
                f"{PINESPEAK_URL}/api/v1/pinespeak/nabu/ready",
                headers={"Authorization": f"Bearer {token}"},
                timeout=2.5,
            ) as resp:
                if resp.status != 200:
                    return "pinespeak"
                data = await resp.json()
        except (ClientError, TimeoutError, ValueError):
            return "pinespeak"
        self.casual = data.get("casual") is True
        if data.get("ready") is True:
            return None
        reason = str(data.get("reason") or "pinespeak")
        if reason == "mode" and self.enabled:
            await self._sync_mode_to_pinespeak(True)
        return reason

    async def async_update_ready(self) -> None:
        """Lose green at the first failed check, gain it after two good ones."""
        reason = await self._check_ready()
        if not self.enabled:
            reason = "assistant"  # switched while the check was running
        self._ready_streak = 0 if reason else self._ready_streak + 1
        ready = self._ready_streak >= 2
        if reason is None and not ready:
            reason = "starting"
        if (ready, reason) != (self.ready, self.not_ready_reason):
            _LOGGER.info("Nabu dictation %s", "ready" if ready else f"not ready ({reason})")
            self.ready, self.not_ready_reason = ready, reason
            self._notify()
        satellite = self.hass.states.get(NABU_SATELLITE_ENTITY)
        if satellite is None or satellite.state != "idle":
            return  # the ring is showing listening, thinking or speaking
        right = self._led_is(CASUAL_LED_RGB if self.casual else DICTATION_LED_RGB)
        level_is_off = self._led_level_is_off()
        if ready and (self._led_resend or not right or level_is_off):
            self._led_resend = False
            await self._set_led(True)
        elif not ready and self._led_is_ours():
            await self._set_led(False)

    async def _ready_loop(self) -> None:
        while True:
            try:
                await self.async_update_ready()
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOGGER.exception("Nabu readiness check failed")
                self._ready_streak, self.ready = 0, False
                if self._led_is_ours():
                    await self._set_led(False)
            self._ready_wake.clear()
            try:
                await asyncio.wait_for(
                    self._ready_wake.wait(), READY_CHECK_SECONDS if self.ready else 0.5
                )
            except TimeoutError:
                pass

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
                        "rgb_color": CASUAL_LED_RGB if self.casual else DICTATION_LED_RGB,
                        "brightness": self._led_brightness(),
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
        self._ready_wake.set()  # the ring follows the check, not the switch
        if announce:
            message = "Assistant mode."
            if self.enabled:
                missing = await self._check_ready()
                message = NOT_READY_WORDS.get(missing, "Dictation is on, but not ready yet.") if missing else "Dictation mode."
            await self._announce(message)

    async def _outbox_call(self, method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        async with self._outbox_lock:
            return await self.hass.async_add_executor_job(lambda: method(*args, **kwargs))

    def new_utterance(self) -> str:
        key = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        self._outbox_busy.add(key)
        return key

    def release(self, key: str) -> None:
        """Whatever is still on disk now belongs to the retry loop."""
        self._outbox_busy.discard(key)

    def keep_audio(self, key: str, pcm: bytes, *, inject: bool) -> asyncio.Task:
        """Write the audio without delaying its transcription."""

        async def _keep() -> None:
            try:
                await self._outbox_call(self.outbox.add, key, pcm, inject=inject)
            except OSError:
                _LOGGER.exception("Could not keep Nabu audio on disk")

        return self.hass.async_create_task(_keep())

    async def async_deliver(self, key: str, text: str, *, inject: bool) -> bool:
        """Hand the words to PineSpeak; they stay on disk until it confirms them."""
        ok, detail = await self.async_send_dictation(text, dictation_id=key, inject=inject)
        try:
            if ok:
                await self._outbox_call(self.outbox.remove, key)
            else:
                _LOGGER.warning("Nabu words kept for retry: %s", detail)
                await self._outbox_call(self.outbox.set_text, key, text)
        except OSError:
            _LOGGER.exception("Could not update the Nabu outbox")
        if inject:
            # The assistant step that follows must not send these words again.
            self._delivered = (time.monotonic(), text.strip())
            if not ok:
                self._activity_phase = "transcribing"
                self.report_activity("failed")
        return ok

    def already_delivered(self, text: str) -> bool:
        done, self._delivered = self._delivered, None
        return bool(done and time.monotonic() - done[0] < 30 and done[1] == text.strip())

    async def async_discard(self, key: str) -> None:
        await self._outbox_call(self.outbox.remove, key)

    async def async_retry_outbox(self) -> None:
        for item in await self._outbox_call(self.outbox.entries):
            if item["id"] in self._outbox_busy:
                continue
            try:
                await self._retry_one(item)
            except asyncio.CancelledError:
                raise
            except FileNotFoundError:
                await self.async_discard(item["id"])  # neither words nor audio left
            except Exception as err:
                # One bad entry must not hold up the others.
                _LOGGER.debug("Nabu outbox will retry %s: %s", item["id"], err)

    async def _retry_one(self, item: dict[str, Any]) -> None:
        key, text = item["id"], item.get("text")
        if not text:
            if self.transcriber is None:
                return
            pcm = await self._outbox_call(self.outbox.audio, key)
            text = (await self.transcriber(pcm)).strip()
            if not text:
                await self.async_discard(key)  # two engines agree nothing was said
                return
            await self._outbox_call(self.outbox.set_text, key, text)
        fresh = time.time() - float(item.get("at") or 0) < OUTBOX_INSERT_SECONDS
        ok, detail = await self.async_send_dictation(
            text, dictation_id=key, inject=bool(item.get("inject")) and fresh
        )
        if not ok:
            raise OSError(detail)
        await self.async_discard(key)
        _LOGGER.info("Recovered Nabu words into PineSpeak history")

    async def _outbox_loop(self) -> None:
        while True:
            try:
                await self.async_retry_outbox()
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug("Nabu outbox will retry: %s", err)
            await asyncio.sleep(OUTBOX_RETRY_SECONDS)

    async def async_page_listens(self) -> bool:
        """True while someone dictates into the PineSpeak Notebook. Any doubt means no."""
        try:
            token = await self._async_read_token()
            async with async_get_clientsession(self.hass).get(
                f"{PINESPEAK_URL}/api/v1/pinespeak/nabu/page",
                headers={"Authorization": f"Bearer {token}"},
                timeout=1,
            ) as resp:
                return resp.status == 200 and (await resp.json()).get("listening") is True
        except (ClientError, TimeoutError, ValueError):
            return False

    async def async_send_dictation(
        self, text: str, *, dictation_id: str | None = None, inject: bool = True
    ) -> tuple[bool, str | None]:
        """Deliver spoken text straight to PineSpeak for history + active-PC injection."""
        token = await self._async_read_token()
        if not token:
            return False, "PineSpeak Nabu token file is missing."
        self._activity_phase = "sent"
        session = async_get_clientsession(self.hass)
        payload = {
            "text": text,
            "source": "nabu",
            "device_id": "Nabu_09f8a8",
            "inject": inject,
            "asr_model": "wyoming-whisper",
        }
        if dictation_id:
            payload["dictation_id"] = dictation_id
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
                return True, data.get("target_pc")
        except (ClientError, TimeoutError, ValueError) as err:
            return False, str(err)[:160]
