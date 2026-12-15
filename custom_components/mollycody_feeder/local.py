"""Local (LAN) connection to the feeder using tinytuya, in a background thread."""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any

from .const import (
    FULL_STATUS_INTERVAL,
    HEARTBEAT_INTERVAL,
    LOCAL_VERSIONS,
    RECONNECT_DELAY,
    REDISCOVER_DELAY,
)
from .explorer import FeederExplorer

_LOGGER = logging.getLogger(__name__)

ERR_TIMEOUT = "902"
# Commands older than this are dropped (never feed long after the request).
COMMAND_TTL = 60.0


class LocalWorker(threading.Thread):
    """Keeps a persistent local connection and records every DP update."""

    def __init__(
        self,
        explorer: FeederExplorer,
        local_key: str,
        host: str | None,
    ) -> None:
        super().__init__(name=f"mollycody_feeder_{explorer.device_id}", daemon=True)
        self._explorer = explorer
        self._device_id = explorer.device_id
        self._local_key = local_key
        self._manual_host = host or None
        self._stop_event = threading.Event()
        self._commands: queue.Queue[tuple[int, Any, float]] = queue.Queue()
        self._device: Any = None

    # ------------------------------------------------------------------ public
    def stop(self) -> None:
        """Ask the thread to stop."""
        self._stop_event.set()
        device = self._device
        if device is not None:
            try:
                device.close()
            except Exception:  # noqa: BLE001
                pass

    def set_dp(self, dp: int, value: Any) -> None:
        """Queue a local DP write (processed by the worker thread)."""
        self._commands.put((dp, value, time.monotonic()))

    # ------------------------------------------------------------------ thread
    def run(self) -> None:
        try:
            import tinytuya  # noqa: PLC0415  (heavy import, keep it off the event loop)
        except Exception as err:  # noqa: BLE001
            self._explorer.set_local_state(connected=False, error=f"tinytuya non disponibile: {err}")
            return

        while not self._stop_event.is_set():
            self._explorer.local_attempts += 1
            try:
                self._session(tinytuya)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Local session error: %s", err, exc_info=True)
                self._explorer.set_local_state(connected=False, error=f"errore: {err}")
            finally:
                if self._device is not None:
                    try:
                        self._device.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self._device = None
            self._stop_event.wait(RECONNECT_DELAY)

    def _discover(self, tinytuya: Any) -> tuple[str | None, float | None]:
        if self._manual_host:
            return self._manual_host, None
        finder = getattr(tinytuya, "find_device", None)
        if finder is None:
            return None, None
        result = finder(dev_id=self._device_id) or {}
        ip = result.get("ip")
        version = result.get("version")
        try:
            version = float(version) if version else None
        except (TypeError, ValueError):
            version = None
        return ip, version

    def _session(self, tinytuya: Any) -> None:
        ip, version = self._discover(tinytuya)
        if not ip:
            self._explorer.set_local_state(
                connected=False,
                error=(
                    "feeder non trovato in rete locale (nessun broadcast UDP). "
                    "Se conosci l'IP del feeder, reinstalla l'integrazione indicandolo."
                ),
            )
            self._stop_event.wait(REDISCOVER_DELAY)
            return

        versions = (version,) if version else LOCAL_VERSIONS
        last_error = None
        for ver in versions:
            if self._stop_event.is_set():
                return
            device = tinytuya.Device(
                self._device_id,
                address=ip,
                local_key=self._local_key,
                version=ver,
                persist=True,
            )
            device.set_socketTimeout(5)
            status = device.status()
            if isinstance(status, dict) and "dps" in status:
                self._device = device
                self._explorer.set_local_state(connected=True, ip=ip, version=ver)
                self._explorer.record("local", status["dps"])
                break
            last_error = status.get("Error") if isinstance(status, dict) else str(status)
            try:
                device.close()
            except Exception:  # noqa: BLE001
                pass
        else:
            self._explorer.set_local_state(
                connected=False,
                ip=ip,
                error=f"il feeder risponde all'IP {ip} ma non accetta la connessione: {last_error}",
            )
            return

        self._loop(self._device)

    def _loop(self, device: Any) -> None:
        last_heartbeat = time.monotonic()
        last_full = time.monotonic()
        while not self._stop_event.is_set():
            self._drain_commands(device)

            data = device.receive()
            if isinstance(data, dict):
                if "dps" in data:
                    self._explorer.record("local", data["dps"])
                elif "Error" in data and str(data.get("Err")) != ERR_TIMEOUT:
                    self._explorer.set_local_state(
                        connected=False, error=f"connessione persa: {data.get('Error')}"
                    )
                    return

            now = time.monotonic()
            if now - last_heartbeat >= HEARTBEAT_INTERVAL:
                device.heartbeat(nowait=True)
                last_heartbeat = now
            if now - last_full >= FULL_STATUS_INTERVAL:
                device.status(nowait=True)
                last_full = now

    def _drain_commands(self, device: Any) -> None:
        while True:
            try:
                dp, value, queued_at = self._commands.get_nowait()
            except queue.Empty:
                return
            if time.monotonic() - queued_at > COMMAND_TTL:
                _LOGGER.warning("Dropping stale command DP %s = %r", dp, value)
                self._explorer.last_command = {
                    "type": "local",
                    "dp": dp,
                    "value": value,
                    "dropped": "scaduto (feeder non raggiungibile)",
                }
                continue
            _LOGGER.info("Local set DP %s = %r", dp, value)
            device.set_value(dp, value, nowait=True)
            self._explorer.last_command = {"type": "local", "dp": dp, "value": value}
