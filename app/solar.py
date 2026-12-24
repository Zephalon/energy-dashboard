"""PV yield model: daily PV energy from global horizontal irradiation (DWD).

Tilted modules gain relative to the horizontal measurement when the sun is low, so the yield factor
(kWh PV per kWh/m² irradiation) depends on the season. It is measured per month, keyed by the sun's
declination, interpolated in between and held constant beyond the measured range (no extrapolation).
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from statistics import fmean

from .metrics import Stat, StatCard

IRRADIATION_METRIC = "irradiation"  # kWh/m² per day, see sources/dwd.py
PV_METRIC = "pv"
MIN_MONTH_DAYS = 14  # measured days a month needs to contribute a yield factor


def declination(day: str) -> float:
    """Solar declination in degrees for YYYY-MM-DD (Cooper's approximation)."""
    doy = date.fromisoformat(day).timetuple().tm_yday
    return 23.44 * math.sin(math.radians(360 / 365 * (doy - 81)))


@dataclass(frozen=True)
class Point:
    day: str  # YYYY-MM-DD
    irradiation: float
    pv: float


@dataclass(frozen=True)
class Anchor:
    month: str  # YYYY-MM
    declination: float  # mean over the measured days
    factor: float  # kWh PV per kWh/m²


def _interpolate(anchors: tuple[Anchor, ...], decl: float) -> float:
    """Piecewise linear between anchors sorted by declination, constant beyond them."""
    if decl <= anchors[0].declination:
        return anchors[0].factor
    for lo, hi in zip(anchors, anchors[1:]):
        if decl <= hi.declination:  # lo.declination < decl here, so the span is never zero
            return lo.factor + (decl - lo.declination) / (hi.declination - lo.declination) * (hi.factor - lo.factor)
    return anchors[-1].factor


@dataclass(frozen=True)
class Model:
    anchors: tuple[Anchor, ...]  # sorted by declination
    r2: float  # daily values
    days: int

    def pv(self, day: str, irradiation: float) -> float:
        return _interpolate(self.anchors, declination(day)) * irradiation


def points(daily: dict[str, dict[str, float]], today: str, pv_factor: float) -> list[Point]:
    """Complete days with PV and irradiation; PV incl. the display correction factor."""
    return [
        Point(day, raw[IRRADIATION_METRIC], raw[PV_METRIC] * pv_factor)
        for day, raw in sorted(daily.items())
        if day < today and IRRADIATION_METRIC in raw and PV_METRIC in raw
    ]


def fit(pts: list[Point]) -> Model | None:
    by_month: dict[str, list[Point]] = defaultdict(list)
    for p in pts:
        by_month[p.day[:7]].append(p)
    used = {month: ps for month, ps in by_month.items() if len(ps) >= MIN_MONTH_DAYS and sum(p.irradiation for p in ps)}
    if not used:
        return None

    anchors = tuple(sorted(
        (
            Anchor(month, fmean(declination(p.day) for p in ps), sum(p.pv for p in ps) / sum(p.irradiation for p in ps))
            for month, ps in used.items()
        ),
        key=lambda a: a.declination,
    ))
    days = [p for ps in used.values() for p in ps]
    mean_pv = fmean(p.pv for p in days)
    sst = sum((p.pv - mean_pv) ** 2 for p in days)
    sse = sum((p.pv - _interpolate(anchors, declination(p.day)) * p.irradiation) ** 2 for p in days)
    return Model(anchors, 1 - sse / sst if sst else 0.0, len(days))


def stats(model: Model) -> StatCard:
    factors = [a.factor for a in model.anchors]
    return StatCard("PV-Modell", (
        Stat("Ertragsfaktor min.", min(factors), "dec", ""),
        Stat("Ertragsfaktor max.", max(factors), "dec", ""),
        Stat("Messmonate", len(model.anchors), "kwh", ""),
        Stat("Messtage", model.days, "kwh", ""),
        Stat("Bestimmtheitsmaß R²", model.r2, "pct", "%"),
    ), "Ertragsfaktor: kWh PV je kWh/m² Globalstrahlung, je Messmonat nach Sonnenstand")
