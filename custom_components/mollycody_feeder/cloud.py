"""Tap on the cloud MQTT stream of the official Tuya integration.

The ``tuya_sharing`` MQTT client receives device reports with raw ``dpId``
values, but drops the ones the official integration does not know (which
is exactly where the feeder functions are). We register an extra message
listener on the same MQTT client and record everything for our device.
"""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .explorer import FeederExplorer
from .tuya_bridge import find_tuya_device

_LOGGER = logging.getLogger(__name__)

REATTACH_INTERVAL = timedelta(seconds=30)


class CloudTap:
    """Registers a listener on the Tuya MQTT client (re-attaches if it changes)."""

    def __init__(self, hass: HomeAssistant, explorer: FeederExplorer) -> None:
        self._hass = hass
        self._explorer = explorer
        self._mq: Any = None
        self._unsub: CALLBACK_TYPE | None = None

    @callback
    def start(self) -> None:
        """Attach now and keep re-attaching (the MQTT client is recreated on refresh)."""
        self._attach()
        self._unsub = async_track_time_interval(
            self._hass, self._periodic, REATTACH_INTERVAL
        )

    @callback
    def _periodic(self, _now: Any) -> None:
        self._attach()

    @callback
    def stop(self) -> None:
        """Detach."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        self._detach()

    @callback
    def _attach(self) -> None:
        manager, _device = find_tuya_device(self._hass, self._explorer.device_id)
        mq = getattr(manager, "mq", None) if manager is not None else None
        if mq is self._mq:
            return
        self._detach()
        if mq is not None and hasattr(mq, "add_message_listener"):
            mq.add_message_listener(self._on_message)
            self._mq = mq
            self._explorer.cloud_tap_active = True
            _LOGGER.debug("Cloud tap attached")
        else:
            self._explorer.cloud_tap_active = False
        self._explorer.notify()

    @callback
    def _detach(self) -> None:
        if self._mq is not None:
            try:
                self._mq.remove_message_listener(self._on_message)
            except Exception:  # noqa: BLE001
                pass
            self._mq = None
            self._explorer.cloud_tap_active = False

    def _on_message(self, msg: dict[str, Any]) -> None:
        """Called from the paho MQTT thread."""
        try:
            data = msg.get("data") or {}
            dev_id = data.get("devId") or (data.get("bizData") or {}).get("devId")
            if dev_id != self._explorer.device_id:
                return
            self._explorer.record_cloud_message(msg)
            dps: dict[str, Any] = {}
            for item in data.get("status") or []:
                if not isinstance(item, dict):
                    continue
                if "value" in item and "dpId" in item:
                    dps[str(item["dpId"])] = item["value"]
                elif "value" in item and "code" in item:
                    dps[str(item["code"])] = item["value"]
                else:
                    # Raw report format seen on this feeder: {"206": 196864}
                    for key, value in item.items():
                        if key not in ("t", "dataId"):
                            dps[str(key)] = value
            if dps:
                self._explorer.record("cloud", dps)
            else:
                self._explorer.notify()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Cloud tap: cannot parse message", exc_info=True)
