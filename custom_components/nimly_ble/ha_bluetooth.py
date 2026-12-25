"""HA Bluetooth bridge for Nimly locks.

Adapted from onesti-lock's bluetooth.py. Finds locks via HA's Bluetooth
integration, connects through bleak-retry-connector (supports ESPHome
Bluetooth proxies automatically), and hands the client to BleakTransport.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import bleak_retry_connector
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import (
    BleakNotFoundError,
    BleakOutOfConnectionSlotsError,
    close_stale_connections_by_address,
    establish_connection,
)

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from .ble import (
    ADVERTISING_UUID,
    Advertisement,
    BleError,
    BleProtocolError,
    BleTimeoutError,
    Session,
    parse_advertisement,
)
from .ble.client.bleak_transport import BleakTransport
from .const import BLE_ADVERTISEMENT_TIMEOUT_S, BLUETOOTH_DOMAIN

_LOGGER = logging.getLogger(__name__)


def _redact(err: BaseException) -> str:
    return re.sub(r"\d", "*", str(err))


@dataclass(frozen=True, slots=True)
class FoundLock:
    address: str
    name: str
    rssi: int
    advertisement: Advertisement


def _require_bluetooth(hass: HomeAssistant) -> None:
    if BLUETOOTH_DOMAIN not in hass.config.components:
        raise BleError("Home Assistant's Bluetooth integration is not set up")


def _lock_advertisement(service_info: bluetooth.BluetoothServiceInfoBleak) -> Advertisement | None:
    data = service_info.service_data.get(ADVERTISING_UUID)
    if data is None:
        return None
    try:
        return parse_advertisement(data)
    except BleProtocolError:
        return None


def _is_wanted(advertisement: Advertisement, device_id: bytes | None) -> bool:
    if device_id is None:
        return not advertisement.enrolled
    return advertisement.matches(device_id)


def _found(service_info: bluetooth.BluetoothServiceInfoBleak, advertisement: Advertisement) -> FoundLock:
    return FoundLock(
        address=service_info.address,
        name=service_info.name or service_info.address,
        rssi=service_info.rssi,
        advertisement=advertisement,
    )


def async_discovered_locks(
    hass: HomeAssistant, *, device_id: bytes | None = None, address: str | None = None
) -> list[FoundLock]:
    _require_bluetooth(hass)
    found = []
    for service_info in bluetooth.async_discovered_service_info(hass, connectable=True):
        if address is not None and service_info.address.upper() != address.upper():
            continue
        advertisement = _lock_advertisement(service_info)
        if advertisement is not None and _is_wanted(advertisement, device_id):
            found.append(_found(service_info, advertisement))
    return found


async def async_find_lock(
    hass: HomeAssistant,
    *,
    device_id: bytes | None = None,
    address: str | None = None,
    timeout: float = BLE_ADVERTISEMENT_TIMEOUT_S,
) -> FoundLock:
    known = async_discovered_locks(hass, device_id=device_id, address=address)
    if len(known) > 1:
        raise BleError(f"Found {len(known)} locks; specify the address")
    if known:
        return known[0]

    loop = asyncio.get_running_loop()
    result: asyncio.Future[FoundLock] = loop.create_future()

    @callback
    def _advertised(service_info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
        if result.done() or (address is not None and service_info.address.upper() != address.upper()):
            return
        advertisement = _lock_advertisement(service_info)
        if advertisement is not None and _is_wanted(advertisement, device_id):
            result.set_result(_found(service_info, advertisement))

    matcher = bluetooth.BluetoothCallbackMatcher(service_data_uuid=ADVERTISING_UUID, connectable=True)
    unregister = bluetooth.async_register_callback(hass, _advertised, matcher, bluetooth.BluetoothScanningMode.PASSIVE)
    try:
        async with asyncio.timeout(timeout):
            return await result
    except TimeoutError as err:
        raise BleTimeoutError(f"Lock not found advertising within {timeout:g} s") from err
    finally:
        unregister()


class _DisconnectRelay:
    def __init__(self) -> None:
        self.transport: BleakTransport | None = None

    def __call__(self, client: Any) -> None:
        if self.transport is not None:
            self.transport.client_disconnected(client)


async def async_connect(hass: HomeAssistant, lock: FoundLock) -> BleakTransport:
    _require_bluetooth(hass)
    ble_device = bluetooth.async_ble_device_from_address(hass, lock.address, connectable=True)
    if ble_device is None:
        raise BleError(f"No Bluetooth adapter or proxy can reach the lock at {lock.address}")

    def _latest_device() -> BLEDevice:
        return bluetooth.async_ble_device_from_address(hass, lock.address, connectable=True) or ble_device

    relay = _DisconnectRelay()
    try:
        await close_stale_connections_by_address(lock.address)
        client = await establish_connection(
            bleak_retry_connector.BleakClientWithServiceCache,
            ble_device,
            lock.name,
            disconnected_callback=relay,
            ble_device_callback=_latest_device,
        )
    except TimeoutError as err:
        raise BleTimeoutError(f"Connecting to the lock at {lock.address} timed out") from err
    except BleakOutOfConnectionSlotsError as err:
        raise BleError(f"No free connection slot for {lock.address}: {_redact(err)}") from err
    except BleakNotFoundError as err:
        raise BleError(f"Lock at {lock.address} out of reach: {_redact(err)}") from err
    except BleakError as err:
        raise BleError(f"Could not connect to {lock.address}: {_redact(err)}") from err
    transport = BleakTransport(client)
    relay.transport = transport
    _LOGGER.debug("Connected to %s (%s), MTU %s", lock.name, lock.address, transport.mtu_size)
    return transport


@asynccontextmanager
async def async_open_session(
    hass: HomeAssistant,
    *,
    device_id: bytes | None = None,
    address: str | None = None,
    advertisement_timeout: float = BLE_ADVERTISEMENT_TIMEOUT_S,
    **session_options: Any,
) -> AsyncIterator[Session]:
    lock = await async_find_lock(hass, device_id=device_id, address=address, timeout=advertisement_timeout)
    transport = await async_connect(hass, lock)
    try:
        session = Session(transport, **session_options)
    except BaseException:
        await transport.close()
        raise
    async with session:
        yield session
