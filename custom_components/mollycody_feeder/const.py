"""Constants for the Molly&Cody Smart Feeder integration."""

from __future__ import annotations

DOMAIN = "mollycody_feeder"
TUYA_DOMAIN = "tuya"

CONF_DEVICE_ID = "device_id"
CONF_HOST = "host"

# Source of the feeder: the official Tuya integration (default, v0.x entries)
# or a Molly&Cody app account.
CONF_SOURCE = "source"
SOURCE_TUYA = "tuya"
SOURCE_ACCOUNT = "account"
CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_PASSWORD_HASH = "password_hash"
CONF_COUNTRY_CODE = "country_code"
CONF_REGION = "region"
CONF_SESSION = "session"
CONF_API_DEVICE_ID = "api_device_id"
CONF_LOCAL_KEY = "local_key"
CONF_NAME = "name"
CONF_PRODUCT_ID = "product_id"
# App signing keys (entered in the config flow, stored in the entry).
CONF_APP_KEY = "app_key"
CONF_APP_SECRET = "app_secret"
CONF_CERT_SHA256 = "cert_sha256"
CONF_BMP_KEY = "bmp_key"
CONF_CH_KEY = "ch_key"
APP_KEY_FIELDS = (CONF_APP_KEY, CONF_APP_SECRET, CONF_CERT_SHA256, CONF_BMP_KEY, CONF_CH_KEY)

# Live video + speaker are served by an EXTERNAL go2rtc instance (our Tuya
# white-label fork) running alongside HA: the camera streams from it and the
# speaker (talk-back) pushes audio into it. These point HA at that fork.
CONF_GO2RTC_URL = "go2rtc_url"  # base HTTP API, e.g. http://127.0.0.1:1984
CONF_GO2RTC_RTSP = "go2rtc_rtsp"  # RTSP base, e.g. rtsp://127.0.0.1:8554
CONF_STREAM_NAME = "stream_name"  # go2rtc stream name for the camera (video)
# When the camera is rotated, its stream_name is an ffmpeg-transcoded (video
# only) stream; the speaker talk-back must instead target the raw `tuya:` stream
# that carries the two-way-audio back-channel (the add-on names it "<name>_src").
CONF_SPEAKER_STREAM = "speaker_stream"
DEFAULT_GO2RTC_URL = "http://127.0.0.1:1984"
DEFAULT_GO2RTC_RTSP = "rtsp://127.0.0.1:8554"
DEFAULT_STREAM_NAME = "mollycody"
# Codec requested on the go2rtc speaker back-channel (fork negotiates PCMU/8000;
# PCMA is the community-confirmed fallback on some cameras).
DEFAULT_SPEAKER_CODEC = "pcmu"

# Camera/control datapoints, mapped live from the Molly&Cody app (2026-12-18)
# by toggling each setting and watching tuya.m.device.dp.get.
DP_STATUS_LED = "101"  # status LED indicator (bool)
DP_FLIP = "103"  # flip the image (bool)
DP_WATERMARK = "104"  # timestamp watermark/OSD on the video (bool)
DP_MOTION_SENSITIVITY = "106"  # enum "0" low / "1" medium / "2" high
DP_NIGHT_VISION = "108"  # enum "0" auto / "1" off / "2" always on
DP_MOTION = "134"  # motion detection on/off (bool)
# Option value <-> label maps for the enum datapoints.
NIGHT_VISION_OPTIONS = {"0": "auto", "1": "off", "2": "on"}
MOTION_SENSITIVITY_OPTIONS = {"0": "low", "1": "medium", "2": "high"}

# How many DP changes / raw cloud messages to keep for diagnostics.
MAX_CHANGES = 200
MAX_CLOUD_MESSAGES = 100
# Values longer than this are truncated in entity attributes and diagnostics.
MAX_VALUE_LEN = 300

# Local protocol versions tried when the version is not known from discovery.
LOCAL_VERSIONS = (3.5, 3.4, 3.3)
HEARTBEAT_INTERVAL = 9  # seconds
FULL_STATUS_INTERVAL = 300  # seconds
RECONNECT_DELAY = 30  # seconds
REDISCOVER_DELAY = 120  # seconds

SERVICE_FEED = "feed"
SERVICE_SET_LOCAL_DP = "set_local_dp"
SERVICE_SEND_CLOUD_COMMAND = "send_cloud_command"
SERVICE_SET_MEAL_PLAN = "set_meal_plan"
ATTR_MEALS = "meals"
ATTR_TIME = "time"
ATTR_DAYS = "days"
ATTR_ENABLED = "enabled"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_DP = "dp"
ATTR_CODE = "code"
ATTR_VALUE = "value"
ATTR_PORTIONS = "portions"
