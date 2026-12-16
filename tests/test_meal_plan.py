"""Meal plan (DP 207) encode/decode, validated against the real device."""

from __future__ import annotations

from datetime import datetime, timezone

from custom_components.mollycody_feeder import meal_plan


def test_decode_once_real_value() -> None:
    # Captured from the real feeder after saving a meal in the app:
    # 02:12, 1 portion, cycle "Once" (no weekday bits -> days 0x00).
    meals = meal_plan.decode("000212011000000")
    assert meals is not None and len(meals) == 1
    m = meals[0]
    assert (m.hour, m.minute, m.portions, m.enabled) == (2, 12, 1, True)
    assert m.days == 0 and m.once is True and m.weekdays == []
    assert m.as_dict()["once"] is True


def test_decode_daily_plan() -> None:
    meals = meal_plan.decode("7f08150110000007f2030021000000")
    assert meals is not None
    assert [(m.time, m.portions, m.days) for m in meals] == [
        ("08:15", 1, 0x7F),
        ("20:30", 2, 0x7F),
    ]


def test_encode_roundtrip() -> None:
    meals = [
        meal_plan.Meal(days=meal_plan.EVERY_DAY, hour=8, minute=15, portions=1, enabled=True),
        meal_plan.Meal(days=0, hour=2, minute=12, portions=1, enabled=True),
    ]
    assert meal_plan.decode(meal_plan.encode(meals)) == meals


def test_next_meal_includes_once() -> None:
    now = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    once = meal_plan.Meal(days=0, hour=14, minute=0, portions=1, enabled=True)
    result = meal_plan.next_meal([once], now)
    assert result is not None
    when, meal = result
    assert when == datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc)
    assert meal is once
