"""Meal plan of the feeder (DP 207).

DP 207 is a string of 15-character entries, one per scheduled meal, e.g.
``7f0700021000000`` = every day (0x7f), 07:00, 2 portions, enabled.

    DD HH MM PP E XXXXXX
    DD      weekday bitmask, hex (bit0 = Monday ... bit6 = Sunday)
    HH MM   time, decimal digits
    PP      portions, decimal digits
    E       1 = enabled, 0 = disabled
    XXXXXX  unknown, kept as-is

Decoded from the real plan of a feeder (07:00 x2, 19:00 x2, 13:00 x1);
weekday bit order follows the Tuya pet feeder convention.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta

ENTRY_LEN = 15
EVERY_DAY = 0x7F
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_MEALS = 10


@dataclass
class Meal:
    """One scheduled meal."""

    days: int
    hour: int
    minute: int
    portions: int
    enabled: bool
    extra: str = "000000"

    @property
    def weekdays(self) -> list[str]:
        return [day for bit, day in enumerate(WEEKDAYS) if self.days & (1 << bit)]

    @property
    def time(self) -> str:
        return f"{self.hour:02d}:{self.minute:02d}"

    @property
    def once(self) -> bool:
        """True for a one-shot meal (Tuya "Once" cycle): no weekday bits set.

        The app encodes a non-repeating meal with ``days == 0x00`` (e.g.
        ``000212011000000`` = 02:12, 1 portion, once). A repeating daily meal
        uses ``0x7f``.
        """
        return self.days == 0

    def as_dict(self) -> dict:
        data = asdict(self)
        data.pop("extra")
        data["time"] = self.time
        data["weekdays"] = self.weekdays
        data["once"] = self.once
        return data

    def encode(self) -> str:
        return (
            f"{self.days & 0x7F:02x}{self.hour:02d}{self.minute:02d}"
            f"{self.portions:02d}{1 if self.enabled else 0}{self.extra}"
        )


def decode(value: object) -> list[Meal] | None:
    """Decode DP 207; None if the value does not look like a meal plan."""
    if not isinstance(value, str) or len(value) % ENTRY_LEN:
        return None
    meals = []
    try:
        for pos in range(0, len(value), ENTRY_LEN):
            chunk = value[pos : pos + ENTRY_LEN]
            meals.append(
                Meal(
                    days=int(chunk[0:2], 16),
                    hour=int(chunk[2:4], 10),
                    minute=int(chunk[4:6], 10),
                    portions=int(chunk[6:8], 10),
                    enabled=chunk[8] == "1",
                    extra=chunk[9:15],
                )
            )
    except ValueError:
        return None
    if any(m.hour > 23 or m.minute > 59 for m in meals):
        return None
    return meals


def encode(meals: list[Meal]) -> str:
    return "".join(meal.encode() for meal in meals)


def parse_days(days: list[str] | None) -> int:
    """Weekday names -> bitmask (empty/None = every day)."""
    if not days:
        return EVERY_DAY
    mask = 0
    for day in days:
        mask |= 1 << WEEKDAYS.index(day.lower()[:3])
    return mask


def enabled_meals_for(meals: list[Meal], weekday: int) -> list[Meal]:
    """Enabled meals scheduled for a weekday (0 = Monday ... 6 = Sunday)."""
    return [m for m in meals if m.enabled and m.days & (1 << weekday)]


def planned_portions(meals: list[Meal], weekday: int) -> int:
    """Total portions planned for a whole weekday."""
    return sum(m.portions for m in enabled_meals_for(meals, weekday))


def next_meal(meals: list[Meal], now: datetime) -> tuple[datetime, Meal] | None:
    """Next enabled meal strictly after ``now`` (timezone-aware local time)."""
    best: tuple[datetime, Meal] | None = None
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        weekday = day.weekday()
        for meal in meals:
            # A one-shot "Once" meal (days == 0) fires at its next occurrence,
            # regardless of weekday; the earliest future match wins below.
            if not meal.enabled or not (meal.once or meal.days & (1 << weekday)):
                continue
            when = datetime.combine(day, time(meal.hour, meal.minute), tzinfo=now.tzinfo)
            if when > now and (best is None or when < best[0]):
                best = (when, meal)
        if best is not None and best[0].date() == day:
            break
    return best
