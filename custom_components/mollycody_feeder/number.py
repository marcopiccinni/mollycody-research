"""Number: portions used by the Feed button and by the feed action default."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode, RestoreNumber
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
    entities: list[FeederEntity] = [
        PortionsNumber(runtime.explorer, runtime.feeder),
        GramsPerPortion(runtime.explorer, runtime.feeder),
    ]
    entities += [
        MealSlotPortions(runtime.explorer, runtime.feeder, i) for i in range(MEAL_SLOTS)
    ]
    async_add_entities(entities)


class PortionsNumber(FeederEntity, RestoreNumber):
    """How many portions the Feed button dispenses (stored in Home Assistant)."""

    _attr_icon = "mdi:counter"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 1
    _attr_native_step = 1

    def __init__(self, explorer, feeder) -> None:
        super().__init__(explorer, "portions")
        self._feeder = feeder

    @property
    def native_max_value(self) -> float:
        return self._feeder.max_portions

    @property
    def native_value(self) -> float:
        return self._feeder.portions_setting

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._feeder.portions_setting = max(1, int(last.native_value))

    async def async_set_native_value(self, value: float) -> None:
        self._feeder.portions_setting = max(1, int(value))
        self.async_write_ha_state()


class GramsPerPortion(FeederEntity, RestoreNumber):
    """Weight of one portion, in grams (local setting for the weight sensors)."""

    _attr_icon = "mdi:scale"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.1
    _attr_native_max_value = 100
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "g"

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, "grams_per_portion")
        self._feeder = feeder

    @property
    def native_value(self) -> float:
        return self._feeder.grams_per_portion

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._feeder.grams_per_portion = max(0.1, float(last.native_value))

    async def async_set_native_value(self, value: float) -> None:
        self._feeder.grams_per_portion = max(0.1, float(value))
        # Refresh the weight sensors, which derive from this value.
        self._explorer.notify()
        self.async_write_ha_state()


class MealSlotPortions(FeederEntity, NumberEntity):
    """Portions of one meal slot (0 = slot off); change it to update the schedule."""

    _attr_icon = "mdi:food-drumstick-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "porzioni"

    def __init__(self, explorer, feeder: Feeder, index: int) -> None:
        super().__init__(explorer, f"meal_slot_{index}_portions")
        self._feeder = feeder
        self._index = index
        self._attr_translation_key = "meal_slot_portions"
        self._attr_translation_placeholders = {"slot": str(index + 1)}

    @property
    def native_max_value(self) -> float:
        return self._feeder.max_portions

    @property
    def native_value(self) -> float:
        return self._feeder.slot_portions(self._index)

    async def async_set_native_value(self, value: float) -> None:
        self._feeder.set_slot_portions(self._index, int(value))
        await self._feeder.async_apply_slots()
        self.async_write_ha_state()
