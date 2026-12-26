from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from flask import current_app

ROOT = Path(__file__).resolve().parent.parent
MIN_LIVE_MINUTES = 10  # polling Vaillant more often risks a temporary ban of the account


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or default


def _bool(name: str, default: bool) -> bool:
    value = _env(name)
    return default if value is None else value.lower() in {"1", "true", "yes", "on"}


def _float(name: str) -> float | None:
    value = _env(name)
    return None if value is None else float(value.replace(",", "."))


def _positive(name: str) -> float | None:
    number = _float(name)
    return number if number is not None and number > 0 else None


def _pairs(name: str) -> dict[str, str]:
    """name=value,name=value -> {value: name}"""
    pairs = (pair.split("=", 1) for pair in (_env(name) or "").split(",") if "=" in pair)
    return {value.strip(): key.strip() for key, value in pairs}


def _require(**values: str | None) -> None:
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise RuntimeError(f"Fehlende Umgebungsvariablen: {', '.join(missing)}")


@dataclass(frozen=True)
class Settings:
    secret_key: str | None
    password_hash: str | None
    sync_token: str | None
    ingest_token: str | None  # for reports of the bridge, see plants.py
    data_dir: Path
    timezone: str
    cookie_secure: bool
    house_area_m2: float | None
    electricity_price: float | None
    app_title: str

    # Building master data for the certificate page, free text
    building_type: str | None
    building_address: str | None
    building_year: str | None
    building_units: str | None
    heating_year: str | None

    sax_email: str | None
    sax_password: str | None
    sax_serial: str | None
    sax_max_age_hours: float
    sax_modbus_host: str | None  # battery in the home network, only for the bridge
    sax_modbus_port: int
    sax_modbus_extended: bool  # firmware with SunSpec registers, see sax_modbus.py
    sax_live_minutes: float

    vaillant_user: str | None
    vaillant_password: str | None
    vaillant_brand: str
    vaillant_country: str
    vaillant_max_age_hours: float
    vaillant_days_back: int
    vaillant_chunk_pause: float
    vaillant_live_minutes: float
    vaillant_control: bool

    # MQTT bridge (manage.py bridge)
    mqtt_host: str | None
    mqtt_port: int
    mqtt_user: str | None
    mqtt_password: str | None
    mqtt_prefix: str
    ingest_url: str | None  # address of the web app, e.g. https://example.org/ingest
    plant_meters: dict[str, str]  # MQTT topic of a metering plug -> name of its plant

    latitude: float | None
    longitude: float | None
    dwd_max_age_hours: float
    dwd_days_back: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "energy.sqlite"

    @property
    def sources(self) -> list[str]:
        enabled = []
        if self.sax_email and self.sax_password and self.sax_serial:
            enabled.append("sax")
        if self.vaillant_user and self.vaillant_password:
            enabled.append("vaillant")
        if self.latitude is not None and self.longitude is not None:
            enabled.append("dwd")
        return enabled

    def require_battery(self) -> None:
        _require(SAX_MODBUS_HOST=self.sax_modbus_host)

    def require_web(self) -> None:
        _require(SECRET_KEY=self.secret_key, APP_PASSWORD_HASH=self.password_hash)

    def require_vaillant(self) -> None:
        _require(VAILLANT_USER=self.vaillant_user, VAILLANT_PASSWORD=self.vaillant_password)

    def require_bridge(self) -> None:
        self.require_vaillant()
        _require(MQTT_HOST=self.mqtt_host)
        if self.vaillant_live_minutes < MIN_LIVE_MINUTES:
            raise RuntimeError(f"VAILLANT_LIVE_MINUTES muss mindestens {MIN_LIVE_MINUTES} sein (Abruflimit).")


def load_settings() -> Settings:
    load_dotenv(_env("ENV_FILE", str(ROOT / ".env")))
    return Settings(
        secret_key=_env("SECRET_KEY"),
        password_hash=_env("APP_PASSWORD_HASH"),
        sync_token=_env("SYNC_TOKEN"),
        ingest_token=_env("INGEST_TOKEN"),
        data_dir=Path(_env("DATA_DIR", str(ROOT / "data"))),
        timezone=_env("TIMEZONE", "Europe/Berlin"),
        cookie_secure=_bool("COOKIE_SECURE", True),
        house_area_m2=_positive("HOUSE_AREA_M2"),
        electricity_price=_positive("ELECTRICITY_PRICE"),
        app_title=_env("APP_TITLE", "Energie-Dashboard"),
        building_type=_env("BUILDING_TYPE"),
        building_address=_env("BUILDING_ADDRESS"),
        building_year=_env("BUILDING_YEAR"),
        building_units=_env("BUILDING_UNITS"),
        heating_year=_env("HEATING_YEAR"),
        sax_email=_env("SAX_EMAIL"),
        sax_password=_env("SAX_PASSWORD"),
        sax_serial=_env("SAX_SERIAL"),
        sax_max_age_hours=float(_env("SAX_MAX_AGE_HOURS", "1")),
        sax_modbus_host=_env("SAX_MODBUS_HOST"),
        sax_modbus_port=int(_env("SAX_MODBUS_PORT", "502")),
        sax_modbus_extended=_bool("SAX_MODBUS_EXTENDED", False),
        sax_live_minutes=float(_env("SAX_LIVE_MINUTES", "1")),
        vaillant_user=_env("VAILLANT_USER"),
        vaillant_password=_env("VAILLANT_PASSWORD"),
        vaillant_brand=_env("VAILLANT_BRAND", "vaillant"),
        vaillant_country=_env("VAILLANT_COUNTRY", "germany"),
        vaillant_max_age_hours=float(_env("VAILLANT_MAX_AGE_HOURS", "1")),
        vaillant_days_back=int(_env("VAILLANT_DAYS_BACK", "45")),
        vaillant_chunk_pause=float(_env("VAILLANT_CHUNK_PAUSE", "5")),
        vaillant_live_minutes=float(_env("VAILLANT_LIVE_MINUTES", "30")),
        vaillant_control=_bool("VAILLANT_CONTROL", False),
        mqtt_host=_env("MQTT_HOST"),
        mqtt_port=int(_env("MQTT_PORT", "1883")),
        mqtt_user=_env("MQTT_USER"),
        mqtt_password=_env("MQTT_PASSWORD"),
        mqtt_prefix=_env("MQTT_PREFIX", "vaillant"),
        ingest_url=_env("INGEST_URL"),
        plant_meters=_pairs("PLANT_METERS"),
        latitude=_float("LATITUDE"),
        longitude=_float("LONGITUDE"),
        dwd_max_age_hours=float(_env("DWD_MAX_AGE_HOURS", "12")),
        dwd_days_back=int(_env("DWD_DAYS_BACK", "10")),
    )


def current_settings() -> Settings:
    return current_app.extensions["settings"]
