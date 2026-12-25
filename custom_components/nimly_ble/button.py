"""Buttons for Nimly BLE locks."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import NimlyConfigEntry
from .entity import NimlyEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: NimlyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    if entry.runtime_data.enrollment:
        async_add_entities([RefreshBatteryButton(entry.runtime_data, "refresh_battery")])


class RefreshBatteryButton(NimlyEntity, ButtonEntity):
    _attr_translation_key = "refresh_battery"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self) -> None:
        await self._lock.async_refresh_battery()
