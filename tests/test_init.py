"""End-to-end tests of config flow, entities, services and diagnostics."""

from __future__ import annotations

import asyncio

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.mollycody_feeder.const import DOMAIN

from .conftest import DEVICE_ID, LOCAL_KEY


async def _wait_for(predicate, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.05)):
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met")


async def test_config_flow(hass: HomeAssistant, fake_tuya, fake_tinytuya) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "tuya"}
    )
    assert result["type"] is FlowResultType.FORM
    with_patch = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device_id": DEVICE_ID, "host": ""}
    )
    assert with_patch["type"] is FlowResultType.CREATE_ENTRY
    assert with_patch["data"] == {"device_id": DEVICE_ID, "host": ""}
    await hass.async_block_till_done()
    for entry in hass.config_entries.async_entries(DOMAIN):
        await hass.config_entries.async_unload(entry.entry_id)


async def test_config_flow_no_tuya(hass: HomeAssistant) -> None:
    hass.config.components.add("tuya")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "tuya"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_tuya_devices"


async def test_setup_local_cloud_services_diagnostics(
    hass: HomeAssistant, hass_client, fake_tuya, fake_tinytuya
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={"device_id": DEVICE_ID, "host": ""})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    conn = "binary_sensor.m_c_smart_feeder_6l_camera_local_connection"
    local = "sensor.m_c_smart_feeder_6l_camera_local_datapoints"
    cloud = "sensor.m_c_smart_feeder_6l_camera_cloud_datapoints"
    last = "sensor.m_c_smart_feeder_6l_camera_last_datapoint_change"

    # Local: 3.5 fails, 3.4 works -> connected with 2 DPs.
    await _wait_for(lambda: hass.states.get(conn).state == "on")
    assert hass.states.get(conn).attributes["protocol_version"] == 3.4
    assert hass.states.get(conn).attributes["ip"] == "192.168.1.50"
    assert hass.states.get(local).state == "10"

    # Cloud: raw dpId report that the official integration would drop.
    fake_tuya.mq.emit(
        {
            "protocol": 4,
            "data": {"devId": DEVICE_ID, "status": [{"dpId": 232, "t": 1, "value": 2}]},
        }
    )
    fake_tuya.mq.emit({"protocol": 4, "data": {"devId": "other", "status": [{"dpId": 1, "value": 9}]}})
    await _wait_for(lambda: hass.states.get(cloud).state == "1")
    assert hass.states.get(cloud).attributes["dps"] == {"232": 2}
    assert hass.states.get(last).state == "cloud dp 232: None -> 2"

    # Services usable from automations.
    await hass.services.async_call(DOMAIN, "set_local_dp", {"dp": 3, "value": 1}, blocking=True)
    device = fake_tinytuya.instances[-1]
    await _wait_for(lambda: device.sent == [(3, 1)])

    response = await hass.services.async_call(
        DOMAIN,
        "send_cloud_command",
        {"code": "manual_feed", "value": 1},
        blocking=True,
        return_response=True,
    )
    assert response == {"result": {"success": True, "result": True}}
    fake_tuya.customer_api.post.assert_called_once_with(
        f"/v1.1/m/thing/{DEVICE_ID}/commands",
        None,
        {"commands": [{"code": "manual_feed", "value": 1}]},
    )

    # Diagnostics: data present, local key never leaked.
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diag["explorer"]["cloud_dps"] == {"232": 2}
    assert diag["explorer"]["local"]["connected"] is True
    assert LOCAL_KEY not in str(diag)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not fake_tuya.mq.message_listeners
