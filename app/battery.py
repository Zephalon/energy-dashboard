"""Live values of the battery: Modbus in the home network first, the SAX cloud only fills the gaps.

PV, grid and battery power always come from the same source: the cloud lags behind Modbus, and in changing sun a sum
of both can be off by thousands of watts. Without PV over Modbus all three are those of the last cloud report.

  updated          time of the Modbus reading (UTC), missing while the battery does not answer
  cloud_updated    last report of the battery to the cloud (UTC), missing if the cloud is not used
  sources          {"modbus": [...], "cloud": [...]}, which value came from where
  pv_power         as measured, without PV_CORRECTION_FACTOR
  house_power      PV + grid + battery, too low while plants run that the battery does not measure
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import requests

from .db import utcnow
from .settings import Settings
from .sources import sax
from .sources.sax_modbus import Battery, ModbusError

log = logging.getLogger(__name__)

POWERS = ("pv_power", "grid_power", "battery_power")
CLOUD_PAUSE_COMPLETE = 3600  # seconds between two requests once Modbus delivers PV, only cycles are left then
CLOUD_MAX_AGE = 5  # in intervals, counted from the report of the battery, older cloud values are dropped


class BatteryFeed:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._modbus = Battery(settings.sax_modbus_host, settings.sax_modbus_port, settings.sax_modbus_extended)
        self._cloud = Cloud(settings) if "sax" in settings.sources else None
        self._reachable = True

    def read(self) -> dict:
        """Blocking. Raises an error only if neither source has values."""
        try:
            local, error = {**self._modbus.read(), "updated": utcnow()}, None
        except (OSError, ModbusError) as exc:
            local, error = {}, exc
        if error and self._reachable:
            log.warning("Akku per Modbus nicht erreichbar: %s", error)
        self._reachable = error is None
        cloud = self._cloud.read(complete="pv_power" in local) if self._cloud else {}
        if not local and not cloud:
            raise error
        return combine(local, cloud)


class Cloud:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._pause = settings.sax_live_minutes * 60
        self._session: requests.Session | None = None
        self._values: dict = {}
        self._reported_at = self._tried_at = float("-inf")

    def read(self, complete: bool) -> dict:
        """The last values, renewed when due. complete: Modbus already delivers everything that changes quickly."""
        now, pause = time.monotonic(), max(self._pause, CLOUD_PAUSE_COMPLETE) if complete else self._pause
        if now - self._tried_at >= pause:
            self._tried_at = now
            try:
                self._values = self._request()
                self._reported_at = now - _age(self._values["cloud_updated"])
            except (requests.RequestException, sax.SaxError, ValueError) as exc:
                log.warning("SAX-Cloud nicht lesbar: %s", exc)
        return self._values if now - self._reported_at < CLOUD_MAX_AGE * pause else {}

    def _request(self) -> dict:
        if self._session:
            try:
                return sax.live(self._session, self._settings.sax_serial)
            except sax.SaxError:  # most likely the login has expired
                self._session = None
        self._session = sax.connect(self._settings)
        return sax.live(self._session, self._settings.sax_serial)


def _age(timestamp: str) -> float:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(timestamp)).total_seconds()


def _without(values: dict, names: tuple[str, ...]) -> dict:
    return {name: value for name, value in values.items() if name not in names}


def combine(local: dict, cloud: dict) -> dict:
    if local and "pv_power" not in local:
        if all(name in cloud for name in POWERS):
            local = _without(local, POWERS)
        else:  # an unknown consumption is better than a wrong one
            cloud = _without(cloud, POWERS)
    values = {**cloud, **local}
    if all(values.get(name) is not None for name in POWERS):
        values["house_power"] = max(0, sum(values[name] for name in POWERS))
    values["sources"] = {
        "modbus": sorted(local.keys() - {"updated"}),
        "cloud": sorted(cloud.keys() - local.keys() - {"cloud_updated"}),
    }
    return values
