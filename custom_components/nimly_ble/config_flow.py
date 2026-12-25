"""Config flow: pick a lock, then enroll it, reuse a saved key, or import one.

Home Assistant keeps the flow of a discovered lock open and calls the current step without
input when its dialog is opened again. Every later step then goes back to confirm, so the
lock is checked again: it may have been reset in the meantime.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback

from .ble import BleError, BleSecurityError, Enrollment, enroll, resume_enrollment
from .const import CONF_ADDRESS, CONF_ENROLLMENT, CONF_NAME, CONF_ZIGBEE_LOCK, DOMAIN
from .ha_bluetooth import FoundLock, async_discovered_locks, async_open_session, lock_advertisement
from .keystore import async_load, save_now
from .zigbee import linkable_locks

_LOGGER = logging.getLogger(__name__)


def _lock_name(name: str) -> str:
    """The lock stores at most 8 ASCII characters."""
    return name.encode("ascii", "ignore").decode()[:8].strip() or "Nimly"


def _zigbee_schema(hass: HomeAssistant) -> vol.Schema:
    return vol.Schema({vol.Optional(CONF_ZIGBEE_LOCK): vol.In(linkable_locks(hass))})


class NimlyBleConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    _address: str = ""
    _name: str = ""
    _enrollment: Enrollment | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> NimlyBleOptionsFlow:
        return NimlyBleOptionsFlow()

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Get the key for a lock that was added without one, or was reset. Keeps its users."""
        entry = self._get_reconfigure_entry()
        self._address = entry.data[CONF_ADDRESS]
        self._name = entry.data[CONF_NAME]
        return await self.async_step_confirm()

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        if lock_advertisement(discovery_info) is None:
            return self.async_abort(reason="not_nimly")
        return await self._async_chosen(discovery_info.address, discovery_info.name)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        configured = self._async_current_ids(include_ignore=False)
        locks = {lock.address: lock for lock in self._discovered() if lock.address not in configured}
        if user_input is not None and (lock := locks.get(user_input[CONF_ADDRESS])):
            return await self._async_chosen(lock.address, lock.name)
        if not locks:
            return self.async_abort(reason="no_devices_found")
        choices = {address: f"{lock.name} ({address})" for address, lock in locks.items()}
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(choices)})
        )

    async def _async_chosen(self, address: str, name: str | None) -> ConfigFlowResult:
        await self.async_set_unique_id(address, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        self._address = address
        self._name = name or address
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    def _discovered(self, address: str | None = None) -> list[FoundLock]:
        try:
            return async_discovered_locks(self.hass, address=address)
        except BleError:
            return []

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self._confirm_form()
        self._name = user_input.get(CONF_NAME, "").strip() or self._name

        found = self._discovered(self._address)
        if not found:
            return self._confirm_form("lock_not_found")
        advertisement = found[0].advertisement
        saved = await async_load(self.hass, self._address)

        if saved and saved.complete and advertisement.matches(saved.device_id):
            return await self._async_finish(saved)
        try:
            if saved and not saved.complete:
                try:
                    return await self._async_finish(await self._async_enroll(resume=saved))
                except BleSecurityError:
                    # Reset since the interrupted attempt, so the saved key is void.
                    if advertisement.enrolled:
                        raise
            if not advertisement.enrolled:
                try:
                    return await self._async_finish(await self._async_enroll())
                except BleSecurityError:
                    # Claimed earlier in this same flow, and not heard from since.
                    if self._enrollment is None:
                        raise
                    return await self._async_finish(self._enrollment)
        except BleError as err:
            _LOGGER.error("Enrollment of %s failed: %s", self._address, err)
            return self._confirm_form("enroll_failed")
        return self._import_form({})

    def _confirm_form(self, error: str | None = None) -> ConfigFlowResult:
        rename = self.source != SOURCE_RECONFIGURE
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({vol.Required(CONF_NAME, default=self._name): str} if rename else {}),
            description_placeholders={"name": self._name, "address": self._address},
            errors={"base": error} if error else None,
        )

    async def _async_enroll(self, resume: Enrollment | None = None) -> Enrollment:
        def save(enrollment: Enrollment) -> None:
            save_now(self.hass, self._address, enrollment)

        async with async_open_session(self.hass, address=self._address) as session:
            if resume is not None:
                return await resume_enrollment(session, resume, save=save)
            return await enroll(session, name=_lock_name(self._name), save=save)

    async def async_step_import_enrollment(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return await self.async_step_confirm()
        errors: dict[str, str] = {}
        if not user_input.get("enrollment_json", "").strip():
            if self.source != SOURCE_RECONFIGURE:
                return await self._async_finish(None)
            errors["enrollment_json"] = "invalid_enrollment"
        else:
            try:
                data = json.loads(user_input["enrollment_json"])
                if not isinstance(data, dict):
                    raise ValueError("not a JSON object")
                enrollment = Enrollment.from_dict(data)
            except (ValueError, BleError):
                errors["enrollment_json"] = "invalid_enrollment"
            else:
                found = self._discovered(self._address)
                if not found:
                    errors["base"] = "lock_not_found"
                elif not found[0].advertisement.matches(enrollment.device_id):
                    errors["enrollment_json"] = "wrong_lock"
                else:
                    return await self._async_finish(enrollment)
        return self._import_form(errors)

    def _import_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="import_enrollment",
            data_schema=vol.Schema({vol.Optional("enrollment_json"): str}),
            description_placeholders={"name": self._name, "address": self._address},
            errors=errors,
        )

    async def _async_finish(self, enrollment: Enrollment | None) -> ConfigFlowResult:
        self._enrollment = enrollment
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data_updates={CONF_ENROLLMENT: enrollment and enrollment.to_dict()}
            )
        if linkable_locks(self.hass):
            return self.async_show_form(
                step_id="zigbee",
                data_schema=_zigbee_schema(self.hass),
                description_placeholders={"name": self._name},
            )
        return self._create({})

    async def async_step_zigbee(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return await self.async_step_confirm()
        return self._create(user_input)

    def _create(self, options: dict[str, Any]) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._name,
            data={
                CONF_ADDRESS: self._address,
                CONF_NAME: self._name,
                CONF_ENROLLMENT: self._enrollment and self._enrollment.to_dict(),
            },
            options=options,
        )


class NimlyBleOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(_zigbee_schema(self.hass), self.config_entry.options),
        )
