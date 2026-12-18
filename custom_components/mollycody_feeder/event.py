"""Event: fired every time the feeder dispenses food (schedule, button or HA)."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .entity import FeederEntity
from .feeder import FeedReport, MotionEvent


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        [
            FeedEvent(runtime.explorer, runtime.feeder),
            MotionDetectedEvent(runtime.explorer, runtime.feeder),
        ]
    )


class FeedEvent(FeederEntity, EventEntity):
    """Use it as an automation trigger: 'when the feeder has fed'."""

    _attr_icon = "mdi:bowl-mix"
    _attr_event_types = ["fed"]

    def __init__(self, explorer, feeder) -> None:
        super().__init__(explorer, "feed_event")
        self._feeder = feeder

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._feeder.add_feed_listener(self._on_feed))

    @callback
    def _on_feed(self, report: FeedReport) -> None:
        self._trigger_event(
            "fed",
            {
                "portions": report.portions,
                "source": self._feeder.last_source or report.source,
                "source_code": report.source_code,
                "result": report.result,
            },
        )
        self.async_write_ha_state()


class MotionDetectedEvent(FeederEntity, EventEntity):
    """Fired when the camera detects motion (DP 212)."""

    _attr_icon = "mdi:motion-sensor"
    _attr_device_class = EventDeviceClass.MOTION
    _attr_event_types = ["motion"]

    def __init__(self, explorer, feeder) -> None:
        super().__init__(explorer, "motion_event")
        self._feeder = feeder

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._feeder.add_motion_listener(self._on_motion))

    @callback
    def _on_motion(self, event: MotionEvent) -> None:
        self._trigger_event(
            "motion",
            {
                "time": event.time,
                "cmd": event.cmd,
                "snapshot": event.snapshot[0] if event.snapshot else None,
            },
        )
        self.async_write_ha_state()
