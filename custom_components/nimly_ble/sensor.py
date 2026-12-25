"""Battery sensor for Nimly BLE locks."""
from __future__ import annotations

import logging

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_ADDRESS, CONF_NAME, DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([NimlyBatterySensor(entry)])


class NimlyBatterySensor(SensorEntity):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "%"
    _attr_has_entity_name = True
    _attr_name = "Battery"

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.data[CONF_ADDRESS]}_battery"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.data[CONF_ADDRESS])},
            "name": entry.data.get(CONF_NAME, "Nimly Lock"),
            "manufacturer": "Onesti Products AS",
            "model": "Nimly Code PRO",
        }

    async def async_added_to_hass(self) -> None:
        @callback
        def _handle_update(event: Event) -> None:
            if event.data.get("entry_id") != self._entry.entry_id:
                return
            self._attr_native_value = event.data.get("percent")
            self.async_write_ha_state()

        self.async_on_remove(
            self.hass.bus.async_listen(f"{DOMAIN}_battery_update", _handle_update)
        )
