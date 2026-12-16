"""Diagnostics: everything the explorer has seen (secrets redacted)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import FeederConfigEntry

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
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FeederConfigEntry
) -> dict[str, Any]:
    explorer = entry.runtime_data.explorer
    return async_redact_data(
        {
            "integration_version": "0.4.2",
            "entry": dict(entry.data),
            "explorer": explorer.snapshot(),
        },
        TO_REDACT,
    )
