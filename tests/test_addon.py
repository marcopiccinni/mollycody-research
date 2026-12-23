"""Tests for the companion go2rtc add-on helpers (addon.py)."""

from __future__ import annotations

import hashlib
import json

from custom_components.mollycody_feeder import addon
from custom_components.mollycody_feeder.const import (
    CONF_API_DEVICE_ID,
    CONF_APP_KEY,
    CONF_APP_SECRET,
    CONF_BMP_KEY,
    CONF_CERT_SHA256,
    CONF_CH_KEY,
    CONF_SESSION,
)


def test_addon_slug_matches_supervisor_formula() -> None:
    """Slug = sha1(repo_url.lower())[:8] + '_' + config-slug (Supervisor rule)."""
    expected_hash = hashlib.sha1(addon.ADDON_REPOSITORY.lower().encode()).hexdigest()[:8]
    assert addon.addon_slug() == f"{expected_hash}_{addon.ADDON_CONFIG_SLUG}"
    # Deterministic and short enough for Supervisor's socket-path limit.
    assert addon.addon_slug() == "d32e7159_mollycody_go2rtc"
    assert len(addon.addon_slug()) < 64


def test_build_session_json() -> None:
    data = {
        CONF_SESSION: {"sid": "S1", "ecode": "E1", "host": "https://a1-eu.mollycody.tech"},
        CONF_API_DEVICE_ID: "appdev123",
    }
    assert addon.build_session_json(data) == {
        "sid": "S1",
        "ecode": "E1",
        "host": "https://a1-eu.mollycody.tech",
        "device_id": "appdev123",
    }


def test_build_session_json_missing_fields() -> None:
    assert addon.build_session_json({}) == {
        "sid": "",
        "ecode": None,
        "host": "",
        "device_id": "",
    }


def test_build_secrets_env_maps_app_keys() -> None:
    data = {
        CONF_APP_KEY: "k",
        CONF_APP_SECRET: "s",
        CONF_CERT_SHA256: "c",
        CONF_BMP_KEY: "b",
        CONF_CH_KEY: "h",
    }
    body = addon.build_secrets_env(data)
    assert "MC_APP_KEY=k" in body
    assert "MC_APP_SECRET=s" in body
    assert "MC_CERT_SHA256=c" in body
    assert "MC_BMP_KEY=b" in body
    assert "MC_CHKEY=h" in body
    assert body.endswith("\n")


def test_write_and_remove_secret_files(tmp_path) -> None:
    data = {
        CONF_SESSION: {"sid": "S", "ecode": "E", "host": "H"},
        CONF_API_DEVICE_ID: "D",
        CONF_APP_KEY: "k",
        CONF_APP_SECRET: "s",
        CONF_CERT_SHA256: "c",
        CONF_BMP_KEY: "b",
        CONF_CH_KEY: "h",
    }
    addon.write_secret_files(data, base=str(tmp_path))
    directory = tmp_path / addon.SHARE_SUBDIR

    session = json.loads((directory / addon.SESSION_FILENAME).read_text())
    assert session == {"sid": "S", "ecode": "E", "host": "H", "device_id": "D"}
    assert (directory / addon.SESSION_FILENAME).stat().st_mode & 0o777 == 0o600

    secrets = (directory / addon.SECRETS_FILENAME).read_text()
    assert "MC_APP_KEY=k" in secrets
    assert (directory / addon.SECRETS_FILENAME).stat().st_mode & 0o777 == 0o600

    addon.remove_secret_files(base=str(tmp_path))
    assert not (directory / addon.SESSION_FILENAME).exists()
    assert not (directory / addon.SECRETS_FILENAME).exists()
    assert not directory.exists()
