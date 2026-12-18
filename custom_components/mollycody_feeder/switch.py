"""Switches: camera on/off controls, motion detection and schedule pause."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import FeederConfigEntry
from .const import DP_FLIP, DP_MOTION, DP_STATUS_LED, DP_WATERMARK
from .entity import FeederEntity
from .feeder import DP_MEAL_PLAN, Feeder
from . import meal_plan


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
            DpSwitch(explorer, feeder, "motion_detection", DP_MOTION, "mdi:motion-sensor"),
            DpSwitch(
                explorer,
                feeder,
                "status_led",
                DP_STATUS_LED,
                "mdi:led-on",
                EntityCategory.CONFIG,
            ),
            DpSwitch(
                explorer,
                feeder,
                "flip_image",
                DP_FLIP,
                "mdi:flip-vertical",
                EntityCategory.CONFIG,
            ),
            DpSwitch(
                explorer,
                feeder,
                "timestamp_watermark",
                DP_WATERMARK,
                "mdi:watermark",
                EntityCategory.CONFIG,
            ),
            SchedulePause(explorer, feeder),
            PrivacySwitch(explorer, feeder),
        ]
    )


class DpSwitch(FeederEntity, SwitchEntity):
    """A boolean datapoint exposed as a switch."""

    def __init__(
        self,
        explorer,
        feeder: Feeder,
        key: str,
        dp: str,
        icon: str,
        category: EntityCategory | None = None,
    ) -> None:
        super().__init__(explorer, key)
        self._feeder = feeder
        self._dp = dp
        self._attr_icon = icon
        if category is not None:
            self._attr_entity_category = category

    @property
    def available(self) -> bool:
        return self._feeder.available

    @property
    def is_on(self) -> bool | None:
        value = self._explorer.local_dps.get(self._dp)
        if value is None:
            value = self._explorer.cloud_dps.get(self._dp)
        if value is None:
            return None
        return bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(False)

    async def _write(self, value: bool) -> None:
        try:
            await self._feeder.async_set_dps({self._dp: value})
        except RuntimeError as err:
            raise HomeAssistantError(str(err)) from err
        # Reflect immediately; the device confirms with its own DP push.
        self._explorer.local_dps[self._dp] = value
        self.async_write_ha_state()


class SchedulePause(FeederEntity, SwitchEntity, RestoreEntity):
    """On while the meal schedule is active.

    Turning it off saves the current table and clears DP 207 so no scheduled
    meal fires; turning it on writes the saved table back. The saved table is
    kept across restarts, so pausing never loses the schedule.
    """

    _attr_icon = "mdi:calendar-clock"

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, "schedule_active")
        self._feeder = feeder
        self._saved_raw: str | None = None

    @property
    def available(self) -> bool:
        return self._feeder.available

    @property
    def is_on(self) -> bool:
        return bool(self._feeder.meal_plan)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"saved_plan": self._saved_raw}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            saved = last.attributes.get("saved_plan")
            if saved:
                self._saved_raw = saved

    async def async_turn_off(self, **kwargs: Any) -> None:
        raw = self._feeder.meal_plan_raw
        if raw:
            self._saved_raw = raw
        await self._write(meal_plan.encode([]))

    async def async_turn_on(self, **kwargs: Any) -> None:
        if not self._saved_raw:
            return
        await self._write(self._saved_raw)

    async def _write(self, raw: str) -> None:
        try:
            await self._feeder.async_set_dps({DP_MEAL_PLAN: raw})
        except RuntimeError as err:
            raise HomeAssistantError(str(err)) from err
        # Reflect immediately; the device confirms with its own DP push. This
        # also refreshes the meal-plan / next-feed sensors (they read DP 207).
        self._explorer.local_dps[DP_MEAL_PLAN] = raw
        self._explorer.notify()
        self.async_write_ha_state()


class PrivacySwitch(FeederEntity, SwitchEntity, RestoreEntity):
    """Single privacy toggle for the camera.

    On: remember the current motion-detection (DP 134) and status-LED (DP 101)
    values, then turn both off and raise ``explorer.privacy_on`` (which a future
    camera entity reads to drop the live stream). Off: lower the flag and restore
    the remembered values. The on/off state and the remembered values survive a
    restart, so the switch never loses what to restore.
    """

    _attr_icon = "mdi:eye-off"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, explorer, feeder: Feeder) -> None:
        super().__init__(explorer, "privacy")
        self._feeder = feeder
        self._attr_is_on = False
        # Values of DP 134 / DP 101 to restore when privacy is turned off.
        self._saved: dict[str, bool] = {}

    @property
    def available(self) -> bool:
        return self._feeder.available

    def _current(self, dp: str) -> bool:
        value = self._explorer.local_dps.get(dp)
        if value is None:
            value = self._explorer.cloud_dps.get(dp)
        # Default to "on" so turning privacy off re-enables motion/LED even when
        # the device has not reported these DPs yet.
        return True if value is None else bool(value)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            self._attr_is_on = last.state == "on"
            self._explorer.privacy_on = self._attr_is_on
            saved = last.attributes.get("saved")
            if isinstance(saved, dict):
                self._saved = {str(k): bool(v) for k, v in saved.items()}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"saved": self._saved}

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._saved = {DP_MOTION: self._current(DP_MOTION), DP_STATUS_LED: self._current(DP_STATUS_LED)}
        self._explorer.privacy_on = True
        await self._write({DP_MOTION: False, DP_STATUS_LED: False}, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        restore = self._saved or {DP_MOTION: True, DP_STATUS_LED: True}
        self._explorer.privacy_on = False
        await self._write(restore, False)

    async def _write(self, dps: dict[str, bool], is_on: bool) -> None:
        try:
            await self._feeder.async_set_dps(dps)
        except RuntimeError as err:
            # Keep the flag consistent with the device state on failure.
            self._explorer.privacy_on = not is_on
            raise HomeAssistantError(str(err)) from err
        # Reflect immediately; the device confirms with its own DP push.
        self._explorer.local_dps.update(dps)
        self._attr_is_on = is_on
        self._explorer.notify()
        self.async_write_ha_state()
