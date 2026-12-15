"""Number: portions used by the Feed button and by the feed action default."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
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
    runtime = entry.runtime_data
    async_add_entities([PortionsNumber(runtime.explorer, runtime.feeder)])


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
