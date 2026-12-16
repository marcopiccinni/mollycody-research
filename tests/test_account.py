"""Molly&Cody account source: protocol, config flow, setup, feed, meal plan."""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import hmac
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.mollycody_feeder import mc_api, meal_plan
from custom_components.mollycody_feeder.const import DOMAIN
from custom_components.mollycody_feeder.mc_api import (
    AppKeys,
    MollyCodyAuthError,
    Session,
)

from .conftest import DEVICE_ID, LOCAL_KEY, REAL_DPS

P = "m_c_smart_feeder_6l_camera"
NEW_LOCAL_KEY = "fedcba9876543210"

# Example (NON-secret) app identity and known-answer vectors for the signing
# protocol. The real OEM keys live only in the local, gitignored app_keys.json
# (see app_keys.example.json). Tests use these dummy values so they run anywhere
# without the real keys; they still lock the sign/AES algorithm against changes.
EXAMPLE_KEYS = AppKeys(
    package="and.example.app01",
    app_key="exampleappkey0000a01",
    app_secret="exampleappsecret0000000000000abc",
    cert_sha256=(
        "AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:"
        "AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88"
    ),
    bmp_key="examplebmpkey00000000000000000ab",
    ch_key="exch0000",
    app_version="1.2.0",
)
APP_SIGN_INPUT = (
    "a=smartlife.m.app.version.upgrade||appVersion=1.2.0||chKey=exch0000"
    "||clientId=exampleappkey0000a01||deviceId=c677d66e99345679578623c5415965c532ccee6e5cb2"
    "||et=3||lang=en_US||os=Android||postData=f0483e0424f33444b12fbe59247d2a9c"
    "||requestId=4a5e6bd7-46c4-466f-be50-eb9a00467f1f||time=1797363946"
    "||ttid=sdk_international@exampleappkey0000a01||v=4.0"
)
APP_SIGN = "ae0cdb4b16d51e91a1f25de6b5b30d93f0cc51155d358803f7434a60acfa5010"
APP_REQUEST_ID = "4a5e6bd7-46c4-466f-be50-eb9a00467f1f"
APP_AES_KEY = "608a63ed419b1b2f"

APP_KEYS_INPUT = {
    "app_key": EXAMPLE_KEYS.app_key,
    "app_secret": EXAMPLE_KEYS.app_secret,
    "cert_sha256": EXAMPLE_KEYS.cert_sha256,
    "bmp_key": EXAMPLE_KEYS.bmp_key,
    "ch_key": EXAMPLE_KEYS.ch_key,
}

ACCOUNT_DATA = {
    "source": "account",
    "email": "user@example.com",
    "password_hash": hashlib.md5(b"secret").hexdigest(),
    "country_code": "39",
    "region": "eu",
    "api_device_id": "a" * 44,
    "session": {"sid": "sid0", "ecode": "ecode0", "host": "https://a1.tuyaeu.com"},
    "device_id": DEVICE_ID,
    "name": "M&C Smart Feeder 6L Camera",
    "product_id": "pid",
    "local_key": LOCAL_KEY,
    "host": "",
    **APP_KEYS_INPUT,
}
CLOUD_DEVICE = {
    "devId": DEVICE_ID,
    "name": "M&C Smart Feeder 6L Camera",
    "localKey": NEW_LOCAL_KEY,
    "productId": "pid",
}


async def _wait_for(predicate, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.05)):
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met")


# ---------------------------------------------------------------- protocol
def test_protocol_matches_real_app() -> None:
    keys = EXAMPLE_KEYS
    assert hmac.new(keys.sign_key.encode(), APP_SIGN_INPUT.encode(), hashlib.sha256).hexdigest() == APP_SIGN
    assert mc_api.aes_key(keys.sign_key, APP_REQUEST_ID, None).decode() == APP_AES_KEY

    params = dict(item.split("=", 1) for item in APP_SIGN_INPUT.split("||"))
    params["postData"] = "encrypted"
    params["notSigned"] = "x"
    with patch.object(mc_api, "_swap_md5", return_value="f0483e0424f33444b12fbe59247d2a9c"):
        assert mc_api.sign_params(keys.sign_key, params) == APP_SIGN


def test_crypto_roundtrip() -> None:
    key = b"0123456789abcdef"
    assert mc_api.decrypt(key, mc_api.encrypt(key, '{"a":1}')) == '{"a":1}'
    # gzip payloads are transparently decoded on decrypt.
    nonce = b"\0" * 12
    zipped = base64.b64encode(
        nonce + AESGCM(key).encrypt(nonce, gzip.compress(b'{"b":2}'), None)
    ).decode()
    assert mc_api.decrypt(key, zipped) == '{"b":2}'

    private = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    numbers = private.public_key().public_numbers()
    pw_hash = mc_api.password_hash("secret")
    out = mc_api.rsa_password(pw_hash, str(numbers.n), str(numbers.e))
    assert private.decrypt(bytes.fromhex(out), padding.PKCS1v15()).decode() == pw_hash


def test_meal_plan() -> None:
    meals = meal_plan.decode(REAL_DPS["207"])
    assert [(m.time, m.portions, m.enabled, m.days) for m in meals] == [
        ("07:00", 2, True, 0x7F),
        ("19:00", 2, True, 0x7F),
        ("13:00", 1, False, 0x7F),
    ]
    assert meal_plan.encode(meals) == REAL_DPS["207"]
    assert meal_plan.parse_days(["mon", "SUN"]) == 0b1000001
    assert meal_plan.decode("xyz") is None
    assert meal_plan.decode("7f2500021000000") is None


# ---------------------------------------------------------------- config flow
async def test_account_config_flow(hass: HomeAssistant) -> None:
    async def fake_login(self, email, pw_hash, country):
        assert pw_hash == hashlib.md5(b"pw_cleartext_123").hexdigest()
        self.user = Session(sid="sid", ecode="ec", host="https://a1.tuyaeu.com")
        return self.user

    with (
        patch.object(mc_api.MollyCodyApi, "login", fake_login),
        patch.object(
            mc_api.MollyCodyApi,
            "all_devices",
            AsyncMock(return_value=[{"devId": "cam1", "name": "Other"}, CLOUD_DEVICE]),
        ),
        patch("custom_components.mollycody_feeder.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "account"}
        )
        assert result["step_id"] == "account"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"email": "user@example.com", "password": "pw_cleartext_123",
             "country_code": "39", "region": "eu", **APP_KEYS_INPUT},
        )
        assert result["step_id"] == "account_device"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"device_id": DEVICE_ID, "host": ""}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data["source"] == "account"
    assert data["local_key"] == NEW_LOCAL_KEY
    assert data["session"]["sid"] == "sid"
    assert data["app_secret"] == EXAMPLE_KEYS.app_secret
    assert "pw_cleartext_123" not in str(data)


async def test_account_config_flow_bad_login(hass: HomeAssistant) -> None:
    with patch.object(
        mc_api.MollyCodyApi, "login", AsyncMock(side_effect=MollyCodyAuthError("bad"))
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "account"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"email": "user@example.com", "password": "x",
             "country_code": "39", "region": "eu", **APP_KEYS_INPUT},
        )
    assert result["errors"] == {"base": "invalid_auth"}


# ---------------------------------------------------------------- runtime
async def test_account_setup_feed_and_meal_plan(hass: HomeAssistant, fake_tinytuya) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ACCOUNT_DATA, unique_id=DEVICE_ID)
    entry.add_to_hass(hass)
    # First call: expired session -> re-login -> retry.
    all_devices = AsyncMock(side_effect=[MollyCodyAuthError("expired", "USER_SESSION_INVALID"), [CLOUD_DEVICE]])
    login = AsyncMock(return_value=Session(sid="sid1", ecode="ec1", host="https://a1.tuyaeu.com"))

    async def fake_login(self, *args):
        self.user = await login(*args)
        return self.user

    with (
        patch.object(mc_api.MollyCodyApi, "all_devices", all_devices),
        patch.object(mc_api.MollyCodyApi, "login", fake_login),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    login.assert_awaited_once_with("user@example.com", ACCOUNT_DATA["password_hash"], "39")
    assert entry.data["local_key"] == NEW_LOCAL_KEY
    assert entry.data["session"]["sid"] == "sid1"

    conn = f"binary_sensor.{P}_local_connection"
    await _wait_for(lambda: hass.states.get(conn).state == "on")
    plan = hass.states.get(f"sensor.{P}_meal_plan")
    assert plan.state == "2"
    assert plan.attributes["next_times"] == ["07:00", "19:00"]
    assert plan.attributes["daily_portions"] == 4

    device = fake_tinytuya.instances[-1]
    await hass.services.async_call(DOMAIN, "feed", {"portions": 3}, blocking=True)
    await _wait_for(lambda: (201, 3) in device.sent)

    # The feeder reports the HA-triggered feed with a remote source code (0x01);
    # within the command window it must be attributed to Home Assistant.
    fake_tinytuya.pushes.append({"201": 3, "206": (0x01 << 16) | (3 << 8)})
    await _wait_for(lambda: hass.states.get(f"sensor.{P}_last_meal_source").state == "home_assistant")
    assert hass.states.get(f"event.{P}_meal_dispensed").attributes["source"] == "home_assistant"

    # Dispensed-today counts every feed; planned-today comes from the schedule.
    await _wait_for(lambda: hass.states.get(f"sensor.{P}_food_dispensed_today").state == "3")
    assert hass.states.get(f"sensor.{P}_food_planned_today").state == "4"
    assert hass.states.get(f"sensor.{P}_food_planned_today").attributes["remaining_today"] == 1
    assert hass.states.get(f"sensor.{P}_next_feed_portions").state == "2"
    assert hass.states.get(f"sensor.{P}_next_planned_feed").attributes["portions"] == 2

    # Meal-slot editor: slots are seeded from the plan (07:00 x2, 13:00 off, 19:00 x2).
    assert hass.states.get(f"time.{P}_meal_1_time").state == "07:00:00"
    assert hass.states.get(f"number.{P}_meal_1_portions").state == "2"
    assert hass.states.get(f"number.{P}_meal_2_portions").state == "0"  # 13:00 disabled
    # Add a meal in an empty slot: set time then portions -> schedule rewritten.
    await hass.services.async_call(
        "time", "set_value", {"entity_id": f"time.{P}_meal_4_time", "time": "06:30:00"}, blocking=True
    )
    await hass.services.async_call(
        "number", "set_value", {"entity_id": f"number.{P}_meal_4_portions", "value": 1}, blocking=True
    )
    await _wait_for(
        lambda: (207, "7f06300110000007f07000210000007f1900021000000") in device.sent
    )

    await hass.services.async_call(
        DOMAIN,
        "set_meal_plan",
        {"meals": [{"time": "7:30", "portions": 2}, {"time": "18:00", "portions": 1, "days": ["sat", "sun"]}]},
        blocking=True,
    )
    await _wait_for(lambda: (207, "7f0730021000000601800011000000") in device.sent)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_account_cloud_fallback(hass: HomeAssistant, fake_tinytuya) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ACCOUNT_DATA, unique_id=DEVICE_ID)
    entry.add_to_hass(hass)
    publish = AsyncMock(return_value=True)
    with (
        patch("tinytuya.find_device", return_value={}),
        patch.object(mc_api.MollyCodyApi, "all_devices", AsyncMock(return_value=[CLOUD_DEVICE])),
        patch.object(mc_api.MollyCodyApi, "publish_dps", publish),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(f"button.{P}_feed").state != "unavailable"
        await hass.services.async_call(DOMAIN, "feed", {"portions": 2}, blocking=True)
        publish.assert_awaited_once_with(DEVICE_ID, {"201": 2})
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_account_offline_and_reauth(hass: HomeAssistant, fake_tinytuya) -> None:
    # Cloud down: keep working over LAN with the stored local key.
    entry = MockConfigEntry(domain=DOMAIN, data=ACCOUNT_DATA, unique_id=DEVICE_ID)
    entry.add_to_hass(hass)
    with patch.object(
        mc_api.MollyCodyApi, "all_devices", AsyncMock(side_effect=mc_api.MollyCodyError("down"))
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["local_key"] == LOCAL_KEY
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    # Session expired and password changed: ask the user to log in again.
    with (
        patch.object(
            mc_api.MollyCodyApi, "all_devices", AsyncMock(side_effect=MollyCodyAuthError("expired"))
        ),
        patch.object(mc_api.MollyCodyApi, "login", AsyncMock(side_effect=MollyCodyAuthError("bad"))),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(flow["context"]["source"] == "reauth" for flow in flows)
