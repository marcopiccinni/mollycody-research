"""Feeder logic: datapoints of the M&C Smart Feeder 6L Camera.

Datapoints found with the v0.1 explorer (local protocol 3.4):
  101..134  camera settings (handled by the official Tuya integration)
  201       portions of the last feed; writing N is expected to feed N portions
  202       maximum portions (10)
  206       feed report, 0xSSPPRR: SS = source (0 schedule, 3 button),
            PP = portions, RR = result (0 = ok)
  207       meal plan, see meal_plan.py
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
import time
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.util import dt as dt_util

from . import meal_plan
from .explorer import FeederExplorer

CloudPublish = Callable[[dict[str, Any]], Awaitable[Any]]

DP_FEED = "201"
DP_MAX_PORTIONS = "202"
DP_FEED_REPORT = "206"
DP_MEAL_PLAN = "207"

DEFAULT_MAX_PORTIONS = 10
FEED_SOURCES = {0: "schedule", 3: "button"}
# Local and cloud deliver the same report: ignore duplicates within this window.
DUPLICATE_WINDOW = 10.0
FULL_STATUS_MIN_KEYS = 4


@dataclass
class FeedReport:
    """A decoded DP 206 value."""

    raw: int
    source_code: int
    portions: int
    result: int

    @property
    def source(self) -> str:
        return FEED_SOURCES.get(self.source_code, "other")


def decode_feed_report(value: Any) -> FeedReport | None:
    """Decode DP 206 (0xSSPPRR)."""
    try:
        raw = int(value)
    except (TypeError, ValueError):
        return None
    if raw < 0:
        return None
    return FeedReport(
        raw=raw,
        source_code=(raw >> 16) & 0xFF,
        portions=(raw >> 8) & 0xFF,
        result=raw & 0xFF,
    )


class Feeder:
    """High level feeder state built on top of the explorer."""

    def __init__(self, hass: HomeAssistant, explorer: FeederExplorer) -> None:
        self.hass = hass
        self.explorer = explorer
        self.last_feed: datetime | None = None
        self.last_report: FeedReport | None = None
        self.portions_setting = 1
        self._feed_listeners: set[Callable[[FeedReport], None]] = set()
        self._last_event_key: tuple[int, float] | None = None
        explorer.report_hooks.append(self._on_report)

    # ------------------------------------------------------------------ state
    @property
    def max_portions(self) -> int:
        value = self.explorer.local_dps.get(DP_MAX_PORTIONS)
        if isinstance(value, int) and 1 <= value <= 50:
            return value
        return DEFAULT_MAX_PORTIONS

    @property
    def current_report(self) -> FeedReport | None:
        """Last known feed report (latest DP 206 value)."""
        value = self.explorer.local_dps.get(DP_FEED_REPORT)
        if value is None:
            value = self.explorer.cloud_dps.get(DP_FEED_REPORT)
        return decode_feed_report(value)

    @property
    def meal_plan_raw(self) -> Any:
        value = self.explorer.local_dps.get(DP_MEAL_PLAN)
        if value is None:
            value = self.explorer.cloud_dps.get(DP_MEAL_PLAN)
        return value

    @property
    def meal_plan(self) -> list[meal_plan.Meal] | None:
        return meal_plan.decode(self.meal_plan_raw)

    @property
    def available(self) -> bool:
        return self.explorer.local_connected or self.cloud_publish is not None

    cloud_publish: CloudPublish | None = None

    async def async_set_dps(self, dps: dict[str, Any]) -> None:
        """Write datapoints over LAN, or through the cloud when the LAN is down."""
        local = self._local
        if local is not None and self.explorer.local_connected:
            for dp, value in dps.items():
                local.set_dp(int(dp), value)
            return
        if self.cloud_publish is not None:
            await self.cloud_publish({str(dp): value for dp, value in dps.items()})
            self.explorer.last_command = {"type": "cloud", "dps": dps}
            self.explorer.notify()
            return
        raise RuntimeError(
            f"connessione locale al feeder non attiva: {self.explorer.local_error}"
        )

    async def async_feed(self, portions: int) -> None:
        """Dispense ``portions`` portions (DP 201)."""
        portions = max(1, min(int(portions), self.max_portions))
        await self.async_set_dps({DP_FEED: portions})

    async def async_set_meal_plan(self, meals: list[meal_plan.Meal]) -> None:
        """Replace the feeder meal plan (DP 207)."""
        if len(meals) > meal_plan.MAX_MEALS:
            raise RuntimeError(f"massimo {meal_plan.MAX_MEALS} pasti")
        await self.async_set_dps({DP_MEAL_PLAN: meal_plan.encode(meals)})

    def feed(self, portions: int) -> None:
        """Dispense ``portions`` portions (local DP 201)."""
        local = self._local
        if local is None or not self.explorer.local_connected:
            raise RuntimeError(
                f"connessione locale al feeder non attiva: {self.explorer.local_error}"
            )
        portions = max(1, min(int(portions), self.max_portions))
        local.set_dp(int(DP_FEED), portions)

    _local: Any = None

    def attach_local(self, local: Any) -> None:
        self._local = local

    # ------------------------------------------------------------------ events
    @callback
    def add_feed_listener(self, listener: Callable[[FeedReport], None]) -> CALLBACK_TYPE:
        self._feed_listeners.add(listener)

        @callback
        def _remove() -> None:
            self._feed_listeners.discard(listener)

        return _remove

    def _on_report(self, _source: str, dps: dict[str, Any]) -> None:
        """Runs in the local or MQTT thread."""
        # A real feed is pushed as a small update (201/206); full status
        # dumps (startup, periodic refresh) contain every DP and are not feeds.
        if DP_FEED_REPORT not in dps or len(dps) > FULL_STATUS_MIN_KEYS:
            return
        report = decode_feed_report(dps[DP_FEED_REPORT])
        if report is None:
            return
        now = time.monotonic()
        if (
            self._last_event_key is not None
            and self._last_event_key[0] == report.raw
            and now - self._last_event_key[1] < DUPLICATE_WINDOW
        ):
            return
        self._last_event_key = (report.raw, now)
        self.hass.loop.call_soon_threadsafe(self._fire_feed, report)

    @callback
    def _fire_feed(self, report: FeedReport) -> None:
        self.last_report = report
        self.last_feed = dt_util.utcnow()
        for listener in list(self._feed_listeners):
            listener(report)
        self.explorer.notify()
