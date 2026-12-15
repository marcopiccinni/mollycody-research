"""Button: dispense food now."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .entity import FeederEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    async_add_entities([FeedButton(runtime.explorer, runtime.feeder)])


class FeedButton(FeederEntity, ButtonEntity):
    """Dispense the number of portions set in the 'Portions' entity."""

    _attr_icon = "mdi:food-drumstick"

    def __init__(self, explorer, feeder) -> None:
        super().__init__(explorer, "feed")
        self._feeder = feeder

    @property
    def available(self) -> bool:
        return self._feeder.available

    async def async_press(self) -> None:
        try:
            await self._feeder.async_feed(self._feeder.portions_setting)
        except RuntimeError as err:
            raise HomeAssistantError(str(err)) from err
