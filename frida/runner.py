"""Spawn the Molly&Cody app and inject hooks.js into EVERY app process
(main + ':monitor' etc.) using Frida spawn gating. Writes JSON lines.

Usage: .venv16/bin/python frida/runner.py captures/<name>.jsonl
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import frida

PKG = "and.mollycody.app01"
HERE = Path(__file__).resolve().parent
SCRIPT = (HERE / "hooks.js").read_text()

out_path = Path(sys.argv[1] if len(sys.argv) > 1 else "captures/session.jsonl")
out = out_path.open("a", buffering=1)
lock = threading.Lock()
sessions = []
device = frida.get_usb_device(timeout=10)


def write(process: str, text: str) -> None:
    for line in text.splitlines():
        try:
            obj = json.loads(line)
            obj["proc"] = process
            line = json.dumps(obj, ensure_ascii=False)
        except ValueError:
            line = json.dumps({"kind": "console", "proc": process, "text": line}, ensure_ascii=False)
        with lock:
            out.write(line + "\n")


def instrument(pid: int, name: str) -> None:
    session = device.attach(pid)
    script = session.create_script(SCRIPT)
    script.set_log_handler(lambda level, text, n=name: write(n, text))
    script.on("message", lambda msg, data, n=name: write(n, json.dumps({"kind": "message", "data": msg})))
    script.load()
    sessions.append((session, script))
    write(name, json.dumps({"kind": "attached", "data": {"pid": pid}}))


def on_spawn(spawn) -> None:
    try:
        if spawn.identifier and spawn.identifier.startswith(PKG):
            instrument(spawn.pid, spawn.identifier)
    except Exception as err:  # noqa: BLE001
        write(spawn.identifier or "?", json.dumps({"kind": "attach_error", "data": str(err)}))
    finally:
        device.resume(spawn.pid)


device.on("spawn-added", lambda s: threading.Thread(target=on_spawn, args=(s,), daemon=True).start())
device.enable_spawn_gating()
for pending in device.enumerate_pending_spawn():
    on_spawn(pending)

pid = device.spawn([PKG])
instrument(pid, PKG)
device.resume(pid)
print(f"Running; capturing to {out_path} (Ctrl+C to stop)", flush=True)
try:
    threading.Event().wait()
except KeyboardInterrupt:
    pass
finally:
    device.disable_spawn_gating()
