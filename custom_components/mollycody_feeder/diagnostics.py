"""Diagnostics: everything the explorer has seen (secrets redacted)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import FeederConfigEntry
from .const import APP_KEY_FIELDS

TO_REDACT = {
    "local_key",
    "localKey",
    "uid",
    "ownerId",
    "lat",
    "lon",
    "token",
    "email",
    "password_hash",
    "session",
    "api_device_id",
    # OEM app signing keys (app_key, app_secret, cert_sha256, bmp_key, ch_key).
    *APP_KEY_FIELDS,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FeederConfigEntry
) -> dict[str, Any]:
    explorer = entry.runtime_data.explorer
    return async_redact_data(
        {
            "integration_version": "0.7.0",
            "entry": dict(entry.data),
            "explorer": explorer.snapshot(),
        },
        TO_REDACT,
    )
