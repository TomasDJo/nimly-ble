"""Nimly BLE: advanced lock management over Bluetooth."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.typing import ConfigType

from .ble import (
    BleError,
    Enrollment,
    EkeyOperationId,
    authenticate_owner,
    commands,
    responses,
)
from .const import CONF_ADDRESS, CONF_ENROLLMENT, DOMAIN
from .ha_bluetooth import async_open_session

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor"]

type NimlyBleConfigEntry = ConfigEntry


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NimlyBleConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = entry.data
    await _async_setup_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NimlyBleConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


def _get_entry(hass: HomeAssistant, call: ServiceCall) -> ConfigEntry:
    entries = hass.config_entries.async_entries(DOMAIN)
    address = call.data.get("address")
    if address:
        for entry in entries:
            if entry.data.get(CONF_ADDRESS, "").upper() == address.upper():
                return entry
        raise ServiceValidationError(f"No Nimly lock with address {address}")
    if len(entries) == 1:
        return entries[0]
    if not entries:
        raise ServiceValidationError("No Nimly BLE locks configured")
    raise ServiceValidationError("Multiple locks configured; specify address")


async def _run_command(
    hass: HomeAssistant,
    call: ServiceCall,
    action: Any,
    *,
    response_timeout: float = 20.0,
) -> dict[str, Any]:
    entry = _get_entry(hass, call)
    enrollment = Enrollment.from_dict(entry.data[CONF_ENROLLMENT])
    address = entry.data.get(CONF_ADDRESS)
    result: dict[str, Any] = {}

    async with async_open_session(
        hass,
        device_id=enrollment.device_id,
        address=address,
        response_timeout=response_timeout,
    ) as session:
        await authenticate_owner(session, enrollment.owner_credential)
        result = await action(session)

        # Opportunistically read battery
        try:
            batt = await session.request(
                commands.batt_info_get(), responses.parse_batt_info, skip_app_gates=True
            )
            result["battery_percent"] = batt.percent
            result["battery_low"] = batt.low_battery
            # Update sensor if available
            hass.bus.async_fire(f"{DOMAIN}_battery_update", {
                "entry_id": entry.entry_id,
                "percent": batt.percent,
                "low": batt.low_battery,
            })
        except BleError:
            pass

    return result


async def _async_setup_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "set_master_pin"):
        return

    async def handle_set_master_pin(call: ServiceCall) -> None:
        pin = call.data["pin"]
        async def action(session):
            await session.send(commands.master_pin_code_set(pin), skip_app_gates=True)
            return {"success": True}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_set_pin(call: ServiceCall) -> None:
        slot = call.data["slot"]
        pin = call.data["pin"]
        async def action(session):
            await session.send(commands.pin_code_set(slot, pin), skip_app_gates=True)
            return {"success": True}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_clear_pin(call: ServiceCall) -> None:
        slot = call.data["slot"]
        async def action(session):
            await session.send(commands.pin_code_clear(slot), skip_app_gates=True)
            return {"success": True}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_enroll_fingerprint(call: ServiceCall) -> None:
        slot = call.data["slot"]
        async def action(session):
            result = await session.request(
                commands.fingerprint_scan(slot), responses.parse_fingerprint_scan,
                skip_app_gates=True,
            )
            return {"slot": result.slot, "status": str(result.status)}
        try:
            await _run_command(hass, call, action, response_timeout=60.0)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_clear_fingerprint(call: ServiceCall) -> None:
        slot = call.data["slot"]
        async def action(session):
            await session.send(commands.fingerprint_clear(slot), skip_app_gates=True)
            return {"success": True}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_enroll_rfid(call: ServiceCall) -> None:
        slot = call.data["slot"]
        async def action(session):
            result = await session.request(
                commands.scan_rfid_code(slot), responses.parse_scan_rfid_code,
                skip_app_gates=True,
            )
            return {"slot": result.slot, "status": str(result.status)}
        try:
            await _run_command(hass, call, action, response_timeout=30.0)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_clear_rfid(call: ServiceCall) -> None:
        slot = call.data["slot"]
        async def action(session):
            await session.send(commands.rfid_code_clear(slot), skip_app_gates=True)
            return {"success": True}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_lock(call: ServiceCall) -> None:
        async def action(session):
            await session.send(commands.ekey_operate(EkeyOperationId.LOCK), skip_app_gates=True)
            return {"success": True}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_unlock(call: ServiceCall) -> None:
        async def action(session):
            await session.send(commands.ekey_operate(EkeyOperationId.UNLOCK), skip_app_gates=True)
            return {"success": True}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    async def handle_read_battery(call: ServiceCall) -> None:
        async def action(session):
            batt = await session.request(
                commands.batt_info_get(), responses.parse_batt_info, skip_app_gates=True
            )
            return {"percent": batt.percent, "low": batt.low_battery, "level": batt.level}
        try:
            await _run_command(hass, call, action)
        except BleError as err:
            raise HomeAssistantError(str(err)) from err

    svc = hass.services.async_register
    pin_schema = vol.Schema({
        vol.Required("pin"): str,
        vol.Optional("address"): str,
    })
    slot_schema = vol.Schema({
        vol.Required("slot"): vol.Coerce(int),
        vol.Optional("address"): str,
    })
    slot_pin_schema = vol.Schema({
        vol.Required("slot"): vol.Coerce(int),
        vol.Required("pin"): str,
        vol.Optional("address"): str,
    })
    addr_schema = vol.Schema({vol.Optional("address"): str})

    svc(DOMAIN, "set_master_pin", handle_set_master_pin, schema=pin_schema)
    svc(DOMAIN, "set_pin", handle_set_pin, schema=slot_pin_schema)
    svc(DOMAIN, "clear_pin", handle_clear_pin, schema=slot_schema)
    svc(DOMAIN, "enroll_fingerprint", handle_enroll_fingerprint, schema=slot_schema)
    svc(DOMAIN, "clear_fingerprint", handle_clear_fingerprint, schema=slot_schema)
    svc(DOMAIN, "enroll_rfid", handle_enroll_rfid, schema=slot_schema)
    svc(DOMAIN, "clear_rfid", handle_clear_rfid, schema=slot_schema)
    svc(DOMAIN, "lock", handle_lock, schema=addr_schema)
    svc(DOMAIN, "unlock", handle_unlock, schema=addr_schema)
    svc(DOMAIN, "read_battery", handle_read_battery, schema=addr_schema)
