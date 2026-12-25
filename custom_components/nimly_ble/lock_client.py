"""One configured lock: runs commands over Bluetooth and remembers its users."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .ble import (
    FINGERPRINT_SLOTS,
    PIN_SLOTS,
    RFID_SLOTS,
    BleError,
    EkeyOperationId,
    Enrollment,
    LockStateId,
    LockStatus,
    LockStatusId,
    Session,
    UserAdded,
    UserAddedStatusId,
    authenticate_owner,
    commands,
    responses,
)
from .const import CONF_ADDRESS, CONF_ENROLLMENT, DOMAIN, SCAN_RESPONSE_TIMEOUT_S
from .ha_bluetooth import async_open_session

SLOTS = {"pin": PIN_SLOTS, "fingerprint": FINGERPRINT_SLOTS, "rfid": RFID_SLOTS}
USER_ADDED_TIMEOUT_S = 2
LABELS = {"pin": "PIN", "fingerprint": "Fingerprint", "rfid": "Tag"}
CLEAR = {
    "pin": commands.pin_code_clear,
    "fingerprint": commands.fingerprint_clear,
    "rfid": commands.rfid_code_clear,
}
SCAN = {
    "fingerprint": (commands.fingerprint_scan, responses.parse_fingerprint_scan),
    "rfid": (commands.scan_rfid_code, responses.parse_scan_rfid_code),
}


type Key = tuple[str, int]


@dataclass(frozen=True, slots=True)
class Owner:
    """Who a credential belongs to. No name means it is on the lock but nobody is connected to it."""

    name: str
    person: str | None = None


@dataclass(frozen=True, slots=True)
class Unlock:
    name: str
    person: str | None
    method: str | None
    slot: int | None
    assigned: bool
    at: datetime


class _UserStore(Store[dict[str, dict[str, Any]]]):
    async def _async_migrate_func(self, old_major_version: int, old_minor_version: int, old_data: dict) -> dict:
        # Version 1 was {slot: name}, with Bluetooth slots only.
        return {f"{slot_type(int(slot))}:{slot}": {"name": name, "person": None} for slot, name in old_data.items()}


def slot_type(slot: int) -> str:
    for kind, slots in SLOTS.items():
        if slot in slots:
            return kind
    raise ServiceValidationError(
        f"Slot {slot} cannot be changed over Bluetooth. Use 800-899 for PINs, 150-199 for fingerprints or 900-999 for tags"
    )


class NimlyLock:
    """The lock has no way to list its users, so the list here is Home Assistant's own."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.address: str = entry.data[CONF_ADDRESS]
        key = entry.data.get(CONF_ENROLLMENT)
        self.enrollment = Enrollment.from_dict(key) if key else None
        self.users: dict[Key, Owner] = {}
        self.last_unlock: Unlock | None = None
        self.zigbee_lock: str | None = None
        self.locked: bool | None = None
        self.battery: int | None = None
        self.last_result: str | None = None
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self.unlock_signal = f"{self.signal}_unlock"
        self._busy = asyncio.Lock()
        self._store = _UserStore(hass, 2, f"{DOMAIN}.users.{entry.entry_id}")

    async def async_load(self) -> None:
        for key, owner in (await self._store.async_load() or {}).items():
            kind, slot = key.split(":")
            self.users[kind, int(slot)] = Owner(**owner)

    async def async_remove_store(self) -> None:
        await self._store.async_remove()

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, self.signal)

    def owner_name(self, owner: Owner) -> str:
        state = self.hass.states.get(owner.person) if owner.person else None
        return state.attributes.get(ATTR_FRIENDLY_NAME, owner.name) if state else owner.name

    @callback
    def async_unlocked(self, method: str | None, slot: int | None) -> None:
        """Somebody unlocked, as Zigbee2MQTT tells it."""
        owner = self.users.get((method, slot)) if method is not None and slot is not None else None
        if owner and not owner.name:
            owner = None
        if owner:
            name = self.owner_name(owner)
        elif method is None:
            name = "Not identified"
        elif (method, slot) == ("pin", 0):
            name = "Master PIN"
        else:
            name = f"{LABELS[method]} {slot}"
        person = owner.person if owner else None
        self.last_unlock = Unlock(name, person, method, slot, owner is not None, dt_util.utcnow())
        self._notify()
        async_dispatcher_send(self.hass, self.unlock_signal)

    @callback
    def _on_event(self, event: Any) -> None:
        if isinstance(event, LockStatus):
            self.locked = event.state is LockStateId.LOCKED
            self._notify()

    async def _run(
        self, action: Callable[[Session], Awaitable[None]] | None, *, response_timeout: float = 20.0
    ) -> None:
        """Connect, log in, run action, refresh the battery, disconnect."""
        enrollment = self.enrollment
        if enrollment is None:
            raise ServiceValidationError(
                "Home Assistant does not have the Bluetooth key for this lock. "
                "Factory reset the lock, then choose Reconfigure on the integration"
            )
        async with self._busy:
            try:
                async with async_open_session(
                    self.hass,
                    device_id=enrollment.device_id,
                    address=self.address,
                    response_timeout=response_timeout,
                ) as session:
                    session.add_event_listener(self._on_event)
                    await authenticate_owner(session, enrollment.owner_credential)
                    if action is not None:
                        await action(session)
                    try:
                        await self._read_battery(session)
                    except BleError:
                        # The action already went through; do not report it as failed.
                        if action is None:
                            raise
            except BleError as err:
                self.last_result = f"Failed: {err}"[:255]
                raise HomeAssistantError(str(err)) from err
            finally:
                self._notify()

    async def _read_battery(self, session: Session) -> None:
        info = await session.request(commands.batt_info_get(), responses.parse_batt_info, skip_app_gates=True)
        # Fresh batteries read above 100 (117 seen on a Code PRO).
        self.battery = min(info.percent, 100)

    async def async_refresh_battery(self) -> None:
        await self._run(None)

    async def async_operate(self, *, lock: bool) -> None:
        operation = EkeyOperationId.LOCK if lock else EkeyOperationId.UNLOCK

        async def action(session: Session) -> None:
            await session.send(commands.ekey_operate(operation), skip_app_gates=True)
            self.locked = lock

        await self._run(action)

    async def async_set_master_pin(self, pin: str) -> None:
        command = _build(commands.master_pin_code_set, pin)

        async def action(session: Session) -> None:
            await session.send(command, skip_app_gates=True)
            self.last_result = "Master PIN changed"

        await self._run(action)

    def _pick_slot(self, kind: str, slot: int | None) -> int:
        if slot is not None:
            if slot not in SLOTS[kind]:
                raise ServiceValidationError(
                    f"{LABELS[kind]} slots are {SLOTS[kind].start}-{SLOTS[kind][-1]}, not {slot}"
                )
            return slot
        for candidate in SLOTS[kind]:
            if (kind, candidate) not in self.users:
                return candidate
        raise ServiceValidationError(f"No free {LABELS[kind]} slots")

    async def async_set_pin(self, pin: str, owner: Owner, slot: int | None) -> int:
        slot = self._pick_slot("pin", slot)
        # The lock overwrites a PIN without a word, so this list is the only guard.
        current = self.users.get(("pin", slot))
        if current and current.name and current.person != owner.person:
            raise ServiceValidationError(f"PIN {slot} belongs to {self.owner_name(current)}. Delete it first, or use another ID")
        command = _build(commands.pin_code_set, slot, pin)

        async def action(session: Session) -> None:
            await session.send(command, skip_app_gates=True)
            await self._remember("pin", slot, owner)

        await self._run(action)
        return slot

    async def async_scan(self, kind: str, owner: Owner, slot: int | None) -> int:
        """Without a slot, take the first one the lock itself says is free."""
        automatic = slot is None
        slot = self._pick_slot(kind, slot)
        build, parse = SCAN[kind]

        async def scan(session: Session, slot: int) -> bool:
            """False when the slot was taken: the lock then answers OK at once, but adds nothing."""
            added: asyncio.Future[UserAddedStatusId] = self.hass.loop.create_future()

            @callback
            def on_event(event: Any) -> None:
                if isinstance(event, UserAdded) and event.slot == slot and not added.done():
                    added.set_result(event.status)

            remove = session.add_event_listener(on_event)
            try:
                result = await session.request(build(slot), parse, skip_app_gates=True)
                if result.status != LockStatusId.OK:
                    status = getattr(result.status, "name", result.status)
                    raise BleError(f"The lock did not save the {LABELS[kind].lower()} ({status})")
                try:
                    # Seen to arrive just after the answer.
                    status = await asyncio.wait_for(added, USER_ADDED_TIMEOUT_S)
                except TimeoutError:
                    return True
            finally:
                remove()
            if status is UserAddedStatusId.NOT_ADDED:
                raise BleError(f"The lock did not save the {LABELS[kind].lower()}")
            return status is not UserAddedStatusId.SLOT_OCCUPIED

        async def action(session: Session) -> None:
            nonlocal slot
            while not await scan(session, slot):
                if (kind, slot) not in self.users:
                    self.users[kind, slot] = Owner("")
                    await self._save_users()
                if not automatic:
                    raise BleError(f"{LABELS[kind]} {slot} is already in use on the lock. Delete it first, or use another ID")
                try:
                    slot = self._pick_slot(kind, None)
                except ServiceValidationError as err:
                    raise BleError(str(err)) from err
            await self._remember(kind, slot, owner)

        await self._run(action, response_timeout=SCAN_RESPONSE_TIMEOUT_S)
        return slot

    async def async_clear(self, slot: int) -> None:
        kind = slot_type(slot)

        async def action(session: Session) -> None:
            await session.send(CLEAR[kind](slot), skip_app_gates=True)
            owner = self.users.pop((kind, slot), None)
            await self._save_users()
            self.last_result = f"{LABELS[kind]} removed from slot {slot}" + (f" ({owner.name})" if owner and owner.name else "")

        await self._run(action)

    async def async_assign(self, kind: str, slot: int, owner: Owner | None) -> None:
        """Change only Home Assistant's list; None takes the credential off it."""
        if owner:
            self.users[kind, slot] = owner
        else:
            self.users.pop((kind, slot), None)
        await self._save_users()
        self._notify()

    async def _remember(self, kind: str, slot: int, owner: Owner) -> None:
        label = LABELS[kind]
        self.users[kind, slot] = owner
        await self._save_users()
        self.last_result = f"{label} saved in slot {slot} ({owner.name})"[:255]

    async def _save_users(self) -> None:
        await self._store.async_save({f"{kind}:{slot}": asdict(owner) for (kind, slot), owner in self.users.items()})


def _build(builder: Callable[..., Any], *args: Any) -> Any:
    """Check a PIN before connecting, so a typo does not cost the lock a connection."""
    try:
        return builder(*args)
    except BleError as err:
        raise ServiceValidationError(str(err)) from err
