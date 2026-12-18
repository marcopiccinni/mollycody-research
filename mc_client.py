"""Minimal client for the Molly&Cody (Tuya/Thing white-label) mobile API.

Secrets (app key/secret, cert hash, bmp key, chKey) are read from secrets.env,
never hard-coded. Protocol (verified against captures):

  sign_key   = "<pkg>_<certSHA256 AA:BB:..>_<bmpKey>_<appSecret>"
  sign       = HMAC-SHA256(sign_key, "k=v||k=v..." over whitelisted, non-empty,
               sorted params; postData replaced by swapped-MD5 of the
               *encrypted* postData string)
  enc_key    = HMAC-SHA256(key=requestId, msg=sign_key[+"_"+ecode]).hex()[:16]
  postData   = base64(nonce12 || AES-128-GCM(enc_key, json))      (et=3)
  response   = {"result": base64(nonce12||GCM), "t":..., "sign": md5hex(
               "result=<b64>||t=<t>||<enc_key>")}, plaintext maybe gzipped.
ecode is only used for session-bound requests (after login).
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import os
import time
import uuid
from pathlib import Path

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PKG = "and.mollycody.app01"
APP_VERSION = "1.2.0"
DEFAULT_HOST = "https://a1-eu.mollycody.tech"
SIGN_KEYS = {
    "a", "v", "lat", "lon", "lang", "deviceId", "appVersion", "ttid", "isH5",
    "h5Token", "os", "clientId", "postData", "time", "requestId", "et", "n4h5",
    "sid", "chKey", "sp",
}


def load_env(path: Path) -> dict[str, str]:
    env = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def _swap_md5(data: str) -> str:
    h = hashlib.md5(data.encode()).hexdigest()
    return h[8:16] + h[0:8] + h[24:32] + h[16:24]


class MollyCodyError(Exception):
    pass


class MollyCodyClient:
    def __init__(self, env: dict[str, str], host: str = DEFAULT_HOST, device_id: str | None = None):
        self.client_id = env["MC_APP_KEY"]
        self.ch_key = env["MC_CHKEY"]
        self.sign_key = "_".join([PKG, env["MC_CERT_SHA256"], env["MC_BMP_KEY"], env["MC_APP_SECRET"]])
        self.host = host.rstrip("/")
        self.device_id = device_id or hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:44]
        self.sid: str | None = None
        self.ecode: str | None = None
        self.http = requests.Session()
        self.http.headers["User-Agent"] = "Thing-UA=APP/Android/1.2.0/SDK/null"

    # --- crypto -----------------------------------------------------------
    def enc_key(self, request_id: str, session: bool) -> bytes:
        msg = self.sign_key + (f"_{self.ecode}" if session and self.ecode else "")
        return hmac.new(request_id.encode(), msg.encode(), hashlib.sha256).hexdigest()[:16].encode()

    def sign(self, params: dict[str, str], extra_keys: tuple[str, ...] = ()) -> str:
        allow = SIGN_KEYS | set(extra_keys)
        items = []
        for k in sorted(params):
            v = params[k]
            if k not in allow or v in (None, ""):
                continue
            items.append(f"{k}={_swap_md5(v) if k == 'postData' else v}")
        return hmac.new(self.sign_key.encode(), "||".join(items).encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def encrypt(key: bytes, plain: str) -> str:
        nonce = os.urandom(12)
        return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plain.encode(), None)).decode()

    @staticmethod
    def decrypt(key: bytes, b64: str) -> str:
        raw = base64.b64decode(b64)
        plain = AESGCM(key).decrypt(raw[:12], raw[12:], None)
        if plain[:2] == b"\x1f\x8b":
            plain = gzip.decompress(plain)
        return plain.decode()

    # --- request ----------------------------------------------------------
    def call(self, api: str, version: str = "1.0", post: dict | None = None, session: bool | None = None,
             extra: dict | None = None, sign_extra: bool = True):
        session = bool(self.sid) if session is None else session
        request_id = str(uuid.uuid4())
        key = self.enc_key(request_id, session)
        params = {
            "a": api, "v": version, "clientId": self.client_id, "deviceId": self.device_id,
            "appVersion": APP_VERSION, "ttid": f"sdk_international@{self.client_id}", "lang": "en_US",
            "os": "Android", "time": str(int(time.time())), "requestId": request_id, "et": "3",
            "chKey": self.ch_key,
        }
        if session and self.sid:
            params["sid"] = self.sid
        if extra:
            params.update({k: str(v) for k, v in extra.items()})
        data = None
        if post is not None:
            enc = self.encrypt(key, json.dumps(post, separators=(",", ":")))
            params["postData"] = enc
            data = {"postData": enc}
        extra_keys = tuple(extra) if (extra and sign_extra) else ()
        params["sign"] = self.sign(params, extra_keys)
        query = {k: v for k, v in params.items() if k != "postData"}
        resp = self.http.post(f"{self.host}/api.json", params=query, data=data, timeout=20)
        resp.raise_for_status()
        body = resp.json()
        if "result" in body and isinstance(body["result"], str) and "sign" in body:
            expect = hashlib.md5(f"result={body['result']}||t={body['t']}||{key.decode()}".encode()).hexdigest()
            if expect.lower() != body["sign"].lower():
                raise MollyCodyError(f"response signature mismatch for {api}")
            body = json.loads(self.decrypt(key, body["result"]))
        if not body.get("success"):
            raise MollyCodyError(f"{api}: {body.get('errorCode')} {body.get('errorMsg')}")
        return body.get("result")


    # --- account ----------------------------------------------------------
    @staticmethod
    def _rsa_passwd(password: str, modulus: str, exponent: str) -> str:
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        pub = rsa.RSAPublicNumbers(int(exponent), int(modulus)).public_key()
        md5hex = hashlib.md5(password.encode()).hexdigest()
        return pub.encrypt(md5hex.encode(), padding.PKCS1v15()).hex()

    def login_email(self, email: str, password: str, country_code: str = "39") -> dict:
        tok = self.call("smartlife.m.user.username.token.get", "2.0",
                        {"countryCode": country_code, "isUid": False, "username": email}, session=False)
        user = self.call("smartlife.m.user.email.password.login", "3.0", {
            "countryCode": country_code, "email": email,
            "passwd": self._rsa_passwd(password, tok["publicKey"], tok["exponent"]),
            "options": "{\"group\": 1}", "token": tok["token"], "ifencrypt": 1,
        }, session=False)
        self.set_session(user)
        return user

    def set_session(self, user: dict) -> None:
        self.sid = user["sid"]
        self.ecode = user.get("ecode")
        api = (user.get("domain") or {}).get("mobileApiUrl")
        if api:
            self.host = api.rstrip("/")

    def homes(self) -> list[dict]:
        return self.call("m.life.home.space.list", "1.0")

    def devices(self, gid: int) -> list[dict]:
        return self.call("m.life.my.group.device.list", "2.2", {"gid": gid})

    def first_device(self) -> dict:
        for h in self.homes():
            devs = self.devices(h["gid"])
            if devs:
                return devs[0]
        raise MollyCodyError("nessun dispositivo nell'account")

    def publish_dps(self, dev_id: str, dps: dict) -> dict:
        """Write datapoints to the device (e.g. {"201": 1} to feed)."""
        return self.call("smartlife.m.device.dp.publish", "1.0", {
            "devId": dev_id, "gwId": dev_id,
            "dps": json.dumps(dps, separators=(",", ":")),
        })


SESSION_FILE = "session.json"  # gitignored; holds sid/ecode/host of the test account


def _main() -> None:
    import argparse
    import getpass

    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="Molly&Cody API research client")
    ap.add_argument("cmd", choices=["selftest", "login", "devices", "status", "feed",
                                    "getplan", "setplan", "schema", "watch", "camera"])
    ap.add_argument("--email")
    ap.add_argument("--country", default="39")
    ap.add_argument("--portions", type=int, default=1, help="porzioni per il comando feed")
    ap.add_argument("--plan", default="", help="setplan: 'HH:MM=porzioni,HH:MM=porzioni' (vuoto = cancella)")
    ap.add_argument("--seconds", type=int, default=240, help="watch: durata osservazione")
    ap.add_argument("--interval", type=float, default=4.0, help="watch: intervallo polling")
    args = ap.parse_args()
    c = MollyCodyClient(load_env(here / "secrets.env"))
    sess_path = here / SESSION_FILE

    if args.cmd == "selftest":
        print("time.get ->", c.call("smartlife.p.time.get", "1.0", session=False))
        print("version.upgrade (postData) ->", c.call("smartlife.m.app.version.upgrade", "4.0", {
            "attachment": "{\"countryPhonePrefix\":\"\"}", "clientType": "android", "newType": "1",
            "region": "international", "version": APP_VERSION}, session=False))
        print("country list ->", len(c.call("smartlife.m.country.list.international", "1.0", session=False)), "countries")
        return

    if args.cmd == "login":
        email = args.email or input("Email: ")
        user = c.login_email(email, getpass.getpass("Password (non viene mostrata): "), args.country)
        sess_path.write_text(json.dumps({"sid": c.sid, "ecode": c.ecode, "host": c.host,
                                         "device_id": c.device_id}))
        sess_path.chmod(0o600)
        print(f"Login OK (host {c.host}); sessione salvata in {SESSION_FILE}")
        user = None  # noqa: F841 - do not print personal data

    if args.cmd in ("login", "devices", "status", "feed", "getplan", "setplan", "schema", "watch", "camera"):
        if c.sid is None:
            s = json.loads(sess_path.read_text())
            c = MollyCodyClient(load_env(here / "secrets.env"), host=s["host"], device_id=s["device_id"])
            c.sid, c.ecode = s["sid"], s["ecode"]

    if args.cmd in ("login", "devices"):
        for h in c.homes():
            devs = c.devices(h["gid"])
            print(f"Casa gid={h['gid']}: {len(devs)} dispositivi")
            for d in devs:
                print(f"  - {d.get('name')} | productId={d.get('productId')} | online={d.get('isOnline')} "
                      f"| dps={json.dumps(d.get('dps'))[:200]}")

    if args.cmd == "status":
        d = c.first_device()
        dpi = d.get("dataPointInfo") or {}
        print(f"device: {d.get('name')} | devId={d.get('devId')} | cloudOnline={d.get('cloudOnline')}")
        print("dps:", json.dumps(dpi.get("dps"), ensure_ascii=False))
        print("dpsTime:", json.dumps(dpi.get("dpsTime"), ensure_ascii=False))

    if args.cmd == "feed":
        d = c.first_device()
        dps = (d.get("dataPointInfo") or {}).get("dps") or {}
        print(f"device: {d.get('name')} | devId={d.get('devId')} | cloudOnline={d.get('cloudOnline')}")
        print(f"206 (report) prima: {dps.get('206')} | 201 prima: {dps.get('201')}")
        res = c.publish_dps(d["devId"], {"201": args.portions})
        print(f"publish 201={args.portions} -> {json.dumps(res, ensure_ascii=False)}")

    if args.cmd == "schema":
        d = c.first_device()
        print(f"device: {d.get('name')} | devId={d.get('devId')} | productId={d.get('productId')}")
        print("chiavi device:", sorted(d.keys()))
        for k in ("schema", "schemaExt", "dpName", "dpCodes", "dpCodeControl", "productVer",
                  "capability", "dataPointInfo", "devAttribute"):
            if k in d:
                print(f"  device[{k}] =", json.dumps(d.get(k), ensure_ascii=False)[:800])
        pid = d.get("productId")
        did = d["devId"]
        candidates = [
            ("tuya.m.device.ref.info.get", "2.0", {"devId": did}),
            ("tuya.m.device.ref.info.get", "4.0", {"devId": did}),
            ("tuya.m.device.ref.info.get", "1.0", {"devId": did, "productId": pid}),
            ("tuya.m.device.ref.product.get", "1.0", {"productId": pid}),
            ("tuya.m.product.ref.schema.get", "1.0", {"productId": pid}),
            ("tuya.m.device.dp.ref.get", "1.0", {"devId": did}),
            ("tuya.m.device.dp.spec", "1.0", {"devId": did}),
            ("tuya.m.common.device.dp.spec", "1.0", {"devId": did}),
            ("tuya.m.device.dp.get", "1.0", {"devId": did}),
            ("tuya.m.device.dp.state.get", "1.0", {"devId": did}),
            ("tuya.m.product.ref.dp.query", "1.0", {"productId": pid}),
            ("tuya.m.device.ref.schema.get", "1.0", {"devId": did}),
        ]
        for api, ver, post in candidates:
            try:
                res = c.call(api, ver, post)
                print(f"OK  {api} ->", json.dumps(res, ensure_ascii=False)[:1200])
            except Exception as e:  # noqa: BLE001 - research probe
                print(f"ERR {api} -> {e}")

    if args.cmd == "camera":
        d = c.first_device()
        did = d["devId"]
        print(f"device: {d.get('name')} | devId={did} | productId={d.get('productId')}")
        # (api, version, post, extra, sign_extra)
        probes = [
            ("m.ipc.v4.rtc.config.get", "1.0", {"devId": did}, {"bizDM": "ipc"}, True),
            ("m.ipc.v4.rtc.config.get", "1.0", {"devId": did}, {"bizDM": "ipc"}, False),
            ("thing.m.rtc.session.init", "1.0", {"devId": did}, {"bizDM": "ipc"}, True),
            ("thing.m.rtc.session.init", "1.0", {"devId": did}, {"bizDM": "ipc"}, False),
            ("thing.m.ipc.device.ability.get", "1.0", {"devId": did}, {"bizDM": "ipc"}, True),
            ("thing.m.p2p.main.pre.link.get", "1.0", {"devId": did}, {"bizDM": "ipc"}, True),
        ]
        for api, ver, post, extra, se in probes:
            tag = f"{api}@{ver} bizDM={'signed' if se else 'query'}"
            try:
                res = c.call(api, ver, post, extra=extra, sign_extra=se)
                print(f"OK  {tag} ->", json.dumps(res, ensure_ascii=False)[:2000])
            except Exception as e:  # noqa: BLE001 - research probe
                print(f"ERR {tag} -> {e}")
        return

    if args.cmd == "watch":
        import time as _t
        d = c.first_device()
        did = d["devId"]

        def _getdps():
            last = None
            for _ in range(5):
                try:
                    return c.call("tuya.m.device.dp.get", "1.0", {"devId": did})
                except Exception as e:  # noqa: BLE001 - research probe
                    last = e
                    _t.sleep(2)
            raise last

        prev = _getdps()
        print(_t.strftime("%H:%M:%S"), "base:", json.dumps(prev, ensure_ascii=False), flush=True)
        end = _t.time() + args.seconds
        while _t.time() < end:
            _t.sleep(args.interval)
            try:
                cur = _getdps()
            except Exception as e:  # noqa: BLE001
                print(_t.strftime("%H:%M:%S"), "ERR", e, flush=True)
                continue
            changes = {k: [prev.get(k), v] for k, v in cur.items() if prev.get(k) != v}
            for k in prev:
                if k not in cur:
                    changes[k] = [prev.get(k), None]
            if changes:
                print(_t.strftime("%H:%M:%S"), "CAMBIO:", json.dumps(changes, ensure_ascii=False), flush=True)
                prev = cur
        print(_t.strftime("%H:%M:%S"), "fine watch", flush=True)

    if args.cmd in ("getplan", "setplan"):
        import sys as _sys
        _sys.path.insert(0, str(here / "custom_components" / "mollycody_feeder"))
        import meal_plan as mp  # type: ignore
        d = c.first_device()
        cur = (d.get("dataPointInfo") or {}).get("dps", {}).get("207")
        print(f"device: {d.get('name')} | devId={d.get('devId')} | 207 attuale: {cur!r}")
        if args.cmd == "setplan":
            meals = []
            for item in args.plan.split(","):
                item = item.strip()
                if not item:
                    continue
                hhmm, _, port = item.partition("=")
                hh, mm = hhmm.split(":")
                meals.append(mp.Meal(days=mp.EVERY_DAY, hour=int(hh), minute=int(mm),
                                     portions=int(port or 1), enabled=True))
            encoded = mp.encode(meals)
            print(f"scrivo 207 = {encoded!r}  ({len(meals)} pasti)")
            print("publish ->", json.dumps(c.publish_dps(d["devId"], {"207": encoded}), ensure_ascii=False))
        else:
            dec = mp.decode(cur)
            if dec is None:
                print("decode: valore non riconosciuto come meal plan")
            else:
                for m in dec:
                    print("  decode ->", json.dumps(m.as_dict(), ensure_ascii=False))


if __name__ == "__main__":
    _main()
