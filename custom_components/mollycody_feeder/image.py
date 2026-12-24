"""Image: the latest camera motion snapshot (DP 212).

The feeder uploads a JPEG to Molly&Cody cloud storage on every motion
detection and reports it in DP 212 (bucket + object path + per-file AES key).
This entity downloads that object (SigV4 pre-signed GET) and decrypts it
(AES-128-CBC, see mc_api.decrypt_media) so the snapshot shows up in Home
Assistant. Only the account source has the API client needed for this.
"""

from __future__ import annotations

import logging

import aiohttp

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import FeederConfigEntry
from .entity import FeederEntity
from .feeder import MotionEvent
from .mc_api import MollyCodyError

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    # Fetching+decrypting the snapshot needs the Molly&Cody cloud client; only
    # the account source has it (the Tuya source has no media access here).
    if runtime.api is None or getattr(runtime.feeder, "media_fetch", None) is None:
        return
    async_add_entities([FeederMotionImage(hass, runtime.explorer, runtime.feeder)])


class FeederMotionImage(FeederEntity, ImageEntity):
    """The most recent motion snapshot captured by the camera."""

    _attr_translation_key = "motion_snapshot"
    _attr_content_type = "image/jpeg"
    _attr_icon = "mdi:motion-sensor"

    def __init__(self, hass: HomeAssistant, explorer, feeder) -> None:
        FeederEntity.__init__(self, explorer, "motion_snapshot")
        ImageEntity.__init__(self, hass)
        self._feeder = feeder
        self._cached_path: str | None = None
        self._cached_bytes: bytes | None = None

    async def async_added_to_hass(self) -> None:
        await ImageEntity.async_added_to_hass(self)
        self.async_on_remove(self._explorer.add_listener(self.async_write_ha_state))
        if self._feeder.last_motion_at is not None:
            self._attr_image_last_updated = self._feeder.last_motion_at
        self.async_on_remove(self._feeder.add_motion_listener(self._on_motion))

    @callback
    def _on_motion(self, event: MotionEvent) -> None:
        self._attr_image_last_updated = self._feeder.last_motion_at or dt_util.utcnow()
        # A new motion means a new snapshot: drop the cache so the next read
        # (triggered by HA because image_last_updated changed) re-downloads it.
        self._cached_bytes = None
        self._cached_path = None
        self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        motion = self._feeder.last_motion
        if motion is None or motion.snapshot is None or not motion.bucket:
            return None
        path, key = motion.snapshot
        if self._cached_bytes is not None and self._cached_path == path:
            return self._cached_bytes
        fetch = self._feeder.media_fetch
        if fetch is None:
            return None
        try:
            data = await fetch(motion.bucket, path, key)
        except (MollyCodyError, aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("Could not fetch motion snapshot: %s", err)
            return None
        if not data:
            return None
        self._cached_bytes = data
        self._cached_path = path
        return data
