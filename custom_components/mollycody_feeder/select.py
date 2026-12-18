"""Selects: enum camera datapoints (night vision, motion sensitivity)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .const import (
    DP_MOTION_SENSITIVITY,
    DP_NIGHT_VISION,
    MOTION_SENSITIVITY_OPTIONS,
    NIGHT_VISION_OPTIONS,
)
from .entity import FeederEntity
from .feeder import Feeder


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    explorer = runtime.explorer
    feeder = runtime.feeder
    async_add_entities(
        [
            DpSelect(
                explorer,
                feeder,
                "night_vision",
                DP_NIGHT_VISION,
                NIGHT_VISION_OPTIONS,
                "mdi:weather-night",
            ),
            DpSelect(
                explorer,
                feeder,
                "motion_sensitivity",
                DP_MOTION_SENSITIVITY,
                MOTION_SENSITIVITY_OPTIONS,
                "mdi:motion-sensor",
            ),
        ]
    )


class DpSelect(FeederEntity, SelectEntity):
    """An enum datapoint exposed as a select."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        explorer,
        feeder: Feeder,
        key: str,
        dp: str,
        value_to_option: dict[str, str],
        icon: str,
    ) -> None:
        super().__init__(explorer, key)
        self._feeder = feeder
        self._dp = dp
        self._value_to_option = value_to_option
        self._option_to_value = {opt: val for val, opt in value_to_option.items()}
        self._attr_icon = icon
        self._attr_options = list(value_to_option.values())

    @property
    def available(self) -> bool:
        return self._feeder.available

    @property
    def current_option(self) -> str | None:
        value = self._explorer.local_dps.get(self._dp)
        if value is None:
            value = self._explorer.cloud_dps.get(self._dp)
        return self._value_to_option.get(str(value)) if value is not None else None

    async def async_select_option(self, option: str) -> None:
        value = self._option_to_value[option]
        try:
            await self._feeder.async_set_dps({self._dp: value})
        except RuntimeError as err:
            raise HomeAssistantError(str(err)) from err
        # Reflect immediately; the device confirms with its own DP push.
        self._explorer.local_dps[self._dp] = value
        self.async_write_ha_state()
