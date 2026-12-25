"""Sensors for Nimly BLE locks. None of them connects to the lock."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import NimlyConfigEntry
from .entity import NimlyEntity, unlock_attributes
from .lock_client import Unlock

SCAN_INTERVAL = timedelta(minutes=5)


async def async_setup_entry(
    hass: HomeAssistant, entry: NimlyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    lock = entry.runtime_data
    entities: list[SensorEntity] = [UsersSensor(lock, "users"), SignalSensor(lock, "signal")]
    if lock.enrollment:
        entities += [BatterySensor(lock, "battery"), LastResultSensor(lock, "last_result")]
    if lock.zigbee_lock:
        entities.append(LastUnlockSensor(lock, "last_unlocked_by"))
    async_add_entities(entities)


class BatterySensor(NimlyEntity, RestoreSensor):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> int | None:
        return self._lock.battery

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if self._lock.battery is None and last and isinstance(last.native_value, (int, float)):
            self._lock.battery = min(int(last.native_value), 100)


class UsersSensor(NimlyEntity, SensorEntity):
    _attr_translation_key = "users"
    _unrecorded_attributes = frozenset({"users"})

    @property
    def native_value(self) -> int:
        return len(self._lock.users)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "users": [
                {"type": kind, "slot": slot, "person": owner.person, "name": self._lock.owner_name(owner)}
                for (kind, slot), owner in sorted(self._lock.users.items())
            ],
            "has_key": self._lock.enrollment is not None,
            "zigbee_lock": self._lock.zigbee_lock,
        }


class LastUnlockSensor(NimlyEntity, RestoreSensor):
    _attr_translation_key = "last_unlocked_by"

    @property
    def native_value(self) -> str | None:
        return self._lock.last_unlock.name if self._lock.last_unlock else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return unlock_attributes(self._lock.last_unlock)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        at = dt_util.parse_datetime(str(last.attributes.get("at"))) if last else None
        if self._lock.last_unlock is None and last and at:
            get = last.attributes.get
            self._lock.last_unlock = Unlock(
                last.state, get("person"), get("method"), get("slot"), bool(get("assigned")), at
            )


class LastResultSensor(NimlyEntity, SensorEntity):
    _attr_translation_key = "last_result"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str | None:
        return self._lock.last_result


class SignalSensor(NimlyEntity, SensorEntity):
    """Reads Home Assistant's own Bluetooth cache; costs the lock nothing."""

    _attr_should_poll = True
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> int | None:
        info = bluetooth.async_last_service_info(self.hass, self._lock.address, connectable=True)
        return info.rssi if info else None
