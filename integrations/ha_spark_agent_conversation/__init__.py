from __future__ import annotations

import json
from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ACTIVE_PROMPT,
    CONF_PROMPT_LIBRARY,
    DEFAULT_PROMPTS,
    DOMAIN,
    parse_prompt_library,
)
from .nabu_dictation import NabuDictationController

PLATFORMS = [
    Platform.CONVERSATION,
    Platform.SELECT,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.STT,
]


class PromptManager:
    """Manage persisted system-prompt presets and Nabu PineLink dictation mode."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self._listeners: set[Callable[[], None]] = set()
        self.nabu_dictation = NabuDictationController(hass, entry)
        self._load()

    def _load(self) -> None:
        raw_library = self.entry.options.get(
            CONF_PROMPT_LIBRARY,
            json.dumps(DEFAULT_PROMPTS),
        )

        try:
            self.prompts = parse_prompt_library(raw_library)
        except (ValueError, TypeError, json.JSONDecodeError):
            self.prompts = list(DEFAULT_PROMPTS)

        names = self.names
        requested = str(
            self.entry.options.get(CONF_ACTIVE_PROMPT, names[0])
        )

        self.active_name = requested if requested in names else names[0]

    @property
    def names(self) -> list[str]:
        return [item["name"] for item in self.prompts]

    @property
    def active_prompt(self) -> str:
        for item in self.prompts:
            if item["name"] == self.active_name:
                return item["prompt"]

        return self.prompts[0]["prompt"]

    def add_listener(
        self,
        callback: Callable[[], None],
    ) -> Callable[[], None]:
        self._listeners.add(callback)

        def remove_listener() -> None:
            self._listeners.discard(callback)

        return remove_listener

    def _notify(self) -> None:
        for callback in list(self._listeners):
            callback()

    async def async_select(self, name: str) -> None:
        if name not in self.names:
            return

        self.active_name = name

        options = dict(self.entry.options)
        options[CONF_ACTIVE_PROMPT] = name

        self.hass.config_entries.async_update_entry(
            self.entry,
            options=options,
        )

        self._notify()

    async def async_previous(self) -> None:
        names = self.names
        index = names.index(self.active_name)
        await self.async_select(names[(index - 1) % len(names)])

    async def async_next(self) -> None:
        names = self.names
        index = names.index(self.active_name)
        await self.async_select(names[(index + 1) % len(names)])


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> bool:
    """Set up Spark Agent Conversation."""
    manager = PromptManager(hass, entry)
    entry.runtime_data = manager
    await manager.nabu_dictation.async_start()

    await hass.config_entries.async_forward_entry_setups(
        entry,
        PLATFORMS,
    )
    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> bool:
    """Unload Spark Agent Conversation."""
    manager: PromptManager | None = getattr(entry, "runtime_data", None)
    if manager is not None:
        await manager.nabu_dictation.async_stop()
    return await hass.config_entries.async_unload_platforms(
        entry,
        PLATFORMS,
    )
