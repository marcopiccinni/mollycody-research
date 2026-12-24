"""Client for the Molly&Cody app cloud (Tuya "Thing" white-label mobile API).

This is the API the official Molly&Cody app talks to. The app identity
(app key/secret, certificate hash, bmp key, chKey) is the same for every
user and lives in ``app_keys.json``; when an app update changes it, run
``tools/extract_keys`` to refresh that file.

Protocol (see tools/extract_keys/README.md for how it was verified):

* ``sign_key = <package>_<cert SHA-256 AA:BB:..>_<bmpKey>_<appSecret>``
* ``sign = HMAC-SHA256(sign_key, "k=v||k=v...")`` over the whitelisted,
  non-empty, sorted parameters; ``postData`` is replaced by the swapped MD5
  of the *encrypted* postData.
* ``aes_key = HMAC-SHA256(key=requestId, msg=sign_key[+"_"+ecode]).hex()[:16]``
  (``ecode`` only for requests that need the user session).
* ``postData = base64(nonce12 || AES-128-GCM(aes_key, json))``; responses
  carry ``result`` encrypted the same way (sometimes gzipped) plus a
  ``sign = md5("result=..||t=..||<aes_key>")``.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import gzip
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import time
from typing import Any
import urllib.parse
import uuid

import aiohttp
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_LOGGER = logging.getLogger(__name__)

KEYS_FILE = Path(__file__).with_name("app_keys.json")

# App identity defaults (not secret): used when the config entry does not carry
# them. The signing material (app_key/app_secret/cert_sha256/bmp_key/ch_key) is
# provided by the user in the config flow (or the local app_keys.json file).
DEFAULT_PACKAGE = "and.mollycody.app01"
DEFAULT_APP_VERSION = "1.2.0"
KEY_FIELDS = ("app_key", "app_secret", "cert_sha256", "bmp_key", "ch_key")

# Regional API endpoints. The login answers with the right one for the account.
REGIONS = {
    "eu": "https://a1-eu.mollycody.tech",
    "us": "https://a1.tuyaus.com",
    "cn": "https://a1.tuyacn.com",
    "in": "https://a1.tuyain.com",
}

SIGN_KEYS = frozenset(
    {
        "a", "v", "lat", "lon", "lang", "deviceId", "appVersion", "ttid", "isH5",
        "h5Token", "os", "clientId", "postData", "time", "requestId", "et", "n4h5",
        "sid", "chKey", "sp",
    }
)
SESSION_ERRORS = frozenset({"USER_SESSION_INVALID", "USER_SESSION_LOSS", "SESSION_EXPIRED"})


class MollyCodyError(Exception):
    """API call failed."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class MollyCodyAuthError(MollyCodyError):
    """Wrong credentials or expired session."""


@dataclass(frozen=True)
class AppKeys:
    """Identity of the Molly&Cody app (same for every user)."""

    package: str
    app_key: str
    app_secret: str
    cert_sha256: str
    bmp_key: str
    ch_key: str
    app_version: str

    @classmethod
    def load(cls, path: Path = KEYS_FILE) -> AppKeys:
        data = json.loads(path.read_text())
        return cls(**{name: data[name] for name in cls.__dataclass_fields__})

    @classmethod
    def from_entry(cls, data: "Mapping[str, Any]") -> AppKeys:
        """Build from config-entry data (keys entered in the config flow).

        package/app_version fall back to the app defaults; the five signing
        fields are required. Falls back to the local app_keys.json when the
        entry does not carry the keys (older installs).
        """
        if not all(data.get(name) for name in KEY_FIELDS):
            return cls.load()
        return cls(
            package=data.get("package") or DEFAULT_PACKAGE,
            app_key=data["app_key"],
            app_secret=data["app_secret"],
            cert_sha256=data["cert_sha256"],
            bmp_key=data["bmp_key"],
            ch_key=data["ch_key"],
            app_version=data.get("app_version") or DEFAULT_APP_VERSION,
        )

    @property
    def sign_key(self) -> str:
        return "_".join((self.package, self.cert_sha256, self.bmp_key, self.app_secret))


@dataclass
class Session:
    """User session returned by the login."""

    sid: str
    ecode: str | None
    host: str

    def as_dict(self) -> dict[str, Any]:
        return {"sid": self.sid, "ecode": self.ecode, "host": self.host}


def password_hash(password: str) -> str:
    """MD5 hex of the password: what the app encrypts and sends (never stored in clear)."""
    return hashlib.md5(password.encode()).hexdigest()


def _swap_md5(data: str) -> str:
    digest = hashlib.md5(data.encode()).hexdigest()
    return digest[8:16] + digest[0:8] + digest[24:32] + digest[16:24]


def sign_params(sign_key: str, params: dict[str, str]) -> str:
    """Request signature."""
    items = [
        f"{key}={_swap_md5(value) if key == 'postData' else value}"
        for key, value in sorted(params.items())
        if key in SIGN_KEYS and value not in (None, "")
    ]
    return hmac.new(sign_key.encode(), "||".join(items).encode(), hashlib.sha256).hexdigest()


def aes_key(sign_key: str, request_id: str, ecode: str | None) -> bytes:
    """Per-request AES key."""
    msg = sign_key + (f"_{ecode}" if ecode else "")
    return hmac.new(request_id.encode(), msg.encode(), hashlib.sha256).hexdigest()[:16].encode()


def encrypt(key: bytes, plain: str) -> str:
    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plain.encode(), None)).decode()


def decrypt(key: bytes, data: str) -> str:
    raw = base64.b64decode(data)
    plain = AESGCM(key).decrypt(raw[:12], raw[12:], None)
    if plain[:2] == b"\x1f\x8b":
        plain = gzip.decompress(plain)
    return plain.decode()


def rsa_password(pw_hash: str, modulus: str, exponent: str) -> str:
    """Encrypt the password hash with the one-time RSA key of the login token."""
    public_key = rsa.RSAPublicNumbers(int(exponent), int(modulus)).public_key()
    return public_key.encrypt(pw_hash.encode(), padding.PKCS1v15()).hex()


# --------------------------------------------------------------------- media (motion snapshots)
# The feeder stores motion snapshots (DP 212) as AES-encrypted objects in a
# Tuya-hosted S3-compatible bucket. ``thing.m.ipc.storage.read.authority.get``
# returns short-lived S3 STS credentials; the object is a standard SigV4
# pre-signed GET. The downloaded bytes have a 64-byte header (version, IV) and
# the rest is AES-128-CBC with the 16-char key from the DP 212 payload (used
# verbatim as its 16 ASCII bytes). Verified against the live device.
MEDIA_HEADER_LEN = 64
_S3_REGION = "us-east-1"  # the Tuya gateway accepts this scope; its own "region" is not a valid AWS one


def _aws_quote(value: str, safe: str = "") -> str:
    return urllib.parse.quote(value, safe=safe)


def s3_presigned_get(
    cred: dict[str, Any], bucket: str, object_path: str, *, expires: int = 600
) -> str:
    """Build a standard AWS SigV4 pre-signed GET URL from STS credentials."""
    ak, sk, token = cred["ak"], cred["sk"], cred["token"]
    host = f"{bucket}.{cred['endpoint']}"
    key = object_path.lstrip("/")
    canonical_uri = "/" + "/".join(_aws_quote(seg) for seg in key.split("/"))
    amz_date = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    datestamp = amz_date[:8]
    scope = f"{datestamp}/{_S3_REGION}/s3/aws4_request"
    query = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{ak}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-Security-Token": token,
        "X-Amz-SignedHeaders": "host",
    }
    canonical_qs = "&".join(f"{_aws_quote(k)}={_aws_quote(v)}" for k, v in sorted(query.items()))
    canonical_request = "\n".join(
        ["GET", canonical_uri, canonical_qs, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"]
    )
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ]
    )

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    k_date = _sign(f"AWS4{sk}".encode(), datestamp)
    k_region = _sign(k_date, _S3_REGION)
    k_service = _sign(k_region, "s3")
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={signature}"


def _looks_like_image(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"


def _cbc_unpad(key: bytes, iv: bytes, body: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plain = decryptor.update(body) + decryptor.finalize()
    if plain and 1 <= plain[-1] <= 16:  # strip PKCS#7 padding
        plain = plain[: -plain[-1]]
    return plain


def _cbc_chunked(key: bytes, iv: bytes, body: bytes) -> bytes:
    """Alternate container: repeated [uint32-LE length][ciphertext], each padded."""
    out = bytearray()
    i = 0
    while i + 4 <= len(body):
        length = int.from_bytes(body[i : i + 4], "little")
        i += 4
        chunk = body[i : i + length]
        i += length
        if not chunk:
            break
        out += _cbc_unpad(key, iv, chunk)
    return bytes(out)


def decrypt_media(blob: bytes, aes_key_hex: str) -> bytes:
    """Decrypt a downloaded motion-snapshot object into raw JPEG bytes."""
    if len(blob) <= MEDIA_HEADER_LEN:
        raise MollyCodyError("media object too small to decrypt")
    key = aes_key_hex.encode("ascii")  # 16 ASCII bytes = AES-128 key
    iv = blob[4:20]
    body = blob[MEDIA_HEADER_LEN:]
    try:
        continuous = _cbc_unpad(key, iv, body)
    except ValueError:
        continuous = b""
    if _looks_like_image(continuous):
        return continuous
    try:
        chunked = _cbc_chunked(key, iv, body)
    except ValueError:
        chunked = b""
    if _looks_like_image(chunked):
        return chunked
    return continuous or chunked


@dataclass
class MollyCodyApi:
    """Async client. ``session`` is the aiohttp session of Home Assistant."""

    http: aiohttp.ClientSession
    keys: AppKeys
    host: str = REGIONS["eu"]
    device_id: str = field(default_factory=lambda: hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:44])
    user: Session | None = None
    lang: str = "en_US"

    async def call(
        self,
        api: str,
        version: str = "1.0",
        post: dict[str, Any] | None = None,
        *,
        session: bool = True,
    ) -> Any:
        """Call ``api`` and return its decrypted ``result``."""
        use_session = session and self.user is not None
        if session and self.user is None:
            raise MollyCodyAuthError("not logged in")
        request_id = str(uuid.uuid4())
        ecode = self.user.ecode if use_session and self.user else None
        key = aes_key(self.keys.sign_key, request_id, ecode)
        params: dict[str, str] = {
            "a": api,
            "v": version,
            "clientId": self.keys.app_key,
            "deviceId": self.device_id,
            "appVersion": self.keys.app_version,
            "ttid": f"sdk_international@{self.keys.app_key}",
            "lang": self.lang,
            "os": "Android",
            "time": str(int(time.time())),
            "requestId": request_id,
            "et": "3",
            "chKey": self.keys.ch_key,
        }
        if use_session and self.user:
            params["sid"] = self.user.sid
        form = None
        if post is not None:
            params["postData"] = encrypt(key, json.dumps(post, separators=(",", ":")))
            form = {"postData": params["postData"]}
        params["sign"] = sign_params(self.keys.sign_key, params)
        query = {k: v for k, v in params.items() if k != "postData"}
        host = self.user.host if use_session and self.user else self.host
        async with self.http.post(
            f"{host}/api.json", params=query, data=form, timeout=aiohttp.ClientTimeout(total=20)
        ) as resp:
            resp.raise_for_status()
            body = await resp.json(content_type=None)
        if isinstance(body.get("result"), str) and "sign" in body:
            expected = hashlib.md5(
                f"result={body['result']}||t={body['t']}||{key.decode()}".encode()
            ).hexdigest()
            if expected.lower() != str(body["sign"]).lower():
                raise MollyCodyError(f"{api}: invalid response signature")
            body = json.loads(decrypt(key, body["result"]))
        if not body.get("success"):
            code = body.get("errorCode")
            message = f"{api}: {code} {body.get('errorMsg')}"
            if code in SESSION_ERRORS:
                raise MollyCodyAuthError(message, code)
            raise MollyCodyError(message, code)
        return body.get("result")

    # ------------------------------------------------------------------ account
    async def login(self, email: str, pw_hash: str, country_code: str) -> Session:
        """Log in with the Molly&Cody account e-mail and password hash."""
        token = await self.call(
            "smartlife.m.user.username.token.get",
            "2.0",
            {"countryCode": country_code, "isUid": False, "username": email},
            session=False,
        )
        try:
            user = await self.call(
                "smartlife.m.user.email.password.login",
                "3.0",
                {
                    "countryCode": country_code,
                    "email": email,
                    "passwd": rsa_password(pw_hash, token["publicKey"], token["exponent"]),
                    "options": '{"group": 1}',
                    "token": token["token"],
                    "ifencrypt": 1,
                },
                session=False,
            )
        except MollyCodyError as err:
            raise MollyCodyAuthError(str(err), err.code) from err
        host = ((user.get("domain") or {}).get("mobileApiUrl") or self.host).rstrip("/")
        self.user = Session(sid=user["sid"], ecode=user.get("ecode"), host=host)
        return self.user

    async def homes(self) -> list[dict[str, Any]]:
        return await self.call("m.life.home.space.list", "1.0") or []

    async def devices(self, gid: int) -> list[dict[str, Any]]:
        return await self.call("m.life.my.group.device.list", "2.2", {"gid": gid}) or []

    async def all_devices(self) -> list[dict[str, Any]]:
        """Devices of every home of the account."""
        result: list[dict[str, Any]] = []
        for home in await self.homes():
            result.extend(await self.devices(home["gid"]))
        return result

    async def publish_dps(self, dev_id: str, dps: dict[str, Any]) -> Any:
        """Send datapoints through the cloud (used when the LAN link is down)."""
        return await self.call(
            "smartlife.m.device.dp.publish",
            "1.0",
            {"devId": dev_id, "gwId": dev_id, "dps": json.dumps(dps, separators=(",", ":"))},
        )

    # -------------------------------------------------------------------- media
    async def storage_credentials(self, dev_id: str, gid: Any) -> dict[str, Any]:
        """Short-lived S3 STS credentials for the device's media storage."""
        cred = await self.call(
            "thing.m.ipc.storage.read.authority.get", "1.0", {"devId": dev_id, "gid": str(gid)}
        )
        if not isinstance(cred, dict) or not cred.get("ak"):
            raise MollyCodyError("storage credentials unavailable")
        return cred

    async def fetch_media(
        self, dev_id: str, gid: Any, bucket: str, object_path: str, aes_key_hex: str
    ) -> bytes:
        """Download and decrypt an encrypted media object (e.g. a motion JPEG)."""
        cred = await self.storage_credentials(dev_id, gid)
        url = s3_presigned_get(cred, bucket, object_path)
        async with self.http.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            resp.raise_for_status()
            blob = await resp.read()
        return decrypt_media(blob, aes_key_hex)
