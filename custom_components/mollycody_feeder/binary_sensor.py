"""Binary sensors: local connection status."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from . import FeederConfigEntry
from .entity import FeederEntity
from .feeder import Feeder, MotionEvent

# How long the motion sensor stays on after a detection (the device sends one
# event per detection, not a clear; auto-off gives it binary-sensor behaviour).
MOTION_AUTO_OFF = 30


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
            MotionDetected(explorer, feeder, "motion"),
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


class MotionDetected(FeederEntity, BinarySensorEntity):
    """On for a short window after the camera reports motion (DP 212)."""

    _attr_device_class = BinarySensorDeviceClass.MOTION

    def __init__(self, explorer, feeder: Feeder, key: str) -> None:
        super().__init__(explorer, key)
        self._feeder = feeder
        self._attr_is_on = False
        self._cancel_off: CALLBACK_TYPE | None = None
        self._last: MotionEvent | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._feeder.add_motion_listener(self._on_motion))
        self.async_on_remove(self._cancel_timer)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "last_motion": self._last.time if self._last else None,
            "snapshot": self._last.snapshot[0] if self._last and self._last.snapshot else None,
        }

    @callback
    def _cancel_timer(self) -> None:
        if self._cancel_off is not None:
            self._cancel_off()
            self._cancel_off = None

    @callback
    def _on_motion(self, event: MotionEvent) -> None:
        self._last = event
        self._attr_is_on = True
        self._cancel_timer()
        self._cancel_off = async_call_later(self.hass, MOTION_AUTO_OFF, self._turn_off)
        self.async_write_ha_state()

    @callback
    def _turn_off(self, _now) -> None:
        self._cancel_off = None
        self._attr_is_on = False
        self.async_write_ha_state()
