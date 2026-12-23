"""Fixtures: a fake official Tuya integration with one feeder."""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

# HA's camera component hard-imports `turbojpeg` (PyTurboJPEG + native
# libturbojpeg), which is present in a real HA install but not in this test
# venv. The camera entity never scales snapshots in tests, so stub the module
# so importing homeassistant.components.camera (pulled in by our camera.py
# platform) succeeds. Must run before any HA camera import.
if "turbojpeg" not in sys.modules:
    _turbojpeg = types.ModuleType("turbojpeg")

    class _TurboJPEG:  # minimal stand-in; never actually used for decoding here
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

    _turbojpeg.TurboJPEG = _TurboJPEG
    sys.modules["turbojpeg"] = _turbojpeg

import pytest

from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

DEVICE_ID = "bf_test_feeder_0001"
LOCAL_KEY = "0123456789abcdef"

# Real status of the M&C Smart Feeder 6L Camera (from v0.1 diagnostics).
REAL_DPS = {
    "101": True,
    "103": False,
    "104": True,
    "106": "1",
    "108": "0",
    "134": False,
    "201": 2,
    "202": 10,
    "206": 512,
    "207": "7f07000210000007f19000210000007f1300010000000",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations in all tests."""
    return


class FakeMQ:
    """Minimal tuya_sharing SharingMQ."""

    def __init__(self) -> None:
        self.message_listeners: set = set()

    def add_message_listener(self, listener) -> None:
        self.message_listeners.add(listener)

    def remove_message_listener(self, listener) -> None:
        self.message_listeners.discard(listener)

    def emit(self, msg: dict[str, Any]) -> None:
        for listener in list(self.message_listeners):
            listener(msg)


@pytest.fixture
def fake_tuya(hass):
    """Pretend the official Tuya integration is loaded with one feeder."""
    hass.config.components.add("tuya")
    device = SimpleNamespace(
        id=DEVICE_ID,
        name="M&C Smart Feeder 6L Camera",
        product_name="M&C Smart Feeder 6L Camera",
        product_id="pid",
        category="sp",
        local_key=LOCAL_KEY,
        support_local=False,
        local_strategy={},
        status={"basic_flip": False},
    )
    api = MagicMock()
    api.post.return_value = {"success": True, "result": True}
    manager = SimpleNamespace(device_map={DEVICE_ID: device}, mq=FakeMQ(), customer_api=api)
    tuya_entry = MockConfigEntry(domain="tuya", data={})
    tuya_entry.add_to_hass(hass)
    tuya_entry.runtime_data = SimpleNamespace(manager=manager)
    # The official integration creates the device; our entities attach to it.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=tuya_entry.entry_id,
        identifiers={("tuya", DEVICE_ID)},
        name=device.name,
    )
    return manager


class FakeTinyTuyaDevice:
    """Fake tinytuya.Device that answers a status and then times out."""

    instances: list[FakeTinyTuyaDevice] = []
    pushes: list[dict] = []

    def __init__(self, dev_id, address=None, local_key="", version=3.1, persist=False, **_):
        self.dev_id = dev_id
        self.address = address
        self.version = version
        self.sent: list = []
        FakeTinyTuyaDevice.instances.append(self)

    def set_socketTimeout(self, _s):
        pass

    def status(self, nowait=False):
        if self.version == 3.5:
            return {"Error": "Check device key or version", "Err": "914"}
        return {"dps": dict(REAL_DPS)}

    def receive(self):
        import time

        time.sleep(0.05)
        if FakeTinyTuyaDevice.pushes:
            return {"dps": FakeTinyTuyaDevice.pushes.pop(0)}
        return None

    def heartbeat(self, nowait=True):
        pass

    def set_value(self, index, value, nowait=False):
        self.sent.append((index, value))

    def close(self):
        pass


@pytest.fixture
def fake_tinytuya():
    """Patch tinytuya discovery and device."""
    FakeTinyTuyaDevice.instances = []
    FakeTinyTuyaDevice.pushes = []
    with (
        patch("tinytuya.find_device", return_value={"ip": "192.168.1.50", "version": None}),
        patch("tinytuya.Device", FakeTinyTuyaDevice),
    ):
        yield FakeTinyTuyaDevice
