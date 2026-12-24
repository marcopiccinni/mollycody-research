"""Sensors: meal plan, last meal (portions, source, time) and diagnostic raw datapoints."""

from __future__ import annotations

from typing import Any

from datetime import date

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfMass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import FeederConfigEntry
from .entity import FeederEntity
from .explorer import short, short_dict
from .feeder import DP_MEAL_PLAN, SOURCE_OPTIONS, Feeder

LAST_CHANGES_IN_ATTRIBUTES = 20

# Datapoints already surfaced by dedicated entities (switch/select/sensor/number/
# time/event). Every OTHER datapoint the device reports is exposed as a generic
# diagnostic sensor below, so nothing is hidden — disable the ones you don't need.
MAPPED_DPS = frozenset(
    {
        "101",  # status LED (switch)
        "103",  # flip image (switch)
        "104",  # watermark (switch)
        "106",  # motion sensitivity (select)
        "108",  # night vision (select)
        "134",  # motion detection (switch)
        "201",  # feed / portions (button/number)
        "202",  # max portions (sensor)
        "206",  # feed report (sensors)
        "207",  # meal plan (time/number)
        "212",  # motion event (event/binary_sensor)
    }
)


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
            LastFeedResult(explorer, feeder),
            MaxPortions(explorer, feeder),
            LastFeedTime(explorer, feeder),
            NextFeedTime(explorer, feeder),
            NextFeedPortions(explorer, feeder),
            FoodDispensedToday(explorer, feeder),
            FoodPlannedToday(explorer, feeder),
            LastMealGrams(explorer, feeder),
            NextFeedGrams(explorer, feeder),
            FoodDispensedTodayGrams(explorer, feeder),
            FoodPlannedTodayGrams(explorer, feeder),
            MealPlan(explorer, feeder),
            RawDps(explorer, "local_dps", local=True),
            RawDps(explorer, "cloud_dps", local=False),
            LastChange(explorer, "last_change"),
        ]
    )

    # Expose every other datapoint as a generic diagnostic sensor. We seed the
    # known-but-unmapped datapoints of this model, and also add any further
    # datapoint the device reports later (disable the ones you don't need).
    seed = ("203", "204", "205", "208", "255")
    added: set[str] = set()

    @callback
    def _expose_unmapped() -> None:
        new: list[DpSensor] = []
        for dp in (*seed, *explorer.local_dps, *explorer.cloud_dps):
            dp = str(dp)
            if dp in MAPPED_DPS or dp in added:
                continue
            added.add(dp)
            new.append(DpSensor(explorer, dp))
        if new:
            async_add_entities(new)

    _expose_unmapped()
    entry.async_on_unload(explorer.add_listener(_expose_unmapped))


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


class DpSensor(FeederEntity, SensorEntity):
    """A raw datapoint with no dedicated entity, as a diagnostic sensor.

    Local value wins over cloud; shows unknown while the datapoint is absent.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, explorer, dp: str) -> None:
        super().__init__(explorer, f"dp_{dp}")
        self._dp = dp
        # No per-DP translations: name these generically ("Datapoint 203").
        self._attr_translation_key = None
        self._attr_name = f"Datapoint {dp}"

    @property
    def native_value(self) -> str | None:
        val = self._explorer.local_dps.get(self._dp)
        if val is None:
            val = self._explorer.cloud_dps.get(self._dp)
        if val is None:
            return None
        return str(short(val))[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"dp": self._dp}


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
        changes = self._explorer.useful_changes(LAST_CHANGES_IN_ATTRIBUTES)
        return {"recent_changes": changes, "last_command": self._explorer.last_command}


class _FeederSensor(FeederEntity, SensorEntity):
    def __init__(self, explorer, feeder: Feeder, key: str) -> None:
        super().__init__(explorer, key)
        self._feeder = feeder


class LastMealPortions(_FeederSensor):
    """Portions dispensed by the last meal."""

    _attr_icon = "mdi:food-drumstick-outline"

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
    """Who triggered the last meal: schedule, button, Home Assistant or remote."""

    _attr_icon = "mdi:source-branch"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = SOURCE_OPTIONS

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "last_meal_source")

    @property
    def native_value(self) -> str | None:
        return self._feeder.current_source

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        report = self._feeder.current_report
        return {"source_code": report.source_code if report else None}


FEED_RESULT_OK = "ok"
FEED_RESULT_ERROR = "error"


class LastFeedResult(_FeederSensor):
    """Outcome of the last feed (DP 206 result byte): ok or error.

    Only result 0 is confirmed as success; any other code is surfaced as
    ``error`` with the raw code in the attributes (e.g. jam or empty hopper).
    """

    _attr_icon = "mdi:check-circle-outline"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [FEED_RESULT_OK, FEED_RESULT_ERROR]

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "last_feed_result")

    @property
    def native_value(self) -> str | None:
        report = self._feeder.current_report
        if report is None:
            return None
        return FEED_RESULT_OK if report.result == 0 else FEED_RESULT_ERROR

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        report = self._feeder.current_report
        return {"result_code": report.result if report else None}


class MaxPortions(_FeederSensor):
    """Maximum portions the feeder accepts in a single feed (DP 202)."""

    _attr_icon = "mdi:counter"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "max_portions")

    @property
    def native_value(self) -> int:
        return self._feeder.max_portions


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


class NextFeedTime(_FeederSensor):
    """When the feeder's schedule will next dispense food."""

    _attr_icon = "mdi:clock-time-four-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "next_feed")

    @property
    def native_value(self):
        nxt = self._feeder.next_meal
        return nxt[0] if nxt else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        nxt = self._feeder.next_meal
        meal = nxt[1] if nxt else None
        return {
            "portions": meal.portions if meal else None,
            "time": meal.time if meal else None,
            "weekdays": meal.weekdays if meal else None,
        }


class NextFeedPortions(_FeederSensor):
    """Portions the next scheduled meal will dispense."""

    _attr_icon = "mdi:food-drumstick-outline"
    _attr_native_unit_of_measurement = "porzioni"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "next_feed_portions")

    @property
    def native_value(self) -> int | None:
        nxt = self._feeder.next_meal
        return nxt[1].portions if nxt else None


class FoodDispensedToday(_FeederSensor, RestoreSensor):
    """Portions dispensed so far today, counting every feed (schedule, button, HA, app)."""

    _attr_icon = "mdi:bowl-mix-outline"
    _attr_native_unit_of_measurement = "porzioni"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "food_today")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        state = await self.async_get_last_state()
        if last is None or last.native_value is None or state is None:
            return
        stored_day = state.attributes.get("day")
        try:
            day = date.fromisoformat(stored_day) if stored_day else None
            value = int(last.native_value)
        except (TypeError, ValueError):
            return
        if day == dt_util.now().date():
            self._feeder.seed_food_today(value, day)

    @property
    def native_value(self) -> int:
        return self._feeder.food_dispensed_today

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"day": dt_util.now().date().isoformat()}


class FoodPlannedToday(_FeederSensor):
    """Portions the schedule plans for the whole current day."""

    _attr_icon = "mdi:bowl-outline"
    _attr_native_unit_of_measurement = "porzioni"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "food_planned_today")

    @property
    def native_value(self) -> int | None:
        return self._feeder.planned_food_today

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        planned = self._feeder.planned_food_today
        dispensed = self._feeder.food_dispensed_today
        remaining = None if planned is None else max(planned - dispensed, 0)
        return {"dispensed_today": dispensed, "remaining_today": remaining}


class _GramsSensor(_FeederSensor):
    """Base for weight sensors: portions * grams-per-portion, in grams."""

    _attr_icon = "mdi:scale"
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.GRAMS

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"grams_per_portion": self._feeder.grams_per_portion}


class LastMealGrams(_GramsSensor):
    """Weight dispensed by the last meal, in grams."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "last_meal_grams")

    @property
    def native_value(self) -> float | None:
        report = self._feeder.current_report
        return self._feeder.grams(report.portions if report else None)


class NextFeedGrams(_GramsSensor):
    """Weight the next scheduled meal will dispense, in grams."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "next_feed_grams")

    @property
    def native_value(self) -> float | None:
        nxt = self._feeder.next_meal
        return self._feeder.grams(nxt[1].portions if nxt else None)


class FoodDispensedTodayGrams(_GramsSensor):
    """Weight dispensed so far today, in grams (all sources)."""

    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "food_today_grams")

    @property
    def native_value(self) -> float | None:
        return self._feeder.grams(self._feeder.food_dispensed_today)


class FoodPlannedTodayGrams(_GramsSensor):
    """Weight the schedule plans for the whole current day, in grams."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, feeder, "food_planned_today_grams")

    @property
    def native_value(self) -> float | None:
        return self._feeder.grams(self._feeder.planned_food_today)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        planned = self._feeder.planned_food_today
        dispensed = self._feeder.food_dispensed_today
        remaining = None if planned is None else max(planned - dispensed, 0)
        return {
            "grams_per_portion": self._feeder.grams_per_portion,
            "dispensed_today_grams": self._feeder.grams(dispensed),
            "remaining_today_grams": self._feeder.grams(remaining),
        }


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
