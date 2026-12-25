"""One configured lock: runs commands over Bluetooth and remembers its users."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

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
    authenticate_owner,
    commands,
    responses,
)
from .const import CONF_ADDRESS, CONF_ENROLLMENT, DOMAIN, SCAN_RESPONSE_TIMEOUT_S
from .ha_bluetooth import async_open_session

SLOTS = {"pin": PIN_SLOTS, "fingerprint": FINGERPRINT_SLOTS, "rfid": RFID_SLOTS}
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


def slot_type(slot: int) -> str:
    for kind, slots in SLOTS.items():
        if slot in slots:
            return kind
    raise ServiceValidationError(
        f"Slot {slot} is not valid. Use 800-899 for PINs, 150-199 for fingerprints or 900-999 for tags"
    )


class NimlyLock:
    """The lock has no way to list its users, so the list here is Home Assistant's own."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.address: str = entry.data[CONF_ADDRESS]
        self.enrollment = Enrollment.from_dict(entry.data[CONF_ENROLLMENT])
        self.users: dict[int, str] = {}
        self.locked: bool | None = None
        self.battery: int | None = None
        self.last_result: str | None = None
        self.signal = f"{DOMAIN}_{entry.entry_id}"
        self._busy = asyncio.Lock()
        self._store: Store[dict[str, str]] = Store(hass, 1, f"{DOMAIN}.users.{entry.entry_id}")

    async def async_load(self) -> None:
        self.users = {int(slot): name for slot, name in (await self._store.async_load() or {}).items()}

    async def async_remove_store(self) -> None:
        await self._store.async_remove()

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, self.signal)

    @callback
    def _on_event(self, event: Any) -> None:
        if isinstance(event, LockStatus):
            self.locked = event.state is LockStateId.LOCKED
            self._notify()

    async def _run(
        self, action: Callable[[Session], Awaitable[None]] | None, *, response_timeout: float = 20.0
    ) -> None:
        """Connect, log in, run action, refresh the battery, disconnect."""
        async with self._busy:
            try:
                async with async_open_session(
                    self.hass,
                    device_id=self.enrollment.device_id,
                    address=self.address,
                    response_timeout=response_timeout,
                ) as session:
                    session.add_event_listener(self._on_event)
                    await authenticate_owner(session, self.enrollment.owner_credential)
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
            if candidate not in self.users:
                return candidate
        raise ServiceValidationError(f"No free {LABELS[kind]} slots")

    async def async_set_pin(self, pin: str, name: str | None, slot: int | None) -> int:
        slot = self._pick_slot("pin", slot)
        command = _build(commands.pin_code_set, slot, pin)

        async def action(session: Session) -> None:
            await session.send(command, skip_app_gates=True)
            await self._remember(slot, name)

        await self._run(action)
        return slot

    async def async_scan(self, kind: str, name: str | None, slot: int | None) -> int:
        slot = self._pick_slot(kind, slot)
        build, parse = SCAN[kind]

        async def action(session: Session) -> None:
            result = await session.request(build(slot), parse, skip_app_gates=True)
            if result.status != LockStatusId.OK:
                status = getattr(result.status, "name", result.status)
                raise BleError(f"The lock did not save the {LABELS[kind].lower()} ({status})")
            await self._remember(slot, name)

        await self._run(action, response_timeout=SCAN_RESPONSE_TIMEOUT_S)
        return slot

    async def async_clear(self, slot: int) -> None:
        kind = slot_type(slot)

        async def action(session: Session) -> None:
            await session.send(CLEAR[kind](slot), skip_app_gates=True)
            name = self.users.pop(slot, None)
            await self._save_users()
            self.last_result = f"{LABELS[kind]} removed from slot {slot}" + (f" ({name})" if name else "")

        await self._run(action)

    async def async_name_slot(self, slot: int, name: str) -> None:
        """Change only Home Assistant's list; an empty name drops the slot from it."""
        slot_type(slot)
        if name.strip():
            self.users[slot] = name.strip()
        else:
            self.users.pop(slot, None)
        await self._save_users()
        self._notify()

    async def _remember(self, slot: int, name: str | None) -> None:
        label = LABELS[slot_type(slot)]
        self.users[slot] = (name or "").strip() or self.users.get(slot) or f"{label} {slot}"
        await self._save_users()
        self.last_result = f"{label} saved in slot {slot} ({self.users[slot]})"[:255]

    async def _save_users(self) -> None:
        await self._store.async_save({str(slot): name for slot, name in self.users.items()})


def _build(builder: Callable[..., Any], *args: Any) -> Any:
    """Check a PIN before connecting, so a typo does not cost the lock a connection."""
    try:
        return builder(*args)
    except BleError as err:
        raise ServiceValidationError(str(err)) from err
