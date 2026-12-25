"""Config flow for Nimly BLE."""
from __future__ import annotations

import json
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .ble import (
    ADVERTISING_UUID,
    BleError,
    Enrollment,
    authenticate_owner,
    commands,
    enroll,
    parse_advertisement,
)
from .const import CONF_ADDRESS, CONF_ENROLLMENT, CONF_NAME, DOMAIN
from .ha_bluetooth import async_discovered_locks, async_open_session

_LOGGER = logging.getLogger(__name__)


class NimlyBleConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow: discover Nimly locks via BLE, enroll or import credentials."""

    VERSION = 1

    _address: str = ""
    _name: str = ""
    _is_factory: bool = False

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        data = discovery_info.service_data.get(ADVERTISING_UUID)
        if data is None:
            return self.async_abort(reason="not_nimly")
        try:
            adv = parse_advertisement(data)
        except Exception:
            return self.async_abort(reason="not_nimly")

        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()

        self._address = discovery_info.address
        self._name = discovery_info.name or discovery_info.address
        self._is_factory = not adv.enrolled

        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_import_enrollment()

        locks = async_discovered_locks(self.hass)
        if locks:
            descriptions = "\n".join(
                f"- {l.name} ({l.address}) {'[factory]' if not l.advertisement.enrolled else '[enrolled]'}"
                for l in locks
            )
        else:
            descriptions = "No Nimly locks found advertising. Wake the lock or check Bluetooth."

        return self.async_show_form(
            step_id="user",
            description_placeholders={"locks": descriptions},
            data_schema=vol.Schema({}),
        )

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="confirm",
                description_placeholders={
                    "name": self._name,
                    "address": self._address,
                    "status": "factory (will enroll)" if self._is_factory else "enrolled (import credentials)",
                },
            )

        if self._is_factory:
            return await self.async_step_enroll()
        return await self.async_step_import_enrollment()

    async def async_step_enroll(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None or self._is_factory:
            try:
                enrollment = await self._do_enroll()
                return self.async_create_entry(
                    title=f"Nimly {self._name}",
                    data={
                        CONF_ADDRESS: self._address,
                        CONF_NAME: self._name,
                        CONF_ENROLLMENT: enrollment.to_dict(),
                    },
                )
            except BleError as err:
                _LOGGER.error("Enrollment failed: %s", err)
                errors["base"] = "enroll_failed"

        return self.async_show_form(
            step_id="enroll",
            data_schema=vol.Schema({}),
            errors=errors,
        )

    async def async_step_import_enrollment(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                data = json.loads(user_input["enrollment_json"])
                enrollment = Enrollment.from_dict(data)
                address = user_input.get("address", self._address or "")
                if not address:
                    errors["address"] = "address_required"
                else:
                    await self.async_set_unique_id(address)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=f"Nimly {address[-8:]}",
                        data={
                            CONF_ADDRESS: address,
                            CONF_NAME: user_input.get("name", "Lock"),
                            CONF_ENROLLMENT: enrollment.to_dict(),
                        },
                    )
            except (json.JSONDecodeError, KeyError, Exception) as err:
                _LOGGER.error("Invalid enrollment data: %s", err)
                errors["enrollment_json"] = "invalid_enrollment"

        return self.async_show_form(
            step_id="import_enrollment",
            data_schema=vol.Schema(
                {
                    vol.Required("address", default=self._address): str,
                    vol.Optional("name", default=self._name or "Lock"): str,
                    vol.Required("enrollment_json"): str,
                }
            ),
            errors=errors,
        )

    async def _do_enroll(self) -> Enrollment:
        saved: Enrollment | None = None

        def save(e: Enrollment) -> None:
            nonlocal saved
            saved = e

        async with async_open_session(
            self.hass, address=self._address
        ) as session:
            return await enroll(
                session, name=self._name[:8] or "Nimly", save=save
            )
