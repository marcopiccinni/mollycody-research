"""Feeder features: feed button/action, portions, meal sensors, feed event."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import timedelta

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.mollycody_feeder.const import DOMAIN
from custom_components.mollycody_feeder.feeder import decode_feed_report, decode_motion

from .conftest import DEVICE_ID, REAL_DPS


def _motion_b64(when: int) -> str:
    """Encode a DP 212 motion payload like the device sends."""
    payload = {
        "v": "4.0",
        "bucket": "ty-eu-storage30",
        "cmd": "ipc_motion",
        "type": "image",
        "alarm": True,
        "time": when,
        "files": [[f"/dev/unify/{when}.jpeg", "aeskey0123456789"]],
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()

P = "m_c_smart_feeder_6l_camera"


async def _wait_for(predicate, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.05)):
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met")


def test_decode_motion() -> None:
    event = decode_motion(_motion_b64(1234))
    assert event is not None
    assert (event.time, event.cmd) == (1234, "ipc_motion")
    assert event.snapshot == ("/dev/unify/1234.jpeg", "aeskey0123456789")
    # Not an alarm -> not a motion event.
    photo = base64.b64encode(json.dumps({"cmd": "ipc_photo", "alarm": False}).encode()).decode()
    assert decode_motion(photo) is None
    assert decode_motion("not base64 @@@") is None
    assert decode_motion("") is None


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


async def test_privacy_switch(hass: HomeAssistant, fake_tuya, fake_tinytuya) -> None:
    """Privacy toggle turns motion+LED off together, raises the flag, restores on off."""
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": DEVICE_ID, "host": ""})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    privacy = f"switch.{P}_privacy"
    motion = f"switch.{P}_motion_detection"
    led = f"switch.{P}_status_led"

    await _wait_for(lambda: hass.states.get(motion).state != "unavailable")
    # Initial device state: motion off (DP 134 False), LED on (DP 101 True).
    assert hass.states.get(privacy).state == "off"

    runtime = entry.runtime_data
    device = fake_tinytuya.instances[-1]

    # Privacy ON: motion and LED go off together; the flag is raised.
    await hass.services.async_call("switch", "turn_on", {"entity_id": privacy}, blocking=True)
    await _wait_for(lambda: (101, False) in device.sent)
    assert (134, False) in device.sent
    assert hass.states.get(privacy).state == "on"
    assert hass.states.get(led).state == "off"
    assert runtime.explorer.privacy_on is True

    device.sent.clear()

    # Privacy OFF: the remembered LED (on) is restored; the flag is lowered.
    await hass.services.async_call("switch", "turn_off", {"entity_id": privacy}, blocking=True)
    await _wait_for(lambda: (101, True) in device.sent)
    assert hass.states.get(privacy).state == "off"
    assert hass.states.get(led).state == "on"
    assert runtime.explorer.privacy_on is False

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_motion(hass: HomeAssistant, fake_tuya, fake_tinytuya) -> None:
    """Motion event (DP 212): event entity fires and the binary sensor auto-offs."""
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": DEVICE_ID, "host": ""})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    motion_bs = f"binary_sensor.{P}_motion"
    motion_ev = f"event.{P}_motion_detected"

    await _wait_for(lambda: hass.states.get(motion_bs).state != "unavailable")
    assert hass.states.get(motion_bs).state == "off"
    assert hass.states.get(motion_ev).state == "unknown"

    # A detection turns the sensor on and fires the event with the snapshot ref.
    fake_tinytuya.pushes.append({"212": _motion_b64(1000)})
    await _wait_for(lambda: hass.states.get(motion_bs).state == "on")
    first = hass.states.get(motion_ev).state
    assert first != "unknown"
    assert hass.states.get(motion_ev).attributes["snapshot"] == "/dev/unify/1000.jpeg"
    assert hass.states.get(motion_bs).attributes["last_motion"] == 1000

    # The same event (same timestamp) does not fire again.
    fake_tinytuya.pushes.append({"212": _motion_b64(1000)})
    await asyncio.sleep(0.3)
    assert hass.states.get(motion_ev).state == first

    # A newer detection fires again.
    fake_tinytuya.pushes.append({"212": _motion_b64(2000)})
    await _wait_for(lambda: hass.states.get(motion_ev).state != first)
    assert hass.states.get(motion_bs).attributes["last_motion"] == 2000

    # The sensor clears itself after the auto-off window.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=35))
    await hass.async_block_till_done()
    assert hass.states.get(motion_bs).state == "off"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_camera_privacy(hass: HomeAssistant, fake_tuya, fake_tinytuya) -> None:
    """The camera entity streams, and goes unavailable while privacy is on."""
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": DEVICE_ID, "host": ""})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    cameras = hass.states.async_entity_ids("camera")
    assert len(cameras) == 1
    camera = cameras[0]
    privacy = f"switch.{P}_privacy"

    await _wait_for(lambda: hass.states.get(camera).state != "unavailable")
    assert hass.states.get(camera).state == "streaming"

    # Privacy on -> camera becomes unavailable (no new stream/snapshot).
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": privacy}, blocking=True
    )
    await _wait_for(lambda: hass.states.get(camera).state == "unavailable")

    # Privacy off -> camera streams again.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": privacy}, blocking=True
    )
    await _wait_for(lambda: hass.states.get(camera).state == "streaming")

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_speaker_play_media(
    hass: HomeAssistant, fake_tuya, fake_tinytuya, aioclient_mock
) -> None:
    """play_media pushes the clip to the camera speaker via the go2rtc API."""
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": DEVICE_ID, "host": ""})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    players = hass.states.async_entity_ids("media_player")
    assert len(players) == 1
    speaker = players[0]
    await _wait_for(lambda: hass.states.get(speaker).state != "unavailable")
    assert hass.states.get(speaker).state == "idle"

    # Intercept the go2rtc "stream to camera" call.
    aioclient_mock.post("http://127.0.0.1:1984/api/streams", text="OK")

    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": speaker,
            "media_content_id": "http://example.com/dinner.mp3",
            "media_content_type": "music",
        },
        blocking=True,
    )

    assert len(aioclient_mock.mock_calls) == 1
    _method, url, _data, _headers = aioclient_mock.mock_calls[0]
    assert url.query["dst"] == "mollycody"
    assert url.query["src"] == (
        "ffmpeg:http://example.com/dinner.mp3#audio=pcmu#input=file"
    )
    assert hass.states.get(speaker).state == "idle"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
