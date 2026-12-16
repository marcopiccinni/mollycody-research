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
from .feeder import Feeder


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    explorer = entry.runtime_data.explorer
    feeder = entry.runtime_data.feeder
    async_add_entities(
        [
            LocalConnection(explorer, "local_connection"),
            FeedProblem(explorer, feeder, "feed_problem"),
        ]
    )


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


class FeedProblem(FeederEntity, BinarySensorEntity):
    """On when the last feed reported a non-zero result (jam, empty hopper, ...)."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, explorer, feeder: Feeder, key: str) -> None:
        super().__init__(explorer, key)
        self._feeder = feeder

    @property
    def is_on(self) -> bool | None:
        report = self._feeder.current_report
        if report is None:
            return None
        return report.result != 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        report = self._feeder.current_report
        return {"result_code": report.result if report else None}
