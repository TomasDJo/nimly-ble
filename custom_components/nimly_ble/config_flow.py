"""Config flow: pick a lock, then enroll it, reuse a saved key, or import one."""
from __future__ import annotations

import json
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .ble import BleError, BleSecurityError, Enrollment, enroll, resume_enrollment
from .const import CONF_ADDRESS, CONF_ENROLLMENT, CONF_NAME, DOMAIN
from .ha_bluetooth import FoundLock, async_discovered_locks, async_open_session, lock_advertisement
from .keystore import async_load, save_now

_LOGGER = logging.getLogger(__name__)


def _lock_name(name: str) -> str:
    """The lock stores at most 8 ASCII characters."""
    return name.encode("ascii", "ignore").decode()[:8].strip() or "Nimly"


class NimlyBleConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    _address: str = ""
    _name: str = ""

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
        placeholders = {"name": self._name, "address": self._address}
        if user_input is None:
            return self.async_show_form(step_id="confirm", description_placeholders=placeholders)

        found = self._discovered(self._address)
        if not found:
            return self._confirm_error("lock_not_found", placeholders)
        advertisement = found[0].advertisement
        saved = await async_load(self.hass, self._address)

        if saved and saved.complete and advertisement.matches(saved.device_id):
            return self._create(saved)
        try:
            if saved and not saved.complete:
                try:
                    return self._create(await self._async_enroll(resume=saved))
                except BleSecurityError:
                    # Reset since the interrupted attempt, so the saved key is void.
                    if advertisement.enrolled:
                        raise
            if not advertisement.enrolled:
                return self._create(await self._async_enroll())
        except BleError as err:
            _LOGGER.error("Enrollment of %s failed: %s", self._address, err)
            return self._confirm_error("enroll_failed", placeholders)
        return await self.async_step_import_enrollment()

    def _confirm_error(self, error: str, placeholders: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="confirm", description_placeholders=placeholders, errors={"base": error}
        )

    async def _async_enroll(self, resume: Enrollment | None = None) -> Enrollment:
        def save(enrollment: Enrollment) -> None:
            save_now(self.hass, self._address, enrollment)

        async with async_open_session(self.hass, address=self._address) as session:
            if resume is not None:
                return await resume_enrollment(session, resume, save=save)
            return await enroll(session, name=_lock_name(self._name), save=save)

    async def async_step_import_enrollment(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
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
                    return self._create(enrollment)
        return self.async_show_form(
            step_id="import_enrollment",
            data_schema=vol.Schema({vol.Required("enrollment_json"): str}),
            description_placeholders={"name": self._name, "address": self._address},
            errors=errors,
        )

    def _create(self, enrollment: Enrollment) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._name,
            data={
                CONF_ADDRESS: self._address,
                CONF_NAME: self._name,
                CONF_ENROLLMENT: enrollment.to_dict(),
            },
        )
