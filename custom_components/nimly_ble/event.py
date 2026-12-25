"""Fires on every unlock, also when the same person unlocks twice in a row."""
from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import NimlyConfigEntry
from .entity import NimlyEntity, unlock_attributes


async def async_setup_entry(
    hass: HomeAssistant, entry: NimlyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    if entry.runtime_data.zigbee_lock:
        async_add_entities([UnlockEvent(entry.runtime_data, "unlock_event")])


class UnlockEvent(NimlyEntity, EventEntity):
    _attr_translation_key = "unlock"
    _attr_event_types = ["unlocked"]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, self._lock.unlock_signal, self._unlocked))

    @callback
    def _unlocked(self) -> None:
        unlock = self._lock.last_unlock
        assert unlock is not None
        self._trigger_event("unlocked", {"name": unlock.name, **(unlock_attributes(unlock) or {})})
        self.async_write_ha_state()
