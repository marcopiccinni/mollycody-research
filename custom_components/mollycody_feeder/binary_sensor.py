"""Binary sensors: local connection status."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .entity import FeederEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    explorer = entry.runtime_data.explorer
    async_add_entities([LocalConnection(explorer, "local_connection")])


class LocalConnection(FeederEntity, BinarySensorEntity):
    """On when the feeder answers on the local network."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        return self._explorer.local_connected

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        explorer = self._explorer
        return {
            "ip": explorer.local_ip,
            "protocol_version": explorer.local_version,
            "error": explorer.local_error,
            "attempts": explorer.local_attempts,
            "cloud_tap_active": explorer.cloud_tap_active,
        }
