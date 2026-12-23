"""Camera: live feeder video served by the external go2rtc white-label fork.

The video is produced by our forked go2rtc (which speaks the Molly&Cody Tuya
white-label WebRTC/MQTT protocol) and exposed here as a standard HA camera.
``stream_source`` returns the fork's RTSP URL; when Home Assistant's first-party
go2rtc integration is pointed at the same fork it transparently upgrades the
feed to low-latency WebRTC in the dashboard, with HLS as fallback.

Privacy: while ``explorer.privacy_on`` is set (by the Privacy switch) the entity
goes unavailable and both the stream and snapshots are dropped, so no new live
view or picture can be opened.
"""

from __future__ import annotations

import aiohttp

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .const import (
    CONF_GO2RTC_RTSP,
    CONF_GO2RTC_URL,
    CONF_STREAM_NAME,
    DEFAULT_GO2RTC_RTSP,
    DEFAULT_GO2RTC_URL,
    DEFAULT_STREAM_NAME,
)
from .entity import FeederEntity
from .feeder import Feeder


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FeederConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    data = {**entry.data, **entry.options}
    async_add_entities(
        [
            FeederCamera(
                runtime.explorer,
                runtime.feeder,
                data.get(CONF_GO2RTC_URL, DEFAULT_GO2RTC_URL).rstrip("/"),
                data.get(CONF_GO2RTC_RTSP, DEFAULT_GO2RTC_RTSP).rstrip("/"),
                data.get(CONF_STREAM_NAME, DEFAULT_STREAM_NAME),
            )
        ]
    )


class FeederCamera(FeederEntity, Camera):
    """Live feeder camera backed by the external forked go2rtc."""

    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(
        self,
        explorer,
        feeder: Feeder,
        base_url: str,
        rtsp_url: str,
        stream_name: str,
    ) -> None:
        FeederEntity.__init__(self, explorer, "camera")
        Camera.__init__(self)  # Camera has its own __init__ (sets stream internals)
        self._feeder = feeder
        self._base = base_url
        self._rtsp = rtsp_url
        self._stream = stream_name

    @property
    def available(self) -> bool:
        # Unavailable while privacy is on: blocks new streams and snapshots.
        return self._feeder.available and not self._explorer.privacy_on

    @property
    def is_streaming(self) -> bool:
        return not self._explorer.privacy_on

    async def stream_source(self) -> str | None:
        if self._explorer.privacy_on:
            return None
        return f"{self._rtsp}/{self._stream}"

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        if self._explorer.privacy_on:
            return None
        # go2rtc native snapshot endpoint (decodes a keyframe to jpeg).
        url = f"{self._base}/api/frame.jpeg?src={self._stream}"
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                if resp.status != 200:
                    return None
                return await resp.read()
        except (aiohttp.ClientError, TimeoutError):
            return None
