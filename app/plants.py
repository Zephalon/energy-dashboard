"""Solar plants the battery does not measure, e.g. balcony plants on metering plugs.

The bridge reports their meter readings (kWh, only ever rising), see MeterReport in bridge.py. The web app turns
them into daily yields: metric plant_<name> of the source "plants".
"""

from __future__ import annotations

import math
import re

SOURCE = "plants"
LABEL = "Weitere Solaranlagen"
PREFIX = "plant_"
TOKEN_HEADER = "X-Ingest-Token"
NAME = re.compile(r"[a-z0-9_]{1,24}")
MAX_METERS = 8
MAX_READING = 1e6  # kWh


def label(metric: str) -> str:
    """plant_east_roof -> East roof"""
    return metric.removeprefix(PREFIX).replace("_", " ").capitalize()


def parse(payload) -> dict[str, float]:
    """{"meters": {name: kWh}} of a report -> {metric: kWh}. Raises ValueError."""
    meters = payload.get("meters") if isinstance(payload, dict) else None
    if not isinstance(meters, dict) or not 0 < len(meters) <= MAX_METERS:
        raise ValueError("meters")
    readings = {}
    for name, reading in meters.items():
        is_number = isinstance(reading, (int, float)) and not isinstance(reading, bool) and math.isfinite(reading)
        if not NAME.fullmatch(name) or not is_number or not 0 <= reading < MAX_READING:
            raise ValueError(name)
        readings[PREFIX + name] = float(reading)
    return readings
