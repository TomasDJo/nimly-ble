"""Durable copies of lock owner keys, outside the config entry.

A lost owner key means a factory reset, so the copy is written during
enrollment and kept even when the integration entry is removed.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import STORAGE_DIR
from homeassistant.util.file import write_utf8_file_atomic

from .ble import BleError, Enrollment
from .const import DOMAIN


def _path(hass: HomeAssistant, address: str) -> str:
    slug = address.replace(":", "").lower()
    return hass.config.path(STORAGE_DIR, f"{DOMAIN}.key.{slug}")


def _write(path: str, enrollment: Enrollment) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_utf8_file_atomic(path, json.dumps(enrollment.to_dict()), private=True)


def _read(path: str) -> Enrollment | None:
    try:
        with open(path, encoding="utf-8") as file:
            return Enrollment.from_dict(json.load(file))
    except (OSError, ValueError, BleError):
        return None


def save_now(hass: HomeAssistant, address: str, enrollment: Enrollment) -> None:
    """Write the key and return only once it is on disk.

    enroll() needs a synchronous save with no await in it, so this briefly
    blocks the event loop on purpose.
    """
    with ThreadPoolExecutor(1) as pool:
        pool.submit(_write, _path(hass, address), enrollment).result()


async def async_save(hass: HomeAssistant, address: str, enrollment: Enrollment) -> None:
    await hass.async_add_executor_job(_write, _path(hass, address), enrollment)


async def async_load(hass: HomeAssistant, address: str) -> Enrollment | None:
    return await hass.async_add_executor_job(_read, _path(hass, address))
