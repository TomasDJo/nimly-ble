"""Nimly BLE: advanced lock management over Bluetooth."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .const import CARD_URL, DOMAIN
from .keystore import async_save
from .lock_client import NimlyLock

PLATFORMS = [Platform.BUTTON, Platform.LOCK, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type NimlyConfigEntry = ConfigEntry[NimlyLock]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    _register_services(hass)
    websocket_api.async_register_command(hass, ws_set_pin)
    card = Path(__file__).parent / "frontend" / "nimly-ble-card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(card), True)])
    version = (await async_get_integration(hass, DOMAIN)).version
    add_extra_js_url(hass, f"{CARD_URL}?v={version}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NimlyConfigEntry) -> bool:
    lock = NimlyLock(hass, entry)
    await lock.async_load()
    await async_save(hass, lock.address, lock.enrollment)
    entry.runtime_data = lock
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NimlyConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: NimlyConfigEntry) -> None:
    """Forget the user list. The owner key stays on disk: without it the lock needs a factory reset."""
    await NimlyLock(hass, entry).async_remove_store()


def _find_lock(hass: HomeAssistant, device_id: str | None) -> NimlyLock:
    entries = [e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED]
    if device_id is not None:
        device = dr.async_get(hass).async_get(device_id)
        entries = [e for e in entries if device and e.entry_id in device.config_entries]
    if not entries:
        raise ServiceValidationError("Nimly lock not found, or not loaded")
    if len(entries) > 1:
        raise ServiceValidationError("More than one Nimly lock is set up; choose a device")
    return entries[0].runtime_data


@websocket_api.websocket_command(
    {
        vol.Required("type"): "nimly_ble/set_pin",
        vol.Required("device_id"): str,
        vol.Required("pin"): str,
        vol.Optional("master", default=False): bool,
        vol.Optional("name"): str,
        vol.Optional("slot"): int,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_set_pin(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Set a PIN without a service call, whose data Home Assistant may record in clear text."""
    try:
        lock = _find_lock(hass, msg["device_id"])
        if msg["master"]:
            await lock.async_set_master_pin(msg["pin"])
            slot = 0
        else:
            slot = await lock.async_set_pin(msg["pin"], msg.get("name"), msg.get("slot"))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "nimly_ble_error", str(err))
        return
    connection.send_result(msg["id"], {"slot": slot})


def _register_services(hass: HomeAssistant) -> None:
    def register(name: str, fields: dict, run: Callable[[NimlyLock, dict[str, Any]], Awaitable[Any]]) -> None:
        async def handle(call: ServiceCall) -> None:
            await run(_find_lock(hass, call.data.get("device_id")), call.data)

        schema = vol.Schema({vol.Optional("device_id"): cv.string, **fields})
        async_register_admin_service(hass, DOMAIN, name, handle, schema)

    slot = {vol.Required("slot"): vol.Coerce(int)}
    new_user = {vol.Optional("name"): cv.string, vol.Optional("slot"): vol.Coerce(int)}

    register("set_master_pin", {vol.Required("pin"): cv.string}, lambda lock, d: lock.async_set_master_pin(d["pin"]))
    register(
        "set_pin",
        {vol.Required("pin"): cv.string, **new_user},
        lambda lock, d: lock.async_set_pin(d["pin"], d.get("name"), d.get("slot")),
    )
    register(
        "enroll_fingerprint", new_user, lambda lock, d: lock.async_scan("fingerprint", d.get("name"), d.get("slot"))
    )
    register("enroll_rfid", new_user, lambda lock, d: lock.async_scan("rfid", d.get("name"), d.get("slot")))
    register("clear_slot", slot, lambda lock, d: lock.async_clear(d["slot"]))
    register(
        "name_slot",
        {**slot, vol.Optional("name", default=""): cv.string},
        lambda lock, d: lock.async_name_slot(d["slot"], d["name"]),
    )
