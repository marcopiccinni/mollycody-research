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
from datetime import date, datetime, time as dtime
import asyncio
import base64
import binascii
import json
import time
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.util import dt as dt_util

from . import meal_plan
from .explorer import FeederExplorer

CloudPublish = Callable[[dict[str, Any]], Awaitable[Any]]
# (bucket, object_path, aes_key_hex) -> decrypted media bytes
MediaFetch = Callable[[str, str, str], Awaitable[bytes]]

DP_FEED = "201"
DP_MAX_PORTIONS = "202"
DP_FEED_REPORT = "206"
DP_MEAL_PLAN = "207"
# Motion/alarm event: base64 JSON {"cmd":"ipc_motion","alarm":true,"time":...,
# "bucket":...,"files":[[path, aes_key]]}. Updated on every detection.
DP_MOTION_EVENT = "212"

DEFAULT_MAX_PORTIONS = 10
# Weight of one portion, in grams. Configurable from the UI (depends on the
# kibble and model); on the 6L camera model one portion is about 10 g.
DEFAULT_GRAMS_PER_PORTION = 10.0
FEED_SOURCES = {0: "schedule", 3: "button"}
# Any other source code is a remote command (Home Assistant or an app).
SOURCE_REMOTE = "remote"
SOURCE_HOME_ASSISTANT = "home_assistant"
SOURCE_OPTIONS = ["schedule", "button", SOURCE_HOME_ASSISTANT, SOURCE_REMOTE]
# A remote feed reported within this time after our command came from HA.
HA_COMMAND_WINDOW = 90.0
# Wait this long for the local connection before feeding (no cloud fallback).
FEED_WAIT_CONNECTION = 30.0
# When a cloud fallback exists, only wait this long for LAN before using the cloud.
FEED_WAIT_LOCAL_GRACE = 5.0
# Local and cloud deliver the same report: ignore duplicates within this window.
DUPLICATE_WINDOW = 10.0
FULL_STATUS_MIN_KEYS = 4
# Editable meal slots exposed to the UI (time + portions per slot).
MEAL_SLOTS = 6


@dataclass
class FeedReport:
    """A decoded DP 206 value."""

    raw: int
    source_code: int
    portions: int
    result: int

    @property
    def source(self) -> str:
        return FEED_SOURCES.get(self.source_code, SOURCE_REMOTE)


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


@dataclass
class MotionEvent:
    """A decoded DP 212 motion/alarm event."""

    time: int
    cmd: str
    snapshot: tuple[str, str] | None  # (storage path, AES key) of the JPEG
    bucket: str | None


def decode_motion(value: Any) -> MotionEvent | None:
    """Decode DP 212; None if it is not an alarm payload."""
    if not isinstance(value, str) or not value:
        return None
    try:
        data = json.loads(base64.b64decode(value))
    except (binascii.Error, ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not data.get("alarm"):
        return None
    snapshot: tuple[str, str] | None = None
    files = data.get("files")
    if isinstance(files, list) and files and isinstance(files[0], list) and len(files[0]) >= 2:
        snapshot = (str(files[0][0]), str(files[0][1]))
    try:
        when = int(data.get("time", 0))
    except (TypeError, ValueError):
        when = 0
    return MotionEvent(
        time=when,
        cmd=str(data.get("cmd", "")),
        snapshot=snapshot,
        bucket=data.get("bucket"),
    )


class Feeder:
    """High level feeder state built on top of the explorer."""

    def __init__(self, hass: HomeAssistant, explorer: FeederExplorer) -> None:
        self.hass = hass
        self.explorer = explorer
        self.last_feed: datetime | None = None
        self.last_report: FeedReport | None = None
        self.last_source: str | None = None
        self._last_command: float | None = None
        self.portions_setting = 1
        # Grams per portion (local setting, used by the weight sensors).
        self.grams_per_portion: float = DEFAULT_GRAMS_PER_PORTION
        # Editable meal slots (time + portions). Home Assistant is the editor
        # master: slots are seeded from the feeder once, then push to DP 207.
        self._slot_time: list[tuple[int, int] | None] = [None] * MEAL_SLOTS
        self._slot_portions: list[int] = [0] * MEAL_SLOTS
        self._slots_seeded = False
        # Total portions dispensed in the current local day (all sources).
        self._food_today = 0
        self._food_today_date: date | None = None
        self._feed_listeners: set[Callable[[FeedReport], None]] = set()
        self._last_event_key: tuple[int, float] | None = None
        # Motion events (DP 212).
        self._motion_listeners: set[Callable[[MotionEvent], None]] = set()
        self._last_motion_time: int | None = None
        self.last_motion: MotionEvent | None = None
        self.last_motion_at: datetime | None = None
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
    def current_source(self) -> str | None:
        """Source of the last meal, recognising feeds sent by Home Assistant."""
        report = self.current_report
        if report is None:
            return None
        if self.last_report is not None and self.last_report.raw == report.raw and self.last_source:
            return self.last_source
        return report.source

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
    def next_meal(self) -> tuple[datetime, meal_plan.Meal] | None:
        """(datetime, Meal) of the next scheduled meal, from the plan."""
        meals = self.meal_plan
        if not meals:
            return None
        return meal_plan.next_meal(meals, dt_util.now())

    @property
    def planned_food_today(self) -> int | None:
        """Total portions the schedule plans for the whole current day."""
        meals = self.meal_plan
        if meals is None:
            return None
        return meal_plan.planned_portions(meals, dt_util.now().weekday())

    @property
    def food_dispensed_today(self) -> int:
        """Portions dispensed so far today, counting every feed (any source)."""
        if self._food_today_date != dt_util.now().date():
            return 0
        return self._food_today

    def seed_food_today(self, portions: int, day: date) -> None:
        """Restore today's dispensed total after a restart."""
        self._food_today = portions
        self._food_today_date = day

    def grams(self, portions: int | None) -> float | None:
        """Convert a portion count to grams with the configured grams/portion."""
        if portions is None:
            return None
        return round(portions * self.grams_per_portion, 1)

    @property
    def available(self) -> bool:
        return self.explorer.local_connected or self.cloud_publish is not None

    cloud_publish: CloudPublish | None = None
    media_fetch: MediaFetch | None = None

    async def _wait_local(self) -> None:
        """Prefer LAN: wait for the local connection before using the cloud.

        With a cloud fallback we only wait a short grace (a momentary LAN
        reconnect still goes local); without it we wait the full window.
        """
        if self._local is None or self.explorer.local_connected:
            return
        window = FEED_WAIT_LOCAL_GRACE if self.cloud_publish is not None else FEED_WAIT_CONNECTION
        loop = asyncio.get_running_loop()
        deadline = loop.time() + window
        while not self.explorer.local_connected and loop.time() < deadline:
            await asyncio.sleep(0.5)

    async def async_set_dps(self, dps: dict[str, Any]) -> None:
        """Write datapoints over LAN (preferred), or through the cloud when the LAN is down."""
        await self._wait_local()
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

    async def async_feed(self, portions: int) -> int:
        """Dispense ``portions`` portions (DP 201), preferring the local connection."""
        portions = max(1, min(int(portions), self.max_portions))
        self._last_command = time.monotonic()
        await self.async_set_dps({DP_FEED: portions})
        return portions

    async def async_set_meal_plan(self, meals: list[meal_plan.Meal]) -> None:
        """Replace the feeder meal plan (DP 207)."""
        if len(meals) > meal_plan.MAX_MEALS:
            raise RuntimeError(f"massimo {meal_plan.MAX_MEALS} pasti")
        await self.async_set_dps({DP_MEAL_PLAN: meal_plan.encode(meals)})

    # --- Editable meal slots (UI editor) -------------------------------------

    def _seed_slots_from_plan(self) -> bool:
        meals = self.meal_plan
        if meals is None:
            return False
        ordered = sorted(meals, key=lambda m: (m.hour, m.minute))
        for i in range(MEAL_SLOTS):
            if i < len(ordered):
                meal = ordered[i]
                self._slot_time[i] = (meal.hour, meal.minute)
                self._slot_portions[i] = meal.portions if meal.enabled else 0
            else:
                self._slot_time[i] = None
                self._slot_portions[i] = 0
        return True

    def ensure_slots_seeded(self) -> None:
        """Fill the slots from the feeder plan once, if not set by the user yet."""
        if not self._slots_seeded and self._seed_slots_from_plan():
            self._slots_seeded = True

    def slot_time(self, index: int) -> dtime | None:
        self.ensure_slots_seeded()
        value = self._slot_time[index]
        return dtime(value[0], value[1]) if value else None

    def slot_portions(self, index: int) -> int:
        self.ensure_slots_seeded()
        return self._slot_portions[index]

    def set_slot_time(self, index: int, value: dtime | None) -> None:
        self._slots_seeded = True
        self._slot_time[index] = (value.hour, value.minute) if value else None

    def set_slot_portions(self, index: int, value: int) -> None:
        self._slots_seeded = True
        self._slot_portions[index] = max(0, min(int(value), self.max_portions))

    async def async_apply_slots(self) -> None:
        """Rebuild DP 207 from the slots (daily meals; portions 0 = slot off)."""
        meals = [
            meal_plan.Meal(
                days=meal_plan.EVERY_DAY,
                hour=self._slot_time[i][0],
                minute=self._slot_time[i][1],
                portions=self._slot_portions[i],
                enabled=True,
            )
            for i in range(MEAL_SLOTS)
            if self._slot_time[i] is not None and self._slot_portions[i] > 0
        ]
        meals.sort(key=lambda m: (m.hour, m.minute))
        await self.async_set_meal_plan(meals)

    def feed(self, portions: int) -> int:
        """Dispense ``portions`` portions over LAN now (DP 201)."""
        local = self._local
        if local is None or not self.explorer.local_connected:
            raise RuntimeError(
                f"connessione locale al feeder non attiva: {self.explorer.local_error}"
            )
        portions = max(1, min(int(portions), self.max_portions))
        self._last_command = time.monotonic()
        local.set_dp(int(DP_FEED), portions)
        return portions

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

    @callback
    def add_motion_listener(self, listener: Callable[[MotionEvent], None]) -> CALLBACK_TYPE:
        self._motion_listeners.add(listener)

        @callback
        def _remove() -> None:
            self._motion_listeners.discard(listener)

        return _remove

    def _handle_motion(self, value: Any, seed_only: bool) -> None:
        """Process DP 212. Runs in the local or MQTT thread."""
        event = decode_motion(value)
        if event is None or event.time == self._last_motion_time:
            return
        self._last_motion_time = event.time
        # A full-status dump at startup/refresh carries the *last* event: use it
        # to set the baseline, but do not fire a (possibly old) motion for it.
        if seed_only:
            return
        self.hass.loop.call_soon_threadsafe(self._fire_motion, event)

    @callback
    def _fire_motion(self, event: MotionEvent) -> None:
        self.last_motion = event
        self.last_motion_at = dt_util.utcnow()
        for listener in list(self._motion_listeners):
            listener(event)
        self.explorer.notify()

    def _on_report(self, _source: str, dps: dict[str, Any]) -> None:
        """Runs in the local or MQTT thread."""
        if DP_MOTION_EVENT in dps:
            # Small pushes are real events; full-status dumps only seed the baseline.
            self._handle_motion(dps[DP_MOTION_EVENT], seed_only=len(dps) > FULL_STATUS_MIN_KEYS)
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
        source = report.source
        if (
            source == SOURCE_REMOTE
            and self._last_command is not None
            and time.monotonic() - self._last_command < HA_COMMAND_WINDOW
        ):
            source = SOURCE_HOME_ASSISTANT
            self._last_command = None
        self.last_source = source
        self.last_report = report
        self.last_feed = dt_util.utcnow()
        today = dt_util.now().date()
        if self._food_today_date != today:
            self._food_today_date = today
            self._food_today = 0
        self._food_today += report.portions
        for listener in list(self._feed_listeners):
            listener(report)
        self.explorer.notify()
