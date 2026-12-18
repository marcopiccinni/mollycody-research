"""Feeder features: feed button/action, portions, meal sensors, feed event."""

from __future__ import annotations

import asyncio

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.mollycody_feeder.const import DOMAIN
from custom_components.mollycody_feeder.feeder import decode_feed_report

from .conftest import DEVICE_ID, REAL_DPS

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
    # Weight entities: one portion is 10 g by default; schedule fed 2 -> 20 g.
    gpp = f"number.{P}_grams_per_portion"
    last_meal_g = f"sensor.{P}_last_meal_weight"
    assert float(hass.states.get(gpp).state) == 10.0
    assert float(hass.states.get(last_meal_g).state) == 20.0

    # Physical button pushed: local push + duplicate cloud report -> one event.
    fake_tinytuya.pushes.append({"201": 1, "206": 196864})
    await _wait_for(lambda: hass.states.get(event).state != "unknown")
    first_event = hass.states.get(event).state
    assert hass.states.get(event).attributes["portions"] == 1
    assert hass.states.get(event).attributes["source"] == "button"
    assert hass.states.get(meal_source).state == "button"
    assert hass.states.get(last_feed).state != "unknown"
    # 1 portion -> 10 g; changing grams/portion refreshes the weight sensor.
    assert float(hass.states.get(last_meal_g).state) == 10.0
    await hass.services.async_call(
        "number", "set_value", {"entity_id": gpp, "value": 15}, blocking=True
    )
    await hass.async_block_till_done()
    assert float(hass.states.get(last_meal_g).state) == 15.0
    await hass.services.async_call(
        "number", "set_value", {"entity_id": gpp, "value": 10}, blocking=True
    )
    await hass.async_block_till_done()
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


async def test_camera_controls(hass: HomeAssistant, fake_tuya, fake_tinytuya) -> None:
    """Switches (LED/flip/watermark/motion/pause) and selects (night vision, sensitivity)."""
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": DEVICE_ID, "host": ""})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    motion = f"switch.{P}_motion_detection"
    led = f"switch.{P}_status_led"
    flip = f"switch.{P}_flip_image"
    watermark = f"switch.{P}_timestamp_watermark"
    schedule = f"switch.{P}_schedule_active"
    night = f"select.{P}_night_vision"
    sens = f"select.{P}_motion_sensitivity"
    meal_plan_sensor = f"sensor.{P}_meal_plan"

    await _wait_for(lambda: hass.states.get(motion).state != "unavailable")
    # Initial states read from the device datapoints (conftest REAL_DPS).
    assert hass.states.get(motion).state == "off"  # DP 134 False
    assert hass.states.get(led).state == "on"  # DP 101 True
    assert hass.states.get(flip).state == "off"  # DP 103 False
    assert hass.states.get(watermark).state == "on"  # DP 104 True
    assert hass.states.get(schedule).state == "on"  # DP 207 has meals
    assert hass.states.get(night).state == "auto"  # DP 108 "0"
    assert hass.states.get(sens).state == "medium"  # DP 106 "1"
    assert hass.states.get(night).attributes["options"] == ["auto", "off", "on"]

    device = fake_tinytuya.instances[-1]

    # Enable motion detection -> writes boolean True to DP 134.
    await hass.services.async_call("switch", "turn_on", {"entity_id": motion}, blocking=True)
    await _wait_for(lambda: (134, True) in device.sent)
    assert hass.states.get(motion).state == "on"

    # Night vision "always on" -> writes "2" to DP 108.
    await hass.services.async_call(
        "select", "select_option", {"entity_id": night, "option": "on"}, blocking=True
    )
    await _wait_for(lambda: (108, "2") in device.sent)
    assert hass.states.get(night).state == "on"

    # Motion sensitivity high -> writes "2" to DP 106.
    await hass.services.async_call(
        "select", "select_option", {"entity_id": sens, "option": "high"}, blocking=True
    )
    await _wait_for(lambda: (106, "2") in device.sent)
    assert hass.states.get(sens).state == "high"

    # Pause the schedule: save the table and clear DP 207; the plan sensor empties.
    await hass.services.async_call("switch", "turn_off", {"entity_id": schedule}, blocking=True)
    await _wait_for(lambda: (207, "") in device.sent)
    await hass.async_block_till_done()
    assert hass.states.get(schedule).state == "off"
    assert hass.states.get(schedule).attributes["saved_plan"] == REAL_DPS["207"]
    assert hass.states.get(meal_plan_sensor).state == "0"

    # Resume: the saved table is written back and the schedule is active again.
    await hass.services.async_call("switch", "turn_on", {"entity_id": schedule}, blocking=True)
    await _wait_for(lambda: (207, REAL_DPS["207"]) in device.sent)
    await hass.async_block_till_done()
    assert hass.states.get(schedule).state == "on"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
