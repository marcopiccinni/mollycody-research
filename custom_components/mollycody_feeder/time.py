"""Time: the time of each editable meal slot (editor of the DP 207 schedule)."""

from __future__ import annotations

from datetime import time as dtime

from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .entity import FeederEntity
from .feeder import MEAL_SLOTS, Feeder


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        MealSlotTime(runtime.explorer, runtime.feeder, i) for i in range(MEAL_SLOTS)
    )


class MealSlotTime(FeederEntity, TimeEntity):
    """Time of one meal slot; change it to update the feeder schedule."""

    _attr_icon = "mdi:clock-edit-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, explorer, feeder: Feeder, index: int) -> None:
        super().__init__(explorer, f"meal_slot_{index}_time")
        self._feeder = feeder
        self._index = index
        self._attr_translation_key = "meal_slot_time"
        self._attr_translation_placeholders = {"slot": str(index + 1)}

    @property
    def native_value(self) -> dtime | None:
        return self._feeder.slot_time(self._index)

    async def async_set_value(self, value: dtime) -> None:
        self._feeder.set_slot_time(self._index, value)
        await self._feeder.async_apply_slots()
        self.async_write_ha_state()
