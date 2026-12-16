"""Feeder features: feed button/action, portions, meal sensors, feed event."""

from __future__ import annotations

import asyncio

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.mollycody_feeder.const import DOMAIN
from custom_components.mollycody_feeder.feeder import decode_feed_report

from .conftest import DEVICE_ID

P = "m_c_smart_feeder_6l_camera"


async def _wait_for(predicate, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.05)):
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met")


def test_decode_feed_report() -> None:
    scheduled = decode_feed_report(512)
    assert (scheduled.source, scheduled.portions, scheduled.result) == ("schedule", 2, 0)
    button = decode_feed_report(196864)
    assert (button.source, button.portions, button.result) == ("button", 1, 0)
    assert decode_feed_report("x") is None


async def test_feeder(hass: HomeAssistant, fake_tuya, fake_tinytuya) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": DEVICE_ID, "host": ""})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    button = f"button.{P}_feed"
    portions = f"number.{P}_portions"
    event = f"event.{P}_meal_dispensed"
    meal_portions = f"sensor.{P}_last_meal_portions"
    meal_source = f"sensor.{P}_last_meal_source"
    last_feed = f"sensor.{P}_last_feed"

    await _wait_for(lambda: hass.states.get(button).state != "unavailable")
    # Startup status: last meal was the 2-portion schedule; no fake event.
    assert hass.states.get(meal_portions).state == "2"
    assert hass.states.get(meal_source).state == "schedule"
    assert hass.states.get(event).state == "unknown"
    assert hass.states.get(last_feed).state == "unknown"
    assert hass.states.get(portions).attributes["max"] == 10
    # Support entities: max portions, last feed outcome, no problem yet.
    assert hass.states.get(f"sensor.{P}_max_portions").state == "10"
    assert hass.states.get(f"sensor.{P}_last_feed_result").state == "ok"
    assert hass.states.get(f"binary_sensor.{P}_feed_problem").state == "off"

    # Physical button pushed: local push + duplicate cloud report -> one event.
    fake_tinytuya.pushes.append({"201": 1, "206": 196864})
    await _wait_for(lambda: hass.states.get(event).state != "unknown")
    first_event = hass.states.get(event).state
    assert hass.states.get(event).attributes["portions"] == 1
    assert hass.states.get(event).attributes["source"] == "button"
    assert hass.states.get(meal_source).state == "button"
    assert hass.states.get(last_feed).state != "unknown"
    fake_tuya.mq.emit(
        {"protocol": 4, "data": {"devId": DEVICE_ID, "status": [{"206": 196864}]}}
    )
    await asyncio.sleep(0.3)
    assert hass.states.get(event).state == first_event

    device = fake_tinytuya.instances[-1]

    # Feed button uses the Portions value.
    await hass.services.async_call(
        "number", "set_value", {"entity_id": portions, "value": 3}, blocking=True
    )
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await _wait_for(lambda: device.sent == [(201, 3)])

    # Action for automations, clamped to the feeder maximum.
    await hass.services.async_call(DOMAIN, "feed", {"portions": 2}, blocking=True)
    await hass.services.async_call(DOMAIN, "feed", {"portions": 40}, blocking=True)
    await hass.services.async_call(DOMAIN, "feed", {}, blocking=True)
    await _wait_for(lambda: device.sent == [(201, 3), (201, 2), (201, 10), (201, 3)])

    # A feed report with a non-zero result byte flags a problem.
    problem = f"binary_sensor.{P}_feed_problem"
    result_sensor = f"sensor.{P}_last_feed_result"
    fake_tinytuya.pushes.append({"206": 65793})  # 0x010101: result byte = 1
    await _wait_for(lambda: hass.states.get(problem).state == "on")
    assert hass.states.get(result_sensor).state == "error"
    assert hass.states.get(result_sensor).attributes["result_code"] == 1

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
