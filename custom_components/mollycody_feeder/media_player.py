"""Media player: push TTS / audio clips to the feeder speaker (talk-back).

Audio does not go through the Tuya DP control path. It is sent to the camera's
two-way-audio speaker channel via the external go2rtc fork: HA resolves the
TTS/media URL and asks go2rtc to pull it with ffmpeg and forward it, transcoded
to the camera's G.711 speaker track, over the already-negotiated sendonly audio
track ("stream to camera", go2rtc >= v1.3.0).

The camera stream may be an ffmpeg-transcoded (rotated, video-only) stream; the
speaker back-channel therefore targets a SEPARATE stream name (the raw `tuya:`
stream that carries the two-way audio), resolved by the add-on orchestrator into
CONF_SPEAKER_STREAM.

Controls:
* Stop interrupts the forward (go2rtc ``Play("")`` drops the forwarded source).
* Volume is applied client-side with an ffmpeg ``volume`` filter before
  forwarding, because the feeder speaker has no volume control of its own; it
  affects the NEXT announcement, not a clip already playing. 100% = no filter.
* Pause is not offered: a one-way forward of a live clip cannot be paused.

The microphone/audio-in direction is a separate, still-open blocker (go2rtc
#2642).
"""

from __future__ import annotations

import asyncio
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
from homeassistant.helpers.restore_state import RestoreEntity

from . import FeederConfigEntry
from .const import (
    CONF_GO2RTC_URL,
    CONF_SPEAKER_STREAM,
    CONF_STREAM_NAME,
    DEFAULT_GO2RTC_URL,
    DEFAULT_SPEAKER_CODEC,
    DEFAULT_STREAM_NAME,
)
from .entity import FeederEntity
from .feeder import Feeder

# Poll go2rtc while a clip is forwarding so the player can return to IDLE on its
# own when the clip ends (go2rtc gives no "finished" callback). Best-effort.
_WATCH_INTERVAL = 2.0  # seconds between polls
_WATCH_MAX = 1800.0  # safety cap (s): stop watching after 30 min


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
                # Talk-back targets the raw tuya stream (CONF_SPEAKER_STREAM);
                # fall back to the camera stream when rotation is off / unset.
                data.get(CONF_SPEAKER_STREAM)
                or data.get(CONF_STREAM_NAME, DEFAULT_STREAM_NAME),
                DEFAULT_SPEAKER_CODEC,
            )
        ]
    )


class FeederSpeaker(FeederEntity, MediaPlayerEntity, RestoreEntity):
    """The feeder's camera speaker, as a one-way announcement media player."""

    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_icon = "mdi:bullhorn"
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.BROWSE_MEDIA
        | MediaPlayerEntityFeature.STOP
        | MediaPlayerEntityFeature.VOLUME_SET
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
        self._attr_volume_level = 1.0
        self._watch: asyncio.Task[None] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            vol = last.attributes.get("volume_level")
            if isinstance(vol, (int, float)):
                self._attr_volume_level = max(0.0, min(1.0, float(vol)))

    async def async_will_remove_from_hass(self) -> None:
        self._cancel_watch()

    @property
    def available(self) -> bool:
        return self._feeder.available

    def _cancel_watch(self) -> None:
        if self._watch is not None and not self._watch.done():
            self._watch.cancel()
        self._watch = None

    async def async_set_volume_level(self, volume: float) -> None:
        self._attr_volume_level = max(0.0, min(1.0, volume))
        self.async_write_ha_state()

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
        # Attenuate client-side (the speaker has no volume of its own). Only add
        # the filter below 100% so normal playback is never altered. Pass "-af"
        # and "volume=X" as two separate #raw params: go2rtc refuses a source
        # that contains a space ("source with spaces may be insecure"), so the
        # filter must not have one.
        level = self._attr_volume_level if self._attr_volume_level is not None else 1.0
        if level < 0.999:
            src += f"#raw=-af#raw=volume={level:.3f}"
        query = urlencode({"dst": self._stream, "src": src})
        session = async_get_clientsession(self.hass)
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

        self._attr_state = MediaPlayerState.PLAYING
        self.async_write_ha_state()
        # Return to IDLE on our own once go2rtc stops forwarding the clip.
        self._cancel_watch()
        self._watch = self.hass.async_create_background_task(
            self._watch_until_done(), "mollycody_speaker_watch"
        )

    async def async_media_stop(self) -> None:
        # Stop forwarding: re-issue the stream-to-camera call with an empty src,
        # which drops the forwarded producer (go2rtc Stream.Play("")).
        self._cancel_watch()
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

    async def _watch_until_done(self) -> None:
        """Poll go2rtc until the forwarded clip is gone, then go IDLE.

        The forwarded clip shows up as an extra producer with url "internal" on
        the speaker stream; when the clip ends go2rtc removes it. Fully
        best-effort: any error just ends the watch and leaves the state as-is.
        """
        session = async_get_clientsession(self.hass)
        url = f"{self._base}/api/streams?src={self._stream}"
        waited = 0.0
        try:
            while waited < _WATCH_MAX:
                await asyncio.sleep(_WATCH_INTERVAL)
                waited += _WATCH_INTERVAL
                try:
                    async with session.get(
                        url, timeout=aiohttp.ClientTimeout(total=5)
                    ) as resp:
                        if resp.status != 200:
                            continue
                        data = await resp.json(content_type=None)
                except (aiohttp.ClientError, TimeoutError, ValueError):
                    continue
                producers = data.get("producers") if isinstance(data, dict) else None
                if producers is None:
                    continue
                if not any(
                    isinstance(p, dict) and p.get("url") == "internal"
                    for p in producers
                ):
                    break
        except asyncio.CancelledError:
            raise
        finally:
            # Only the current watcher may flip the state (a newer play/stop owns
            # it otherwise).
            if (
                self._watch is asyncio.current_task()
                and self._attr_state == MediaPlayerState.PLAYING
            ):
                self._attr_state = MediaPlayerState.IDLE
                self.async_write_ha_state()
