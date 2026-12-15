"""Access to the devices of the official Tuya integration.

The official integration keeps a ``tuya_sharing.Manager`` per config entry.
Its ``device_map`` holds ``CustomerDevice`` objects that also carry the
device ``local_key``, which we reuse for local (LAN) communication.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from homeassistant.core import HomeAssistant

from .const import TUYA_DOMAIN


def _manager_from_entry(entry: Any) -> Any | None:
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return None
    # HA >= 2025: runtime_data is the SharingDeviceListener (has .manager).
    # Older versions: runtime_data is a dataclass with .manager.
    return getattr(runtime, "manager", None)


def iter_tuya_managers(hass: HomeAssistant) -> Iterator[Any]:
    """Yield the tuya_sharing managers of all loaded Tuya entries."""
    for entry in hass.config_entries.async_entries(TUYA_DOMAIN):
        manager = _manager_from_entry(entry)
        if manager is not None and hasattr(manager, "device_map"):
            yield manager


def iter_tuya_devices(hass: HomeAssistant) -> Iterator[Any]:
    """Yield all devices known to the official Tuya integration."""
    for manager in iter_tuya_managers(hass):
        yield from list(manager.device_map.values())


def find_tuya_device(hass: HomeAssistant, device_id: str) -> tuple[Any, Any]:
    """Return (manager, device) for a Tuya device id, or (None, None)."""
    for manager in iter_tuya_managers(hass):
        device = manager.device_map.get(device_id)
        if device is not None:
            return manager, device
    return None, None
