"""Companion **go2rtc white-label** add-on: on Home Assistant OS / Supervised the
integration installs, configures and starts it automatically (plug & play), writes
the two local secret files it reads, and removes everything again when the entry is
deleted. On other installs this is skipped and the user points the integration at
an external go2rtc instance by hand.

Only non-secret identifiers are ever written here to disk under ``/share``; the
add-on image itself contains no credentials.
"""

from __future__ import annotations

from collections.abc import Mapping
import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.singleton import singleton

from .const import (
    CONF_API_DEVICE_ID,
    CONF_APP_KEY,
    CONF_APP_SECRET,
    CONF_BMP_KEY,
    CONF_CERT_SHA256,
    CONF_CH_KEY,
    CONF_DEVICE_ID,
    CONF_GO2RTC_RTSP,
    CONF_GO2RTC_URL,
    CONF_SESSION,
    CONF_SOURCE,
    CONF_SPEAKER_STREAM,
    CONF_STREAM_NAME,
    DEFAULT_STREAM_NAME,
    DOMAIN,
    SOURCE_ACCOUNT,
)

_LOGGER = logging.getLogger(__name__)

# The add-on repository the integration adds to the Supervisor store, and the
# add-on's own config.yaml ``slug``. Supervisor assigns a custom-repo add-on the
# slug ``<sha1(url.lower())[:8]>_<config-slug>`` (verified against Supervisor's
# store/utils.get_hash_from_repository + store/data app_slug assembly).
ADDON_REPOSITORY = "https://github.com/marcopiccinni/mollycody-addons"
ADDON_CONFIG_SLUG = "mollycody_go2rtc"
ADDON_NAME = "Molly&Cody go2rtc"

# go2rtc ports exposed by the add-on.
ADDON_API_PORT = 1984
ADDON_RTSP_PORT = 8554

# Where the add-on reads its runtime secrets (mapped into the add-on as /share).
SHARE_SUBDIR = "mollycody"
SESSION_FILENAME = "session.json"
SECRETS_FILENAME = "secrets.env"

DATA_ADDON_MANAGER = f"{DOMAIN}_addon_manager"

# secrets.env key  <-  config-entry key
_SECRET_ENV: dict[str, str] = {
    "MC_APP_KEY": CONF_APP_KEY,
    "MC_APP_SECRET": CONF_APP_SECRET,
    "MC_CERT_SHA256": CONF_CERT_SHA256,
    "MC_BMP_KEY": CONF_BMP_KEY,
    "MC_CHKEY": CONF_CH_KEY,
}


def addon_slug() -> str:
    """The Supervisor-assigned slug for the add-on from our custom repo."""
    repo_hash = hashlib.sha1(ADDON_REPOSITORY.lower().encode()).hexdigest()[:8]
    return f"{repo_hash}_{ADDON_CONFIG_SLUG}"


# --- secret files ----------------------------------------------------------


def share_dir(base: str = "/share") -> Path:
    """Directory under /share that holds the add-on's secret files."""
    return Path(base) / SHARE_SUBDIR


def build_session_json(data: Mapping[str, Any]) -> dict[str, Any]:
    """The fork's session.json: the logged-in session + the app-side device id.

    ``data[CONF_SESSION]`` is ``Session.as_dict()`` = {sid, ecode, host}; the
    app device id (used in the MQTT clientId) is ``data[CONF_API_DEVICE_ID]``.
    """
    session = data.get(CONF_SESSION) or {}
    return {
        "sid": session.get("sid", ""),
        "ecode": session.get("ecode"),
        "host": session.get("host", ""),
        "device_id": data.get(CONF_API_DEVICE_ID, ""),
    }


def build_secrets_env(data: Mapping[str, Any]) -> str:
    """The fork's secrets.env body (OEM app signing keys), one KEY=value per line."""
    lines = [f"{env}={data.get(key, '')}" for env, key in _SECRET_ENV.items()]
    return "\n".join(lines) + "\n"


def write_secret_files(data: Mapping[str, Any], base: str = "/share") -> None:
    """Write session.json + secrets.env (0600) under /share/mollycody.

    Blocking file I/O: call via ``hass.async_add_executor_job``.
    """
    directory = share_dir(base)
    directory.mkdir(parents=True, exist_ok=True)

    session_path = directory / SESSION_FILENAME
    session_path.write_text(json.dumps(build_session_json(data)), encoding="utf-8")
    session_path.chmod(0o600)

    secrets_path = directory / SECRETS_FILENAME
    secrets_path.write_text(build_secrets_env(data), encoding="utf-8")
    secrets_path.chmod(0o600)

    _LOGGER.debug("Wrote add-on secret files to %s", directory)


def remove_secret_files(base: str = "/share") -> None:
    """Delete the secret files and their directory. Blocking: use an executor."""
    directory = share_dir(base)
    for name in (SESSION_FILENAME, SECRETS_FILENAME):
        (directory / name).unlink(missing_ok=True)
    try:
        directory.rmdir()
    except OSError:
        pass  # not empty / not present — leave it


# --- Supervisor orchestration ---------------------------------------------


@singleton(DATA_ADDON_MANAGER)
@callback
def get_addon_manager(hass: HomeAssistant):
    """Singleton AddonManager for the companion add-on (Supervisor only)."""
    from homeassistant.components.hassio import AddonManager  # noqa: PLC0415

    return AddonManager(hass, _LOGGER, ADDON_NAME, addon_slug())


async def _repo_present(client) -> bool:
    """Whether our add-on repository is already in the Supervisor store."""
    repos = await client.store.repositories_list()
    return any(
        getattr(r, "source", None) == ADDON_REPOSITORY
        or getattr(r, "url", None) == ADDON_REPOSITORY
        for r in repos
    )


async def _async_ensure_repository(hass: HomeAssistant) -> None:
    """Add our add-on repository to the Supervisor store if not already present.

    ``add_repository`` makes Supervisor clone the repo from GitHub; that HTTP call
    can time out while the clone is still running (especially during the startup
    boot-storm) even though the repository does get added. Treat a timeout as
    "maybe still in progress" and poll before giving up.
    """
    from aiohasupervisor import SupervisorError  # noqa: PLC0415
    from aiohasupervisor.models import StoreAddRepository  # noqa: PLC0415
    from homeassistant.components.hassio import get_supervisor_client  # noqa: PLC0415

    client = get_supervisor_client(hass)
    if await _repo_present(client):
        return

    _LOGGER.info("Adding add-on repository %s to the Supervisor store", ADDON_REPOSITORY)
    try:
        await client.store.add_repository(StoreAddRepository(repository=ADDON_REPOSITORY))
    except SupervisorError as err:
        # SupervisorTimeoutError is a SupervisorError. The clone usually completes
        # on the Supervisor side anyway — poll the store before treating it as a
        # failure (which would otherwise bubble up and trigger a retry).
        _LOGGER.debug("add_repository raised %s; polling store to confirm", err)
        for _ in range(12):
            await asyncio.sleep(5)
            if await _repo_present(client):
                _LOGGER.info("Add-on repository confirmed present after timeout")
                return
        raise


def _addon_options(data: Mapping[str, Any]) -> dict[str, Any]:
    directory = f"/share/{SHARE_SUBDIR}"
    return {
        "device_id": data[CONF_DEVICE_ID],
        "resolution": "hd",
        "stream_name": data.get(CONF_STREAM_NAME, DEFAULT_STREAM_NAME),
        "session_file": f"{directory}/{SESSION_FILENAME}",
        "secrets_file": f"{directory}/{SECRETS_FILENAME}",
        "log_level": "info",
    }


# How many times to retry the whole plug & play flow, and the pause between
# attempts. Supervisor calls (repo clone, add-on image build) are slow and can
# time out — a transient timeout should self-heal without the user restarting.
ENSURE_RETRIES = 6
ENSURE_RETRY_DELAY = 30  # seconds


async def async_ensure_addon(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Best-effort plug & play: write secrets, install/configure/start the add-on,
    and point the entry at it. Never raises — live video is optional to feeder
    control, so a Supervisor hiccup must not stop the integration from loading.

    Each attempt is idempotent (it re-checks repo/add-on state), so a timed-out
    repo clone or image build is simply picked up again on the next attempt.
    """
    if entry.data.get(CONF_SOURCE) != SOURCE_ACCOUNT:
        return
    try:
        # ``is_hassio`` lives in homeassistant.helpers.hassio on current HA; it is
        # no longer re-exported from homeassistant.components.hassio.
        from homeassistant.helpers.hassio import is_hassio  # noqa: PLC0415
    except ImportError:
        return
    if not is_hassio(hass):
        return  # manual mode: user points the integration at an external go2rtc

    for attempt in range(1, ENSURE_RETRIES + 1):
        try:
            await _async_ensure_addon_once(hass, entry)
            return
        except Exception as err:  # noqa: BLE001 - best-effort; video is optional
            if attempt >= ENSURE_RETRIES:
                _LOGGER.error(
                    "Companion go2rtc add-on setup failed after %d attempts: %s",
                    attempt,
                    err,
                )
                return
            _LOGGER.warning(
                "Companion add-on setup attempt %d/%d failed (%s); retrying in %ds",
                attempt,
                ENSURE_RETRIES,
                err,
                ENSURE_RETRY_DELAY,
            )
            await asyncio.sleep(ENSURE_RETRY_DELAY)


async def _async_ensure_addon_once(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """One attempt at the plug & play flow. Raises on any Supervisor error so the
    caller can retry; raises too if the add-on is not fully up yet."""
    from homeassistant.components.hassio import AddonState  # noqa: PLC0415

    data = {**entry.data, **entry.options}
    await hass.async_add_executor_job(write_secret_files, data)
    await _async_ensure_repository(hass)

    manager = get_addon_manager(hass)
    info = await manager.async_get_addon_info()
    if info.state == AddonState.NOT_INSTALLED:
        _LOGGER.info(
            "Installing companion add-on %s (first build may take a few minutes)",
            addon_slug(),
        )
        await manager.async_install_addon()
        info = await manager.async_get_addon_info()

    # Preserve add-on options the user sets directly in the add-on UI (e.g. the
    # camera "rotate" angle): this integration does not model them, but must not
    # reset them when it writes the options it does manage.
    opts = _addon_options(data)
    current = getattr(info, "options", None) or {}
    if "rotate" in current:
        opts["rotate"] = current["rotate"]
    await manager.async_set_addon_options(opts)

    info = await manager.async_get_addon_info()
    if info.state != AddonState.RUNNING:
        _LOGGER.info("Starting companion add-on %s", addon_slug())
        await manager.async_start_addon()
        info = await manager.async_get_addon_info()

    if info.state != AddonState.RUNNING or not info.hostname:
        # Still installing/starting — raise so the retry loop checks again.
        raise RuntimeError(f"companion add-on not running yet (state={info.state})")

    host = info.hostname
    base = f"http://{host}:{ADDON_API_PORT}"
    rtsp = f"rtsp://{host}:{ADDON_RTSP_PORT}"
    stream = data.get(CONF_STREAM_NAME, DEFAULT_STREAM_NAME)
    # The camera uses `stream`. When rotation is on, the add-on makes `stream` an
    # ffmpeg (video-only) stream and keeps the raw tuya producer under
    # `<stream>_src`; the speaker talk-back must target that raw stream. Default
    # to 90 when the add-on does not report rotate (matches the add-on default).
    rotate = (current or {}).get("rotate", 90)
    try:
        rotated = int(str(rotate)) != 0
    except (TypeError, ValueError):
        rotated = False
    speaker_stream = f"{stream}_src" if rotated else stream
    if (
        entry.options.get(CONF_GO2RTC_URL) != base
        or entry.options.get(CONF_GO2RTC_RTSP) != rtsp
        or entry.options.get(CONF_STREAM_NAME) != stream
        or entry.options.get(CONF_SPEAKER_STREAM) != speaker_stream
    ):
        _LOGGER.info("Pointing integration at the companion add-on: %s", base)
        hass.config_entries.async_update_entry(
            entry,
            options={
                **entry.options,
                CONF_GO2RTC_URL: base,
                CONF_GO2RTC_RTSP: rtsp,
                CONF_STREAM_NAME: stream,
                CONF_SPEAKER_STREAM: speaker_stream,
            },
        )


async def async_remove_addon(hass: HomeAssistant) -> None:
    """Uninstall the add-on, remove the store repository, and delete the secret
    files. Called only when the last feeder entry is removed. Best-effort.
    """
    from homeassistant.helpers.hassio import is_hassio  # noqa: PLC0415

    if is_hassio(hass):
        from aiohasupervisor import SupervisorError  # noqa: PLC0415
        from homeassistant.components.hassio import (  # noqa: PLC0415
            AddonError,
            AddonState,
            get_supervisor_client,
        )

        try:
            manager = get_addon_manager(hass)
            info = await manager.async_get_addon_info()
            if info.state != AddonState.NOT_INSTALLED:
                _LOGGER.info("Uninstalling companion add-on %s", addon_slug())
                await manager.async_uninstall_addon()
            client = get_supervisor_client(hass)
            repos = await client.store.repositories_list()
            match = next(
                (
                    r
                    for r in repos
                    if getattr(r, "source", None) == ADDON_REPOSITORY
                    or getattr(r, "url", None) == ADDON_REPOSITORY
                ),
                None,
            )
            if match is not None:
                await client.store.remove_repository(match.slug)
        except (AddonError, SupervisorError, OSError) as err:
            _LOGGER.warning("Companion add-on cleanup failed: %s", err)

    await hass.async_add_executor_job(remove_secret_files)
