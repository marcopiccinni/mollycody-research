"""Config flow.

Two ways to add the feeder:
* ``account``: log in with the Molly&Cody app account (feeder paired to the
  Molly&Cody app). The local key is fetched automatically.
* ``tuya``: pick the feeder among the devices of the official Tuya
  integration (feeder paired to Tuya Smart / Smart Life).
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    APP_KEY_FIELDS,
    CONF_API_DEVICE_ID,
    CONF_APP_KEY,
    CONF_APP_SECRET,
    CONF_BMP_KEY,
    CONF_CERT_SHA256,
    CONF_CH_KEY,
    CONF_COUNTRY_CODE,
    CONF_DEVICE_ID,
    CONF_EMAIL,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_PASSWORD_HASH,
    CONF_PRODUCT_ID,
    CONF_REGION,
    CONF_SESSION,
    CONF_SOURCE,
    DOMAIN,
    SOURCE_ACCOUNT,
    SOURCE_TUYA,
)
from .mc_api import (
    REGIONS,
    AppKeys,
    MollyCodyApi,
    MollyCodyAuthError,
    MollyCodyError,
    password_hash,
)
from .tuya_bridge import iter_tuya_devices

_LOGGER = logging.getLogger(__name__)

FEEDER_HINTS = ("feed", "pet", "m&c", "molly")


def _load_file_keys() -> dict[str, str]:
    """App signing keys from the local app_keys.json, if present (else blanks)."""
    try:
        keys = AppKeys.load()
    except (OSError, ValueError, KeyError):
        return {field: "" for field in APP_KEY_FIELDS}
    return {field: getattr(keys, field) for field in APP_KEY_FIELDS}


def _feeders_first(devices: dict[str, str]) -> dict[str, str]:
    def _is_feeder(item: tuple[str, str]) -> bool:
        return any(hint in item[1].lower() for hint in FEEDER_HINTS)

    return dict(sorted(devices.items(), key=lambda item: not _is_feeder(item)))


class MollyCodyFeederConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._api: MollyCodyApi | None = None
        self._account: dict[str, Any] = {}
        self._devices: dict[str, dict[str, Any]] = {}
        self._key_defaults: dict[str, str] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[SOURCE_ACCOUNT, SOURCE_TUYA])

    # ------------------------------------------------------------ account
    async def _login(self, user_input: dict[str, Any], keys: AppKeys) -> str | None:
        """Log in and load the devices; returns an error key or None."""
        api = MollyCodyApi(
            async_get_clientsession(self.hass), keys, host=REGIONS[user_input[CONF_REGION]]
        )
        pw_hash = password_hash(user_input[CONF_PASSWORD])
        try:
            await api.login(
                user_input[CONF_EMAIL].strip(), pw_hash, str(user_input[CONF_COUNTRY_CODE]).strip()
            )
            devices = await api.all_devices()
        except MollyCodyAuthError:
            return "invalid_auth"
        except (MollyCodyError, aiohttp.ClientError, TimeoutError):
            _LOGGER.exception("Molly&Cody login failed")
            return "cannot_connect"
        self._api = api
        self._account = {
            CONF_EMAIL: user_input[CONF_EMAIL].strip(),
            CONF_PASSWORD_HASH: pw_hash,
            CONF_COUNTRY_CODE: str(user_input[CONF_COUNTRY_CODE]).strip(),
            CONF_REGION: user_input[CONF_REGION],
            CONF_API_DEVICE_ID: api.device_id,
            CONF_SESSION: api.user.as_dict() if api.user else None,
        }
        self._devices = {
            str(dev.get("devId") or dev.get("id")): dev for dev in devices if dev.get("devId") or dev.get("id")
        }
        return None

    def _account_schema(
        self, defaults: Mapping[str, Any], *, include_keys: bool = False
    ) -> vol.Schema:
        fields: dict[Any, Any] = {
            vol.Required(CONF_EMAIL, default=defaults.get(CONF_EMAIL, "")): TextSelector(
                TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
            ),
            vol.Required(CONF_PASSWORD): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
            ),
            vol.Required(
                CONF_COUNTRY_CODE, default=defaults.get(CONF_COUNTRY_CODE, "39")
            ): str,
            vol.Required(CONF_REGION, default=defaults.get(CONF_REGION, "eu")): SelectSelector(
                SelectSelectorConfig(
                    options=list(REGIONS),
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key=CONF_REGION,
                )
            ),
        }
        if include_keys:
            secret = (CONF_APP_SECRET, CONF_BMP_KEY, CONF_CH_KEY)
            for field in APP_KEY_FIELDS:
                ktype = TextSelectorType.PASSWORD if field in secret else TextSelectorType.TEXT
                fields[vol.Required(field, default=defaults.get(field, ""))] = TextSelector(
                    TextSelectorConfig(type=ktype)
                )
        return vol.Schema(fields)

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if not self._key_defaults:
            self._key_defaults = await self.hass.async_add_executor_job(_load_file_keys)
        errors: dict[str, str] = {}
        if user_input is not None:
            keys = AppKeys.from_entry(user_input)
            error = await self._login(user_input, keys)
            if error:
                errors["base"] = error
            elif not self._devices:
                errors["base"] = "no_devices"
            else:
                self._account.update({field: user_input[field] for field in APP_KEY_FIELDS})
                return await self.async_step_account_device()
        return self.async_show_form(
            step_id="account",
            data_schema=self._account_schema(
                {**self._key_defaults, **(user_input or {})}, include_keys=True
            ),
            errors=errors,
        )

    async def async_step_account_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        names = {
            dev_id: str(dev.get("name") or dev_id) for dev_id, dev in self._devices.items()
        }
        if user_input is not None:
            dev_id = user_input[CONF_DEVICE_ID]
            device = self._devices[dev_id]
            await self.async_set_unique_id(dev_id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=names[dev_id],
                data={
                    CONF_SOURCE: SOURCE_ACCOUNT,
                    **self._account,
                    CONF_DEVICE_ID: dev_id,
                    CONF_NAME: names[dev_id],
                    CONF_PRODUCT_ID: device.get("productId"),
                    CONF_LOCAL_KEY: device.get("localKey"),
                    CONF_HOST: (user_input.get(CONF_HOST) or "").strip(),
                },
            )
        ordered = _feeders_first(names)
        return self.async_show_form(
            step_id="account_device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE_ID, default=next(iter(ordered))): vol.In(ordered),
                    vol.Optional(CONF_HOST, default=""): str,
                }
            ),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            keys = await self.hass.async_add_executor_job(AppKeys.from_entry, entry.data)
            error = await self._login(user_input, keys)
            if error:
                errors["base"] = error
            else:
                device = self._devices.get(entry.data[CONF_DEVICE_ID], {})
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        **self._account,
                        CONF_LOCAL_KEY: device.get("localKey") or entry.data.get(CONF_LOCAL_KEY),
                    },
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self._account_schema(user_input or entry.data),
            errors=errors,
        )

    # ------------------------------------------------------------ tuya
    async def async_step_tuya(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        devices: dict[str, str] = {}
        for device in iter_tuya_devices(self.hass):
            name = getattr(device, "name", device.id)
            product = getattr(device, "product_name", "") or ""
            devices[device.id] = f"{name} ({product})" if product else name

        if not devices:
            return self.async_abort(reason="no_tuya_devices")

        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID]
            await self.async_set_unique_id(device_id)
            self._abort_if_unique_id_configured()
            host = (user_input.get(CONF_HOST) or "").strip()
            return self.async_create_entry(
                title=devices.get(device_id, device_id),
                data={CONF_DEVICE_ID: device_id, CONF_HOST: host},
            )

        ordered = _feeders_first(devices)
        return self.async_show_form(
            step_id="tuya",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE_ID, default=next(iter(ordered))): vol.In(ordered),
                    vol.Optional(CONF_HOST, default=""): str,
                }
            ),
        )
