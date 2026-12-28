"""Switch entity exposing Nabu PineLink Dictation Mode in Home Assistant."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PromptManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nabu Dictation Mode switch."""
    manager: PromptManager = entry.runtime_data
    async_add_entities([NabuDictationModeSwitch(entry, manager)])


class NabuDictationModeSwitch(SwitchEntity):
    """Toggle Nabu Voice PE between Assistant Mode and PineLink Dictation Mode."""

    _attr_has_entity_name = True
    _attr_name = "Nabu Dictation Mode"
    _attr_icon = "mdi:microphone-message"

    def __init__(self, entry: ConfigEntry, manager: PromptManager) -> None:
        self._entry = entry
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_nabu_dictation_mode"

    @property
    def is_on(self) -> bool:
        return bool(self._manager.nabu_dictation.enabled)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        nabu = self._manager.nabu_dictation
        return {"ready": nabu.ready, "not_ready_reason": nabu.not_ready_reason}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self._manager.nabu_dictation.add_listener(self.async_write_ha_state)
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.nabu_dictation.async_set_mode(True, announce=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.nabu_dictation.async_set_mode(False, announce=True)
