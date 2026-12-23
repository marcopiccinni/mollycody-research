"""Media player: push TTS / audio clips to the feeder speaker (talk-back).

Audio does not go through the Tuya DP control path. It is sent to the camera's
two-way-audio speaker channel via the external go2rtc fork: HA resolves the
TTS/media URL and asks go2rtc to pull it with ffmpeg and forward it, transcoded
to the camera's G.711 speaker track, over the already-negotiated sendonly audio
track ("stream to camera", go2rtc >= v1.3.0).

Caveat: negotiating the speaker track is necessary but, on this feeder, audio is
only emitted once the fork sends the native speaker-activation (SendSpeaker);
confirm sound on real hardware. The microphone/audio-in direction is a separate,
still-open blocker (go2rtc #2642).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import aiohttp

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    async_process_play_media_url,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FeederConfigEntry
from .const import (
    CONF_GO2RTC_URL,
    CONF_STREAM_NAME,
    DEFAULT_GO2RTC_URL,
    DEFAULT_SPEAKER_CODEC,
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
            FeederSpeaker(
                runtime.explorer,
                runtime.feeder,
                data.get(CONF_GO2RTC_URL, DEFAULT_GO2RTC_URL).rstrip("/"),
                data.get(CONF_STREAM_NAME, DEFAULT_STREAM_NAME),
                DEFAULT_SPEAKER_CODEC,
            )
        ]
    )


class FeederSpeaker(FeederEntity, MediaPlayerEntity):
    """The feeder's camera speaker, as a one-way announcement media player."""

    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_icon = "mdi:bullhorn"
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.BROWSE_MEDIA
    )

    def __init__(
        self,
        explorer,
        feeder: Feeder,
        base_url: str,
        stream_name: str,
        codec: str,
    ) -> None:
        super().__init__(explorer, "speaker")
        self._feeder = feeder
        self._base = base_url
        self._stream = stream_name
        self._codec = codec
        self._attr_state = MediaPlayerState.IDLE

    @property
    def available(self) -> bool:
        return self._feeder.available

    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        # Offer only audio sources (TTS, local media) for the speaker.
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: item.media_content_type.startswith("audio/"),
        )

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        # Resolve a media-source / TTS id to a concrete URL go2rtc can fetch.
        if media_source.is_media_source_id(media_id):
            resolved = await media_source.async_resolve_media(
                self.hass, media_id, self.entity_id
            )
            media_id = resolved.url
        media_id = async_process_play_media_url(self.hass, media_id)

        # Ask go2rtc to pull the file with ffmpeg and forward it to the camera
        # speaker track, transcoded to the negotiated G.711 codec.
        src = f"ffmpeg:{media_id}#audio={self._codec}#input=file"
        query = urlencode({"dst": self._stream, "src": src})
        session = async_get_clientsession(self.hass)
        self._attr_state = MediaPlayerState.PLAYING
        self.async_write_ha_state()
        try:
            async with session.post(
                f"{self._base}/api/streams?{query}",
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    raise HomeAssistantError(
                        f"go2rtc speaker push failed ({resp.status}): {body[:200]}"
                    )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(f"go2rtc unreachable: {err}") from err
        finally:
            self._attr_state = MediaPlayerState.IDLE
            self.async_write_ha_state()

    async def async_media_stop(self) -> None:
        # Stop forwarding: re-issue the stream-to-camera call with an empty src.
        query = urlencode({"dst": self._stream, "src": ""})
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(
                f"{self._base}/api/streams?{query}",
                timeout=aiohttp.ClientTimeout(total=10),
            ):
                pass
        except (aiohttp.ClientError, TimeoutError):
            pass
        self._attr_state = MediaPlayerState.IDLE
        self.async_write_ha_state()
