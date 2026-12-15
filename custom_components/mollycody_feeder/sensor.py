"""Sensors: meal plan, last meal (portions, source, time) and diagnostic raw datapoints."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .entity import FeederEntity
from .explorer import short, short_dict
from .feeder import DP_MEAL_PLAN, Feeder

LAST_CHANGES_IN_ATTRIBUTES = 20


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    explorer = entry.runtime_data.explorer
    feeder = entry.runtime_data.feeder
    async_add_entities(
        [
            LastMealPortions(explorer, feeder),
            LastMealSource(explorer, feeder),
            LastFeedTime(explorer, feeder),
            MealPlan(explorer, feeder),
            RawDps(explorer, "local_dps", local=True),
            RawDps(explorer, "cloud_dps", local=False),
            LastChange(explorer, "last_change"),
        ]
    )


class RawDps(FeederEntity, SensorEntity):
    """Number of known datapoints; values in the attributes."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, explorer, key: str, *, local: bool) -> None:
        super().__init__(explorer, key)
        self._local = local

    @property
    def _dps(self) -> dict[str, Any]:
        return self._explorer.local_dps if self._local else self._explorer.cloud_dps

    @property
    def native_value(self) -> int:
        return len(self._dps)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"dps": short_dict(dict(self._dps))}


class LastChange(FeederEntity, SensorEntity):
    """Last datapoint change, e.g. 'cloud dp 15: 0 -> 1'."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str | None:
        change = self._explorer.last_change
        if change is None:
            return None
        text = f"{change['source']} dp {change['dp']}: {change['old']} -> {change['new']}"
        return str(short(text))[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        changes = list(self._explorer.changes)[-LAST_CHANGES_IN_ATTRIBUTES:]
        return {"recent_changes": changes, "last_command": self._explorer.last_command}


class _FeederSensor(FeederEntity, SensorEntity):
    def __init__(self, explorer, feeder: Feeder, key: str) -> None:
        super().__init__(explorer, key)
        self._feeder = feeder


class LastMealPortions(_FeederSensor):
    """Portions dispensed by the last meal."""

    _attr_icon = "mdi:food-drumstick-outline"
    _attr_native_unit_of_measurement = "porzioni"

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "last_meal_portions")

    @property
    def native_value(self) -> int | None:
        report = self._feeder.current_report
        return report.portions if report else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        report = self._feeder.current_report
        return {
            "raw": report.raw if report else None,
            "result": report.result if report else None,
            "meal_plan_raw": self._explorer.local_dps.get(DP_MEAL_PLAN),
        }


class LastMealSource(_FeederSensor):
    """Who triggered the last meal: schedule, button (or other)."""

    _attr_icon = "mdi:source-branch"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["schedule", "button", "other"]

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "last_meal_source")

    @property
    def native_value(self) -> str | None:
        report = self._feeder.current_report
        return report.source if report else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        report = self._feeder.current_report
        return {"source_code": report.source_code if report else None}


class LastFeedTime(_FeederSensor, RestoreSensor):
    """When Home Assistant last saw the feeder dispense food."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "last_feed")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if self._feeder.last_feed is None and last is not None:
            value = last.native_value
            if hasattr(value, "tzinfo"):
                self._feeder.last_feed = value

    @property
    def native_value(self):
        return self._feeder.last_feed


class MealPlan(_FeederSensor):
    """Meal plan stored in the feeder: number of active meals, details in the attributes."""

    _attr_icon = "mdi:calendar-clock"
    _attr_native_unit_of_measurement = "pasti"

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "meal_plan")

    @property
    def native_value(self) -> int | None:
        meals = self._feeder.meal_plan
        return None if meals is None else sum(1 for meal in meals if meal.enabled)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        meals = self._feeder.meal_plan or []
        enabled = sorted((m for m in meals if m.enabled), key=lambda m: (m.hour, m.minute))
        return {
            "meals": [meal.as_dict() for meal in meals],
            "next_times": [meal.time for meal in enabled],
            "daily_portions": sum(m.portions for m in enabled if m.days == 0x7F),
            "raw": short(self._feeder.meal_plan_raw),
        }
