"""Shared base for Nimly BLE entities."""
from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import CONF_NAME, DOMAIN
from .lock_client import NimlyLock


class NimlyEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, lock: NimlyLock, key: str) -> None:
        self._lock = lock
        self._attr_unique_id = f"{lock.address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, lock.address)},
            connections={(CONNECTION_BLUETOOTH, lock.address)},
            name=lock.entry.data.get(CONF_NAME) or "Nimly Lock",
            manufacturer="Onesti Products AS",
            model="Nimly Code PRO",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._lock.signal, self.async_write_ha_state)
        )
