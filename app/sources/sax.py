"""SAX Power, inoffizielle API von webserver.sax-power.net (Port von fetch-energy.mjs)."""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Iterator

import requests

from ..db import Row, utcnow
from ..settings import Settings

BASE = "https://webserver.sax-power.net"
TIMEOUT = 30

# Werte in Wh/Tag. Positiv = Fluss ins Haus (Netzbezug, Akku entladen), negativ = aus dem Haus.
# m5/m5N so zugeordnet, weil sonst die Entladung über Monate die Ladung übersteigt.
FIELDS = {
    "m4": "pv",
    "m2": "grid_import",
    "m2N": "grid_export",
    "m5": "bat_discharge",
    "m5N": "bat_charge",
}


# Live values, in W and %. Battery and grid power: positive = into the house.
LIVE = {"SOC": "soc", "battery_power": "battery_power", "grid_power": "grid_power", "PV_power": "pv_power"}
OFFLINE_SECONDS = 600  # the SAX portal hides the live values from then on, too
STATUS = {1: "Aus", 2: "Ein", 3: "Verbunden", 4: "Standby"}
ERRORS = {
    "data_hw": "Hardwarefehler",
    "data_bat": "Akkufehler",
    "data_relay": "Relaisfehler",
    "data_sm1": "Keine Verbindung zum Smartmeter",
    "data_sm2": "Smartmeter falsch angeschlossen",
    **{f"data_{key}": f"Meldung {key}" for key in ("i", "i1", "i2", "m", "u")},  # not documented
}


class SaxError(RuntimeError):
    pass


def status_text(code: int | None) -> str:
    return STATUS.get(code, f"Unbekannt ({code})")


def fetch(settings: Settings, start: date, end: date) -> list[Row]:
    """Fetches whole months covering [start, end], skipping days after end."""
    session = connect(settings)
    rows: list[Row] = []
    for i, month in enumerate(_months(start, end)):
        if i:
            time.sleep(1)
        rows += _month_rows(session, settings.sax_serial, month, end)
    return rows


def connect(settings: Settings) -> requests.Session:
    session = requests.Session()
    session.headers["Authorization"] = f"Bearer {_login(session, settings)}"
    return session


def live(session: requests.Session, serial: str) -> dict:
    """Current values of the battery, without the readings if it has lost its connection to the cloud.

    cloud_updated is the time of the last report of the battery, not of this request.
    """
    resp = session.get(f"{BASE}/api/auth/data/", timeout=TIMEOUT)
    if not resp.ok:
        raise SaxError(f"Live-Abruf fehlgeschlagen (HTTP {resp.status_code})")
    device = next((entry[serial] for entry in resp.json().get("data") or [] if serial in entry), None)
    if device is None:
        raise SaxError(f"Keine Live-Werte für Seriennummer {serial}")
    age = device.get("last_online_from") or 0
    values = {"cycles": device.get("data_cycle"), "cloud_updated": utcnow(age)}
    if age < OFFLINE_SECONDS:
        values |= {name: device.get(key) for key, name in LIVE.items()}
        values["status"] = status_text(device.get("battery_status"))
        values["errors"] = [text for key, text in ERRORS.items() if device.get(key)] + [text for text in [device.get("data_na_schutz")] if text]
    return {name: value for name, value in values.items() if value is not None}


def _login(session: requests.Session, settings: Settings) -> str:
    resp = session.post(
        f"{BASE}/api/auth/token/",
        json={"email": settings.sax_email, "password": settings.sax_password},
        timeout=TIMEOUT,
    )
    if not resp.ok:
        raise SaxError(f"Login fehlgeschlagen (HTTP {resp.status_code})")
    token = resp.json().get("access")
    if not token:
        raise SaxError("Login-Antwort enthält kein access-Token")
    return token


def _months(start: date, end: date) -> Iterator[date]:
    month = start.replace(day=1)
    while month <= end:
        yield month
        month = (month + timedelta(days=32)).replace(day=1)


def _month_rows(session: requests.Session, serial: str, month: date, end: date) -> list[Row]:
    resp = session.get(
        f"{BASE}/api/auth/energy_chart/",
        params={"sn": serial, "m2": "true", "m4": "true", "m5": "true", "days": f"month_{month.isoformat()}"},
        timeout=TIMEOUT,
    )
    if not resp.ok:
        raise SaxError(f"Chart-Abruf {month:%Y-%m} fehlgeschlagen (HTTP {resp.status_code})")
    series = resp.json().get(serial)
    if not isinstance(series, list):
        raise SaxError(f"Keine Daten für Seriennummer {serial}")

    rows: list[Row] = []
    for entry in series:
        day = str(entry.get("de_time") or "")[:10]
        if not day or day > end.isoformat():
            continue
        for key, metric in FIELDS.items():
            value = entry.get(key)
            if isinstance(value, (int, float)):
                rows.append((day, metric, round(abs(value) / 1000, 3)))
    return rows
