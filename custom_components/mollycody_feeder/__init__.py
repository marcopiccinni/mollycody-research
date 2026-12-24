"""Molly&Cody Smart Feeder - local feeder control for Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import (
    CoreState,
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.helpers.event import async_track_time_change
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    ServiceValidationError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType

from . import meal_plan
from .cloud import CloudTap
from .const import (
    ATTR_CODE,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DAYS,
    ATTR_DP,
    ATTR_ENABLED,
    ATTR_MEALS,
    ATTR_PORTIONS,
    ATTR_TIME,
    ATTR_VALUE,
    CONF_API_DEVICE_ID,
    CONF_COUNTRY_CODE,
    CONF_DEVICE_ID,
    CONF_EMAIL,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_NAME,
    CONF_PASSWORD_HASH,
    CONF_PRODUCT_ID,
    CONF_REGION,
    CONF_SESSION,
    CONF_SOURCE,
    DOMAIN,
    SERVICE_FEED,
    SERVICE_SEND_CLOUD_COMMAND,
    SERVICE_SET_LOCAL_DP,
    SERVICE_SET_MEAL_PLAN,
    SOURCE_ACCOUNT,
    SOURCE_TUYA,
)
from .explorer import FeederExplorer
from .feeder import Feeder
from .local import LocalWorker
from .mc_api import (
    REGIONS,
    AppKeys,
    MollyCodyApi,
    MollyCodyAuthError,
    MollyCodyError,
    Session,
)
from .tuya_bridge import find_tuya_device
from .addon import async_ensure_addon, async_remove_addon

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.IMAGE,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class FeederRuntime:
    """Runtime objects of a config entry."""

    explorer: FeederExplorer
    feeder: Feeder
    cloud: CloudTap | None
    local: LocalWorker | None
    api: MollyCodyApi | None = None
    gid: Any = None  # home/group id (device "ownerId"), for cloud media access


type FeederConfigEntry = ConfigEntry[FeederRuntime]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services (usable from automations and scripts)."""

    def _entry(call: ServiceCall) -> FeederConfigEntry:
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        entries = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
            and (entry_id is None or entry.entry_id == entry_id)
        ]
        if not entries:
            raise ServiceValidationError("Nessun feeder Molly&Cody configurato/caricato")
        return entries[0]

    async def feed(call: ServiceCall) -> dict[str, Any]:
        runtime = _entry(call).runtime_data
        portions = call.data.get(ATTR_PORTIONS) or runtime.feeder.portions_setting
        try:
            sent = await runtime.feeder.async_feed(portions)
        except (RuntimeError, MollyCodyError) as err:
            raise ServiceValidationError(str(err)) from err
        return {"portions": sent}

    hass.services.async_register(
        DOMAIN,
        SERVICE_FEED,
        feed,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
                vol.Optional(ATTR_PORTIONS): vol.All(vol.Coerce(int), vol.Range(min=1, max=50)),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def set_local_dp(call: ServiceCall) -> None:
        runtime = _entry(call).runtime_data
        if runtime.local is None or not runtime.explorer.local_connected:
            raise ServiceValidationError(
                f"Connessione locale non attiva: {runtime.explorer.local_error}"
            )
        runtime.local.set_dp(call.data[ATTR_DP], call.data[ATTR_VALUE])

    async def send_cloud_command(call: ServiceCall) -> dict[str, Any]:
        runtime = _entry(call).runtime_data
        manager, _device = find_tuya_device(hass, runtime.explorer.device_id)
        if manager is None or runtime.cloud is None:
            raise ServiceValidationError("Integrazione Tuya non disponibile")
        commands = [{"code": str(call.data[ATTR_CODE]), "value": call.data[ATTR_VALUE]}]
        api = getattr(manager, "customer_api", None)
        if api is None:
            raise ServiceValidationError("API cloud Tuya non disponibile")
        result = await hass.async_add_executor_job(
            api.post,
            f"/v1.1/m/thing/{runtime.explorer.device_id}/commands",
            None,
            {"commands": commands},
        )
        runtime.explorer.last_command = {
            "type": "cloud",
            "commands": commands,
            "result": result,
        }
        runtime.explorer.notify()
        return {"result": result}

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_LOCAL_DP,
        set_local_dp,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
                vol.Required(ATTR_DP): vol.All(vol.Coerce(int), vol.Range(min=1, max=255)),
                vol.Required(ATTR_VALUE): object,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_CLOUD_COMMAND,
        send_cloud_command,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
                vol.Required(ATTR_CODE): cv.string,
                vol.Required(ATTR_VALUE): object,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def set_meal_plan(call: ServiceCall) -> None:
        runtime = _entry(call).runtime_data
        meals = []
        for item in call.data[ATTR_MEALS]:
            hour, minute = (int(part) for part in str(item[ATTR_TIME]).split(":")[:2])
            meals.append(
                meal_plan.Meal(
                    days=meal_plan.parse_days(item.get(ATTR_DAYS)),
                    hour=hour,
                    minute=minute,
                    portions=max(1, min(int(item[ATTR_PORTIONS]), runtime.feeder.max_portions)),
                    enabled=item.get(ATTR_ENABLED, True),
                )
            )
        try:
            await runtime.feeder.async_set_meal_plan(meals)
        except (RuntimeError, MollyCodyError) as err:
            raise ServiceValidationError(str(err)) from err

    meal_schema = vol.Schema(
        {
            vol.Required(ATTR_TIME): vol.Match(r"^([01]?\d|2[0-3]):[0-5]\d(:\d\d)?$"),
            vol.Required(ATTR_PORTIONS): vol.All(vol.Coerce(int), vol.Range(min=1, max=50)),
            vol.Optional(ATTR_DAYS): vol.All(
                cv.ensure_list, [vol.In(meal_plan.WEEKDAYS + tuple(d.upper() for d in meal_plan.WEEKDAYS))]
            ),
            vol.Optional(ATTR_ENABLED, default=True): cv.boolean,
        }
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_MEAL_PLAN,
        set_meal_plan,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
                vol.Required(ATTR_MEALS): vol.All(
                    cv.ensure_list, [meal_schema], vol.Length(max=meal_plan.MAX_MEALS)
                ),
            }
        ),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FeederConfigEntry) -> bool:
    """Set up the feeder from a config entry."""
    if entry.data.get(CONF_SOURCE) == SOURCE_ACCOUNT:
        ok = await _async_setup_account(hass, entry)
    else:
        ok = await _async_setup_tuya(hass, entry)
    if ok:
        _schedule_daily_rollover(hass, entry)
        # Reload when options change (e.g. the add-on manager points us at the
        # add-on, or the user edits the go2rtc URL) so the camera/speaker pick it up.
        entry.async_on_unload(entry.add_update_listener(_async_reload_on_update))
    return ok


async def _async_reload_on_update(hass: HomeAssistant, entry: FeederConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: FeederConfigEntry) -> None:
    """On deletion of the last account feeder, uninstall the companion add-on,
    remove its store repository, and delete the local secret files."""
    if entry.data.get(CONF_SOURCE) != SOURCE_ACCOUNT:
        return
    others = [
        other
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
        and other.data.get(CONF_SOURCE) == SOURCE_ACCOUNT
    ]
    if others:
        _LOGGER.info("Other feeder(s) still configured; leaving the companion add-on")
        return
    await async_remove_addon(hass)


@callback
def _schedule_daily_rollover(hass: HomeAssistant, entry: FeederConfigEntry) -> None:
    """Refresh the daily sensors at local midnight so 'today' totals roll to 0.

    The 'food dispensed/planned today' sensors (and their weight counterparts)
    are computed per calendar day, but nothing recomputes them on its own: push
    a refresh at 00:00 so they reset exactly at midnight, not at the next event.
    """
    explorer = entry.runtime_data.explorer

    @callback
    def _rollover(_now) -> None:
        explorer.notify()

    entry.async_on_unload(
        async_track_time_change(hass, _rollover, hour=0, minute=0, second=0)
    )


async def _async_setup_tuya(hass: HomeAssistant, entry: FeederConfigEntry) -> bool:
    """Feeder paired to Tuya Smart / Smart Life, seen through the official Tuya integration."""
    device_id: str = entry.data[CONF_DEVICE_ID]
    _manager, device = find_tuya_device(hass, device_id)
    if device is None:
        raise ConfigEntryNotReady(
            "Il feeder non è (ancora) disponibile nell'integrazione Tuya ufficiale"
        )

    explorer = FeederExplorer(hass, device_id, getattr(device, "name", device_id))
    explorer.source = SOURCE_TUYA
    explorer.device_info = {
        "source": SOURCE_TUYA,
        "product_id": getattr(device, "product_id", None),
        "product_name": getattr(device, "product_name", None),
        "category": getattr(device, "category", None),
        "support_local": getattr(device, "support_local", None),
        "local_strategy_dp_ids": sorted(
            str(dp) for dp in (getattr(device, "local_strategy", None) or {})
        ),
        "cloud_status_codes": sorted((getattr(device, "status", None) or {}).keys()),
        "local_key_available": bool(getattr(device, "local_key", None)),
        "manual_host": entry.data.get(CONF_HOST) or None,
    }

    feeder = Feeder(hass, explorer)
    cloud = CloudTap(hass, explorer)
    cloud.start()

    local: LocalWorker | None = None
    local_key = getattr(device, "local_key", None)
    if local_key:
        local = LocalWorker(explorer, local_key, entry.data.get(CONF_HOST))
        feeder.attach_local(local)
        local.start()
    else:
        explorer.local_error = "la local key non è fornita dall'integrazione Tuya"

    entry.runtime_data = FeederRuntime(
        explorer=explorer, feeder=feeder, cloud=cloud, local=local
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_setup_account(hass: HomeAssistant, entry: FeederConfigEntry) -> bool:
    """Feeder paired to the Molly&Cody app, reached with the app account."""
    data = entry.data
    device_id: str = data[CONF_DEVICE_ID]
    keys = await hass.async_add_executor_job(AppKeys.from_entry, data)
    api = MollyCodyApi(
        async_get_clientsession(hass),
        keys,
        host=REGIONS.get(data.get(CONF_REGION, "eu"), REGIONS["eu"]),
        device_id=data[CONF_API_DEVICE_ID],
    )
    if data.get(CONF_SESSION):
        api.user = Session(**data[CONF_SESSION])

    async def relogin() -> None:
        try:
            await api.login(data[CONF_EMAIL], data[CONF_PASSWORD_HASH], data[CONF_COUNTRY_CODE])
        except MollyCodyAuthError as err:
            raise ConfigEntryAuthFailed(f"Login Molly&Cody non riuscito: {err}") from err
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_SESSION: api.user.as_dict() if api.user else None}
        )

    async def with_session(func, *args):
        try:
            return await func(*args)
        except MollyCodyAuthError:
            await relogin()
            return await func(*args)

    # Refresh the local key (it changes when the feeder is paired again).
    local_key: str | None = data.get(CONF_LOCAL_KEY)
    name: str = data.get(CONF_NAME) or device_id
    gid: Any = None  # home/group id; the device carries it as "ownerId"
    try:
        devices = await with_session(api.all_devices)
    except (MollyCodyError, aiohttp.ClientError, TimeoutError) as err:
        if not local_key:
            raise ConfigEntryNotReady(f"Cloud Molly&Cody non raggiungibile: {err}") from err
        _LOGGER.warning("Cloud Molly&Cody non raggiungibile, uso la local key salvata: %s", err)
    else:
        device = next((d for d in devices if str(d.get("devId")) == device_id), None)
        if device is None:
            raise ConfigEntryNotReady(
                "Il feeder non è più nell'account Molly&Cody (è stato rimosso o associato a un altro account?)"
            )
        name = device.get("name") or name
        gid = device.get("ownerId")
        if device.get("localKey") and device["localKey"] != local_key:
            local_key = device["localKey"]
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_LOCAL_KEY: local_key, CONF_NAME: name}
            )

    explorer = FeederExplorer(hass, device_id, name)
    explorer.source = SOURCE_ACCOUNT
    explorer.device_info = {
        "source": SOURCE_ACCOUNT,
        "product_id": data.get(CONF_PRODUCT_ID),
        "product_name": "M&C Smart Feeder",
        "local_key_available": bool(local_key),
        "manual_host": data.get(CONF_HOST) or None,
        "api_host": api.user.host if api.user else api.host,
    }
    feeder = Feeder(hass, explorer)

    async def cloud_publish(dps):
        return await with_session(api.publish_dps, device_id, dps)

    feeder.cloud_publish = cloud_publish

    async def media_fetch(bucket, object_path, aes_key_hex):
        """Download+decrypt a cloud media object (motion snapshot), relogging in if needed."""
        return await with_session(api.fetch_media, device_id, gid, bucket, object_path, aes_key_hex)

    feeder.media_fetch = media_fetch

    local: LocalWorker | None = None
    if local_key:
        local = LocalWorker(explorer, local_key, data.get(CONF_HOST))
        feeder.attach_local(local)
        local.start()
    else:
        explorer.local_error = "local key non disponibile dall'account Molly&Cody"

    entry.runtime_data = FeederRuntime(
        explorer=explorer, feeder=feeder, cloud=None, local=local, api=api, gid=gid
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Plug & play: on HA OS / Supervised, install/configure/start the companion
    # go2rtc add-on and point ourselves at it. Deferred until HA has finished
    # starting so the Supervisor calls (repo clone, image build) don't fight the
    # boot-storm and time out; runs in the background so it never blocks setup.
    @callback
    def _kick_ensure_addon(_event: Any = None) -> None:
        entry.async_create_background_task(
            hass, async_ensure_addon(hass, entry), "mollycody_ensure_addon"
        )

    if hass.state is CoreState.running:
        _kick_ensure_addon()
    else:
        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _kick_ensure_addon)
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FeederConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime = entry.runtime_data
        if runtime.cloud is not None:
            runtime.cloud.stop()
        if runtime.local is not None:
            runtime.local.stop()
            await hass.async_add_executor_job(runtime.local.join, 10)
    return unloaded
