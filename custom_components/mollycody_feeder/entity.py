"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, SOURCE_TUYA, TUYA_DOMAIN
from .explorer import FeederExplorer


class FeederEntity(Entity):
    """Base entity of the feeder device."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, explorer: FeederExplorer, key: str) -> None:
        self._explorer = explorer
        self._attr_unique_id = f"{explorer.device_id}_{key}"
        self._attr_translation_key = key
        # Own device (HA devices belong to a single integration); with the Tuya
        # source it is linked to the device created by the official integration.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, explorer.device_id)},
            name=explorer.name,
            manufacturer="Molly&Cody",
            model=explorer.device_info.get("product_name"),
        )
        if explorer.source == SOURCE_TUYA:
            self._attr_device_info["via_device"] = (TUYA_DOMAIN, explorer.device_id)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._explorer.add_listener(self.async_write_ha_state))
