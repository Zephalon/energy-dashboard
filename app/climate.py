"""Weather normals: the DWD weather of a period against the same calendar days of earlier years."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import fmean
from typing import Callable, Iterable, Sequence

from . import forecast, solar
from .metrics import fmt

WEATHER_YEARS = 5  # latest complete calendar years with temperatures
MIN_YEAR_DAYS = 360
HDD_BASE = 15.0  # °C, heating limit of the heating degree days
SMOOTH_DAYS = 7  # the daily normal line is a moving mean over ± this many calendar days
SCALE_MARGIN = 1.15  # the deviation scale ends a bit beyond the largest deviation
MAX_TICKS = 6  # per half of the deviation scale
TICK_FACTORS = (1, 2, 5, 10, 20, 50, 100)
LEAP_DAY, LEAP_FALLBACK = "02-29", "02-28"
# (weather metric, chart key, mean of the days instead of their sum)
NORMS = ((forecast.TEMP_METRIC, "temp_norm", True), (solar.IRRADIATION_METRIC, "irradiation_norm", False))


def reference_years(days: Iterable[str], before: str) -> list[str]:
    """The latest WEATHER_YEARS complete calendar years before the year `before`; days: YYYY-MM-DD with a temperature."""
    counts = Counter(day[:4] for day in days)
    return sorted(y for y, n in counts.items() if y < before and n >= MIN_YEAR_DAYS)[-WEATHER_YEARS:]


def year_span(years: Sequence[str]) -> str:
    return f"{years[0]}–{years[-1]}" if len(years) > 1 else years[0]


@dataclass(frozen=True)
class Normals:
    years: dict[str, dict[str, dict[str, float]]]  # year -> MM-DD -> {metric: value}, oldest year first

    @property
    def span(self) -> str:
        return year_span(list(self.years))

    @property
    def titles(self) -> dict[str, str]:
        """Chart titles of the normal series, naming the reference years"""
        return {key: f"Ø {self.span}" for _, key, _ in NORMS}

    def calendar(self, metric: str) -> dict[str, float]:
        """{MM-DD: mean of the reference years}"""
        values: dict[str, list[float]] = defaultdict(list)
        for days in self.years.values():
            for key, raw in days.items():
                if metric in raw:
                    values[key].append(raw[metric])
        return {key: fmean(vs) for key, vs in values.items()}


def normals(daily: dict[str, dict[str, float]], before: str) -> Normals | None:
    """daily: {day: {metric: value}} of all days; before: YYYY, only earlier years count as reference."""
    weather = {day: raw for day, raw in daily.items() if forecast.TEMP_METRIC in raw}
    years: dict[str, dict[str, dict[str, float]]] = {y: {} for y in reference_years(weather, before)}
    if not years:
        return None
    for day, raw in weather.items():
        if day[:4] in years:
            years[day[:4]][day[5:]] = raw
    for days in years.values():  # years without a leap day answer for it with the day before
        if LEAP_FALLBACK in days:
            days.setdefault(LEAP_DAY, days[LEAP_FALLBACK])
    return Normals(years)


def _smooth(calendar: dict[str, float]) -> dict[str, float]:
    """Moving mean over ± SMOOTH_DAYS calendar days, wrapping around the turn of the year"""
    keys = sorted(calendar)
    offsets = range(-SMOOTH_DAYS, SMOOTH_DAYS + 1)
    return {key: fmean(calendar[keys[(i + o) % len(keys)]] for o in offsets) for i, key in enumerate(keys)}


def chart_rows(normals: Normals, daily: dict[str, dict[str, float]], first: date, last: date) -> dict[str, dict[str, float]]:
    """Normal values per chart row, keyed like the rows: YYYY-MM-DD (smoothed) and YYYY-MM.

    Months aggregate the days with a measured value only, so a running month compares like with like.
    """
    rows: dict[str, dict[str, float]] = defaultdict(dict)
    for metric, key, mean in NORMS:
        calendar = normals.calendar(metric)
        smooth = _smooth(calendar) if calendar else {}
        months: dict[str, list[float]] = defaultdict(list)
        day = first
        while day <= last:
            iso = day.isoformat()
            if iso[5:] in smooth:
                rows[iso][key] = smooth[iso[5:]]
                if metric in daily.get(iso, {}):
                    months[iso[:7]].append(calendar[iso[5:]])
            day += timedelta(days=1)
        for month, values in months.items():
            rows[month][key] = fmean(values) if mean else sum(values)
    return rows


@dataclass(frozen=True)
class Measure:
    label: str
    kind: str  # fmt kind
    unit: str
    source: str  # weather metric
    mean: bool = False  # mean of the days instead of their sum
    relative: bool = True  # deviation in percent of the normal instead of in units (K)
    min_normal: float = 0.0  # below this normal a relative deviation is noise, so none is shown
    per_day: Callable[[float], float] = float
    tones: tuple[str, str] = ("neutral", "neutral")  # marker color above, below the normal
    words: tuple[str, str] = ("mehr", "weniger")  # above, below all reference years


MEASURES = (
    Measure("Ø Außentemperatur", "temp", "°C", forecast.TEMP_METRIC, mean=True, relative=False,
            tones=("warm", "cold"), words=("wärmer", "kälter")),
    Measure("Heizgradtage", "kwh", "Kd", forecast.TEMP_METRIC, per_day=lambda t: max(0.0, HDD_BASE - t), min_normal=10.0,
            tones=("cold", "warm"), words=("mehr Heizgradtage", "weniger Heizgradtage")),
    Measure("Globalstrahlung", "irr", "kWh/m²", solar.IRRADIATION_METRIC, words=("mehr Strahlung", "weniger Strahlung")),
)


@dataclass(frozen=True)
class Scale:
    """Deviation scale with the normal in its centre; positions are 0..1."""

    delta: str  # deviation of the period, e.g. "+1,3 K"
    tone: str  # warm | cold | neutral
    pos: float
    band: tuple[float, float]  # range of the reference years
    years: tuple[tuple[str, float, float], ...]  # (year, value, position)
    step: float  # tick distance as a fraction of the width


@dataclass(frozen=True)
class Deviation:
    label: str
    kind: str
    unit: str
    value: float
    normal: float
    scale: Scale | None  # None: the normal is too small for a comparison
    note: str


def _total(values: list[float], days: int, mean: bool) -> float:
    """Sums are scaled to all days, so single missing days do not lower them"""
    return fmean(values) if mean else sum(values) * days / len(values)


def _signed(value: float, kind: str) -> str:
    text = fmt(value, kind)
    if not text.strip("-0,"):
        return f"±{text.lstrip('-')}"
    return text.replace("-", "−") if value < 0 else f"+{text}"


def _scale(m: Measure, value: float, normal: float, years: list[tuple[str, float]], span: str) -> tuple[Scale | None, str]:
    if m.relative and normal <= m.min_normal:
        return None, f"Ø {span}: {fmt(normal, m.kind)} {m.unit}, zu wenig für einen Vergleich"
    base = normal if m.relative else 1.0
    unit, shown, kind, step = ("%", 100, "pct", 0.1) if m.relative else ("K", 1, "dec", 1.0)
    values = [v for _, v in years]

    def dev(v: float) -> float:
        return (v - normal) / base

    half = max(max(abs(dev(v)) for v in (value, *values)) * SCALE_MARGIN, step)
    step *= next((f for f in TICK_FACTORS if half / (step * f) <= MAX_TICKS), TICK_FACTORS[-1])

    def pos(v: float) -> float:
        return 0.5 + dev(v) / (2 * half)

    rank = m.words[0] if value > max(values) else m.words[1] if value < min(values) else ""
    if rank:
        rank += f" als {'in allen Jahren ' if len(years) > 1 else ''}{span}"
    scale = Scale(
        delta=f"{_signed(dev(value), kind)} {unit}",
        tone=m.tones[value < normal],
        pos=pos(value),
        band=(pos(min(values)), pos(max(values))),
        years=tuple((year, v, pos(v)) for year, v in years),
        step=step / (2 * half),
    )
    return scale, " · ".join(filter(None, (rank, f"Teilstrich\u00a0{fmt(step * shown)}\u00a0{unit}")))


def compare(normals: Normals, daily: dict[str, dict[str, float]]) -> list[Deviation]:
    """The period's weather against the same calendar days of each reference year.

    daily: {day: {metric: value}} of the period; only days with a measured value are compared.
    """
    result = []
    for m in MEASURES:
        days = sorted(day for day, raw in daily.items() if m.source in raw)
        if not days:
            continue
        years = []
        for year, calendar in normals.years.items():
            values = [m.per_day(raw[m.source]) for d in days if m.source in (raw := calendar.get(d[5:], {}))]
            if len(values) * 2 >= len(days):  # a year missing most of the days is no reference
                years.append((year, _total(values, len(days), m.mean)))
        if not years:
            continue
        value = _total([m.per_day(daily[d][m.source]) for d in days], len(days), m.mean)
        normal = fmean(v for _, v in years)
        result.append(Deviation(m.label, m.kind, m.unit, value, normal, *_scale(m, value, normal, years, normals.span)))
    return result
