"""Writes a demo database with plausible fake data plus a matching .env into a directory.

Used for README screenshots and for local development without access to the real data.
All values are synthetic (seeded random), the credentials are placeholders that never reach an API.

Usage: python tools/demo_data.py DIR
       ENV_FILE=DIR/.env FLASK_SKIP_DOTENV=1 flask --app passenger_wsgi:application run   # login password: demo
"""
from __future__ import annotations

import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Store  # noqa: E402

PASSWORD = "demo"
WEATHER_FROM = date(2021, 1, 1)  # DWD history for the typical year (energy certificate)
HOUSE_FROM = date(2025, 11, 1)  # SAX and Vaillant data
PV_FACTOR = 1.2  # PV_CORRECTION_FACTOR default, raw values are stored without it
KWP = 11.0
BATTERY_KWH = 10.0
HEAT_PER_K = 8.5  # kWh heat per day and Kelvin below the heating limit
HEATING_LIMIT = 15.5  # °C

ENV = {
    "SECRET_KEY": "demo-secret-key-not-for-production",
    "COOKIE_SECURE": "false",
    "HOUSE_AREA_M2": "165",
    "ELECTRICITY_PRICE": "0.30",
    "BUILDING_TYPE": "Einfamilienhaus",
    "BUILDING_ADDRESS": "Musterstraße 1, 12345 Musterstadt",
    "BUILDING_YEAR": "1998",
    "BUILDING_UNITS": "1",
    "HEATING_YEAR": "2024",
    # Placeholders only enable the sources in the UI; page views never sync
    "SAX_EMAIL": "demo@example.invalid",
    "SAX_PASSWORD": "demo",
    "SAX_SERIAL": "DEMO",
    "VAILLANT_USER": "demo@example.invalid",
    "VAILLANT_PASSWORD": "demo",
    "LATITUDE": "50.0",
    "LONGITUDE": "9.0",
}


def _season(day: date, phase: int = 110) -> float:
    """-1 (mid January) .. 1 (mid July)."""
    return math.sin(2 * math.pi * (day.timetuple().tm_yday - phase) / 365.25)


def _weather(day: date, anomaly: float, sun: float) -> tuple[float, float]:
    """Daily mean temperature in °C and global irradiation in kWh/m²."""
    temp = 10.0 + 9.5 * _season(day) + anomaly
    clear_sky = 3.1 + 2.6 * _season(day, 80)
    return round(temp, 2), round(clear_sky * sun, 3)


def _heat_pump(rng: random.Random, temp: float) -> dict[str, float]:
    """Daily heat and electricity per mode; env = heat − el."""
    heat = {
        "heating": max(0.0, HEATING_LIMIT - temp) * HEAT_PER_K * rng.uniform(0.85, 1.15),
        "dhw": rng.uniform(5.5, 8.5),
        "cooling": max(0.0, temp - 22.0) * 3.0,
    }
    cop = {
        "heating": min(5.5, max(2.2, 3.4 + 0.09 * temp)) * rng.uniform(0.95, 1.05),
        "dhw": rng.uniform(2.6, 3.1),
        "cooling": 3.5,
    }
    out = {}
    for mode, kwh in heat.items():
        if kwh < 0.05:
            continue
        el = kwh / cop[mode]
        out |= {f"heat_{mode}": kwh, f"el_{mode}": el, f"env_{mode}": kwh - el}
    return out


def _solar(rng: random.Random, irradiation: float, house: float) -> dict[str, float]:
    """Daily flows of PV, battery and grid that add up to the house consumption."""
    pv = irradiation * KWP * 0.85 * rng.uniform(0.95, 1.05)
    direct = min(pv, house * 0.4)  # consumed while the sun shines
    charge = min(pv - direct, BATTERY_KWH * 0.95)
    export = pv - direct - charge
    rest = house - direct
    discharge = min(charge * 0.92, rest)
    return {
        "pv": pv / PV_FACTOR,
        "grid_import": rest - discharge,
        "grid_export": export,
        "bat_charge": charge,
        "bat_discharge": discharge,
    }


def build(target: Path, today: date | None = None, seed: int = 7) -> Path:
    """Creates target/energy.sqlite and target/.env, returns the .env path."""
    target.mkdir(parents=True, exist_ok=True)
    db = target / "energy.sqlite"
    db.unlink(missing_ok=True)
    store = Store(db)
    rng = random.Random(seed)
    today = today or date.today()
    rows: dict[str, list] = {"dwd": [], "sax": [], "vaillant": []}
    anomaly, sun, day = 0.0, 0.7, WEATHER_FROM
    while day < today:
        # Weather spells instead of white noise
        anomaly = 0.8 * anomaly + rng.gauss(0, 1.6)
        sun = min(1.1, max(0.2, 0.6 * sun + 0.4 * rng.uniform(0.2, 1.1)))
        temp, irradiation = _weather(day, anomaly, sun)
        key = day.isoformat()
        rows["dwd"] += [(key, "temp_mean", temp), (key, "irradiation", irradiation)]
        if day >= HOUSE_FROM:
            hp = _heat_pump(rng, temp)
            base = rng.uniform(10.0, 14.0) - 1.5 * _season(day)  # household without heat pump
            house = base + sum(v for k, v in hp.items() if k.startswith("el_"))
            rows["vaillant"] += [(key, k, round(v, 3)) for k, v in hp.items()]
            rows["sax"] += [(key, k, round(v, 3)) for k, v in _solar(rng, irradiation, house).items()]
        day += timedelta(days=1)

    for source, source_rows in rows.items():
        store.upsert(source, source_rows)
        store.begin_sync(source)
        store.finish_sync(source)

    from werkzeug.security import generate_password_hash

    env = {**ENV, "DATA_DIR": str(target), "APP_PASSWORD_HASH": generate_password_hash(PASSWORD)}
    env_file = target / ".env"
    env_file.write_text("".join(f"{k}='{v}'\n" for k, v in env.items()))
    print(f"Demo-Daten bis {today - timedelta(days=1)} in {db}, Login-Passwort: {PASSWORD}")
    return env_file


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    build(Path(sys.argv[1]).resolve())
