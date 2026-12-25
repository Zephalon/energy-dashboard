"""Vaillant aroTHERM über die inoffizielle myVAILLANT-API (Bibliothek myPyllant).

Strenges, undokumentiertes Rate-Limit: höchstens ein regulärer Lauf pro Tag.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Iterator
from zoneinfo import ZoneInfo

from ..db import Row
from ..settings import Settings

ENERGY_TYPES = {
    "CONSUMED_ELECTRICAL_ENERGY": "el",
    "HEAT_GENERATED": "heat",
    "EARNED_ENVIRONMENT_ENERGY": "env",
}
HEATER = "ELECTRIC_AUXILIARY_HEATER"
MAX_DAYS_PER_REQUEST = 60  # API antwortet sonst mit HTTP 416

MODES = {
    "HEATING": "heating",
    "DOMESTIC_HOT_WATER": "dhw",
    "COOLING": "cooling",
}


def connect(settings: Settings):
    """Logged-in API session, use with `async with`."""
    from myPyllant.api import MyPyllantAPI

    return MyPyllantAPI(
        settings.vaillant_user,
        settings.vaillant_password,
        settings.vaillant_brand,
        settings.vaillant_country,
    )


def fetch(settings: Settings, start: date, end: date) -> list[Row]:
    return asyncio.run(_fetch(settings, start, end))


async def _fetch(settings: Settings, start: date, end: date) -> list[Row]:
    from myPyllant.enums import DeviceDataBucketResolution

    tz = ZoneInfo(settings.timezone)
    totals: dict[tuple[str, str], float] = defaultdict(float)

    async with connect(settings) as api:
        async for system in api.get_systems():
            for device in system.devices:
                first = device.first_data.astimezone(tz).date() if device.first_data else start
                chunks = list(_chunks(max(start, first), end, MAX_DAYS_PER_REQUEST))
                for i, (chunk_start, chunk_end) in enumerate(chunks):
                    if i:
                        await asyncio.sleep(settings.vaillant_chunk_pause)
                    async for series in api.get_data_by_device(
                        device,
                        DeviceDataBucketResolution.DAY,
                        _midnight(chunk_start, tz),
                        _midnight(chunk_end + timedelta(days=1), tz),
                    ):
                        metric = _metric(series)
                        if not metric:
                            continue
                        for bucket in series.data:
                            if bucket.value is None:
                                continue
                            day = bucket.start_date.astimezone(tz).date()
                            if chunk_start <= day <= chunk_end:
                                totals[(day.isoformat(), metric)] += bucket.value / 1000

    return [(day, metric, round(kwh, 3)) for (day, metric), kwh in sorted(totals.items())]


def live_values(system) -> dict:
    """Current readings of one system. None marks values the controller does not deliver."""
    powers = [(device.device_type, device.current_power) for device in system.devices if device.current_power is not None]
    return {
        "connected": system.connected,  # False: the gateway is offline and the cloud repeats old readings
        "mode": system.energy_manager_state,
        "power": sum(power for _, power in powers) if powers else None,  # W, all heat generators
        "heater_power": next((power for kind, power in powers if kind == HEATER), None),  # W, included in power
        "outdoor_temperature": _rounded(system.outdoor_temperature),
        "water_pressure": _rounded(system.water_pressure),
        "circuits": [
            {
                "state": circuit.circuit_state,
                "flow_temperature": _rounded(circuit.current_circuit_flow_temperature),
                "flow_setpoint": _rounded(circuit.heating_circuit_flow_setpoint),
            }
            for circuit in system.circuits
            if circuit.current_circuit_flow_temperature is not None  # the controller also lists unused circuits
        ],
        "hot_water": [
            {
                "temperature": _rounded(tank.current_dhw_temperature),
                "setpoint": _rounded(tank.tapping_setpoint),
                "boost": tank.is_cylinder_boosting,
            }
            for tank in system.domestic_hot_water
        ],
        "zones": [
            {
                "name": zone.name,
                "temperature": _rounded(zone.current_room_temperature),
                "setpoint": _rounded(zone.desired_room_temperature_setpoint),
                "humidity": _rounded(zone.current_room_humidity),
                "mode": zone.heating.operation_mode_heating,
                "override_until": zone.quick_veto_end_date_time.isoformat() if zone.quick_veto_ongoing else None,
            }
            for zone in system.zones
        ],
    }


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _metric(series) -> str | None:
    energy = ENERGY_TYPES.get(series.energy_type or series.value_type or "")
    mode = MODES.get(series.operation_mode)
    return f"{energy}_{mode}" if energy and mode else None


def _midnight(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=tz)


def _chunks(start: date, end: date, size: int) -> Iterator[tuple[date, date]]:
    while start <= end:
        stop = min(start + timedelta(days=size - 1), end)
        yield start, stop
        start = stop + timedelta(days=1)
