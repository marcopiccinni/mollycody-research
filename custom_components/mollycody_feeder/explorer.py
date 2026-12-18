"""Datapoint explorer: collects DP values from LAN and from the Tuya cloud.

v0.1 of this integration is an *explorer*: the feeder functions (feed,
portions, food level...) are not exposed by the official Tuya integration,
so we record every raw datapoint we can see, both from the local protocol
and from the cloud MQTT stream, to find out which DP does what.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
import threading
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback

from .const import MAX_CHANGES, MAX_CLOUD_MESSAGES, MAX_VALUE_LEN

_MISSING = object()
# Camera pictures/event payloads: long base64 strings, not useful in the log.
MEDIA_MIN_LEN = 100


def is_media(value: Any) -> bool:
    """True for long string payloads (camera pictures, event messages)."""
    return isinstance(value, str) and len(value) >= MEDIA_MIN_LEN


def short(value: Any) -> Any:
    """Truncate long values (e.g. base64 pictures) for attributes/diagnostics."""
    if isinstance(value, str) and len(value) > MAX_VALUE_LEN:
        return f"{value[:MAX_VALUE_LEN]}... ({len(value)} chars)"
    return value


def short_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Truncate all values of a dict."""
    return {key: short(value) for key, value in data.items()}


class FeederExplorer:
    """Thread-safe store of everything we learn about the feeder."""

    def __init__(self, hass: HomeAssistant, device_id: str, name: str) -> None:
        self.hass = hass
        self.device_id = device_id
        self.name = name
        self._lock = threading.Lock()
        self._listeners: set[Callable[[], None]] = set()
        # Called (from any thread) with every DP report, changed or not.
        self.report_hooks: list[Callable[[str, dict[str, Any]], None]] = []

        self.local_dps: dict[str, Any] = {}
        self.cloud_dps: dict[str, Any] = {}
        self.changes: deque[dict[str, Any]] = deque(maxlen=MAX_CHANGES)
        self.cloud_messages: deque[dict[str, Any]] = deque(maxlen=MAX_CLOUD_MESSAGES)
        # Latest full value of each media DP (camera pictures), for analysis.
        self.media_latest: dict[str, dict[str, Any]] = {}

        # Privacy flag: set by the Privacy switch. A future camera entity
        # should drop the live stream while this is True.
        self.privacy_on = False

        self.local_connected = False
        self.local_ip: str | None = None
        self.local_version: float | None = None
        self.local_error: str | None = None
        self.local_attempts = 0

        self.cloud_tap_active = False
        self.last_command: dict[str, Any] | None = None
        self.device_info: dict[str, Any] = {}
        self.source = "tuya"

    # ------------------------------------------------------------------ listeners
    @callback
    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Register an entity update callback; returns the remover."""
        self._listeners.add(listener)

        @callback
        def _remove() -> None:
            self._listeners.discard(listener)

        return _remove

    @callback
    def _fire(self) -> None:
        for listener in list(self._listeners):
            listener()

    def notify(self) -> None:
        """Notify entities; safe to call from any thread."""
        self.hass.loop.call_soon_threadsafe(self._fire)

    # ------------------------------------------------------------------ recording
    def record(self, source: str, dps: dict[Any, Any]) -> None:
        """Merge new DP values from ``source`` ('local' or 'cloud')."""
        target = self.local_dps if source == "local" else self.cloud_dps
        now = datetime.now(UTC).isoformat(timespec="seconds")
        normalized = {str(key): value for key, value in dps.items()}
        for hook in list(self.report_hooks):
            hook(source, normalized)
        changed = False
        with self._lock:
            for key, value in dps.items():
                dp = str(key)
                if is_media(value):
                    self.media_latest[dp] = {"time": now, "source": source, "value": value}
                old = target.get(dp, _MISSING)
                if old == value:
                    continue
                target[dp] = value
                changed = True
                self.changes.append(
                    {
                        "time": now,
                        "source": source,
                        "dp": dp,
                        "old": None if old is _MISSING else short(old),
                        "new": short(value),
                        "media": is_media(value),
                    }
                )
        if changed:
            self.notify()

    def record_cloud_message(self, message: dict[str, Any]) -> None:
        """Keep a (truncated) copy of a raw cloud message for this device."""
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with self._lock:
            self.cloud_messages.append({"time": now, "message": _truncate_deep(message)})

    def set_local_state(
        self,
        *,
        connected: bool,
        error: str | None = None,
        ip: str | None = None,
        version: float | None = None,
    ) -> None:
        """Update local connection status."""
        with self._lock:
            self.local_connected = connected
            self.local_error = error
            if ip is not None:
                self.local_ip = ip
            if version is not None:
                self.local_version = version
        self.notify()

    @property
    def last_change(self) -> dict[str, Any] | None:
        """Most recent DP change, ignoring camera media payloads."""
        with self._lock:
            for change in reversed(self.changes):
                if not change.get("media"):
                    return change
            return None

    def useful_changes(self, limit: int) -> list[dict[str, Any]]:
        """Most recent non-media changes."""
        with self._lock:
            useful = [change for change in self.changes if not change.get("media")]
        return useful[-limit:]

    def snapshot(self) -> dict[str, Any]:
        """Everything, for diagnostics."""
        with self._lock:
            return {
                "device": self.device_info,
                "local": {
                    "connected": self.local_connected,
                    "ip": self.local_ip,
                    "version": self.local_version,
                    "error": self.local_error,
                    "attempts": self.local_attempts,
                },
                "cloud_tap_active": self.cloud_tap_active,
                "local_dps": short_dict(self.local_dps),
                "cloud_dps": short_dict(self.cloud_dps),
                "changes": list(self.changes),
                "cloud_messages": list(self.cloud_messages),
                "last_command": self.last_command,
                "media_latest": dict(self.media_latest),
            }


def _truncate_deep(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _truncate_deep(val) for key, val in value.items()}
    if isinstance(value, list):
        return [_truncate_deep(val) for val in value]
    return short(value)
