"""Lock entity. The state is the last one seen over Bluetooth, not a live reading."""
from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity, LockState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import NimlyConfigEntry
from .entity import NimlyEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: NimlyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    if entry.runtime_data.enrollment:
        async_add_entities([NimlyLockEntity(entry.runtime_data, "lock")])


class NimlyLockEntity(NimlyEntity, LockEntity, RestoreEntity):
    _attr_name = None
    _attr_assumed_state = True

    @property
    def is_locked(self) -> bool | None:
        return self._lock.locked

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if self._lock.locked is None and last and last.state in (LockState.LOCKED, LockState.UNLOCKED):
            self._lock.locked = last.state == LockState.LOCKED

    async def async_lock(self, **kwargs: Any) -> None:
        await self._lock.async_operate(lock=True)

    async def async_unlock(self, **kwargs: Any) -> None:
        await self._lock.async_operate(lock=False)
