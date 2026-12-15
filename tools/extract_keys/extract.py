#!/usr/bin/env python3
"""Extract the Molly&Cody app identity needed by the account source.

Run it when a Molly&Cody app update changes the keys and the integration
starts failing to sign requests. It drives a rooted Android emulator with
the app installed, hooks the app with Frida, and writes a new
``custom_components/mollycody_feeder/app_keys.json``.

It does NOT patch or repackage the app, and talks to no Molly&Cody server:
it only reads values the running app computes for itself.

Prerequisites (see README.md for the one-command setup):
  * an Android emulator running, rooted (``adb root``), with the app installed
  * ``frida-server`` running on the emulator
  * ``pip install frida-tools`` on this machine

Usage:
  python tools/extract_keys/extract.py            # auto, writes app_keys.json
  python tools/extract_keys/extract.py --print    # just print, do not write
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
from pathlib import Path
import subprocess
import sys
import time

PACKAGE = "and.mollycody.app01"
KEYS_FILE = Path(__file__).resolve().parents[2] / "custom_components" / "mollycody_feeder" / "app_keys.json"
HOOKS = Path(__file__).with_name("hooks.js")


def _adb(*args: str) -> str:
    return subprocess.run(["adb", *args], capture_output=True, text=True, check=False).stdout.strip()


def app_version() -> str:
    for line in _adb("shell", "dumpsys", "package", PACKAGE).splitlines():
        line = line.strip()
        if line.startswith("versionName="):
            return line.split("=", 1)[1]
    return "unknown"


def collect(timeout: float = 90.0) -> dict:
    """Start the app under Frida and gather the identity values."""
    import frida

    device = frida.get_usb_device(timeout=10)
    found: dict = {}
    sign_samples: list[tuple[str, str]] = []

    def on_message(message, _data):
        if message.get("type") != "send":
            return
        payload = message["payload"]
        kind, data = payload.get("kind"), payload.get("data")
        if kind == "init" and data.get("app_secret"):
            found["app_secret"] = data["app_secret"]
            found["app_key"] = data.get("app_key") or found.get("app_key")
        elif kind == "chkey":
            found["app_key"] = data["app_key"]
            found["ch_key"] = data["ch_key"]
        elif kind == "sign" and len(sign_samples) < 8:
            sign_samples.append((data["input"], data["output"]))
        elif kind == "hook_error":
            print(f"  ! hook error: {data}", file=sys.stderr)

    print(f"Starting {PACKAGE} under Frida ...", file=sys.stderr)
    pid = device.spawn([PACKAGE])
    session = device.attach(pid)
    script = session.create_script(HOOKS.read_text())
    script.on("message", on_message)
    script.load()
    device.resume(pid)

    deadline = time.monotonic() + timeout
    print("Waiting for the app to sign its first requests (log in in the app if it asks) ...", file=sys.stderr)
    while time.monotonic() < deadline:
        if found.get("app_secret") and found.get("ch_key") and sign_samples:
            break
        time.sleep(1)
    else:
        raise SystemExit("timeout: the app did not reach the sign stage (did it start?)")

    # Recover the full sign key from memory, then verify it against a real signature.
    secret = found["app_secret"]
    candidates = [
        key[: key.index(secret) + len(secret)]
        for key in script.exports_sync.find_sign_keys(f"{PACKAGE}_")
        if secret in key
    ]
    sign_key = _pick_sign_key(candidates, sign_samples)
    session.detach()

    package, cert_sha256, bmp_key, _secret = sign_key.split("_", 3)
    found.update(package=package, cert_sha256=cert_sha256, bmp_key=bmp_key)
    return found


def _pick_sign_key(candidates: list[str], samples: list[tuple[str, str]]) -> str:
    """Return the candidate whose HMAC-SHA256 reproduces a captured signature."""
    for key in sorted(candidates, key=len):
        if key.count("_") < 3:
            continue
        for sign_input, sign_output in samples:
            message = bytes.fromhex(sign_input)
            if hmac.new(key.encode(), message, hashlib.sha256).hexdigest() == sign_output:
                return key
    raise SystemExit(
        f"could not verify a sign key among {len(candidates)} candidates; "
        "the app internals may have changed (see README.md)"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print", action="store_true", dest="print_only", help="print, do not write app_keys.json")
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()

    if "device" not in _adb("get-state"):
        raise SystemExit("no adb device: start the emulator first (see README.md)")

    found = collect(args.timeout)
    keys = {
        "package": found["package"],
        "app_version": app_version(),
        "app_key": found["app_key"],
        "app_secret": found["app_secret"],
        "cert_sha256": found["cert_sha256"],
        "bmp_key": found["bmp_key"],
        "ch_key": found["ch_key"],
        "_source": f"Extracted from the Molly&Cody Android app {app_version()} with tools/extract_keys",
    }
    text = json.dumps(keys, indent=2) + "\n"
    if args.print_only:
        print(text)
        return
    KEYS_FILE.write_text(text)
    print(f"\nVerified and written: {KEYS_FILE.relative_to(Path.cwd()) if KEYS_FILE.is_relative_to(Path.cwd()) else KEYS_FILE}")
    print("Commit the file to publish the refreshed keys.")


if __name__ == "__main__":
    main()
