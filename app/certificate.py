"""Fictional energy certificate: a typical year modelled from heat pump data and DWD temperatures.

Follows the structure of a German consumption certificate (Verbrauchsausweis): heating plus hot water,
rated by final energy per m² and year. Cooling is reported but not rated.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass
from statistics import fmean
from typing import Callable, NamedTuple

from . import forecast, solar
from .metrics import Chart, Stat, StatCard, chart_view, fmt, with_heat_fallback

# Efficiency classes by final energy in kWh/(m²·a): (label, inclusive upper bound), GEG Anlage 10
CLASSES = (("A+", 30), ("A", 50), ("B", 75), ("C", 100), ("D", 130), ("E", 160), ("F", 200), ("G", 250), ("H", None))
SCALE_MAX = 275  # display end of the open-ended last class
PRIMARY_FACTOR = 1.8  # grid electricity, non-renewable share (GEG Anlage 4)
CO2_FACTOR = 0.56  # kg CO2 equivalent per kWh grid electricity (GEG Anlage 9)
WEATHER_YEARS = 5  # latest complete calendar years with temperatures
MIN_YEAR_DAYS = 360
YEAR_DAYS = 365
MONTHS = range(1, 13)
MONTH_LABELS = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")
MONTH_DAYS = tuple(calendar.monthrange(2001, m)[1] for m in MONTHS)  # non-leap year, sums to YEAR_DAYS


@dataclass(frozen=True)
class Band:
    label: str
    lower: int
    width: int  # share of the scale in kWh/(m²·a)
    tone: float  # 0 (best) .. 1 (worst), drives the color
    current: bool


@dataclass(frozen=True)
class Marker:
    label: str
    value: float
    pos: float  # 0..1 on the scale


@dataclass(frozen=True)
class Usage:
    """One row of the consumption table, per typical year."""

    label: str
    heat: float
    el: float
    basis: str

    @property
    def cop(self) -> float | None:
        return self.heat / self.el if self.el else None


@dataclass(frozen=True)
class WeatherYear:
    year: str
    heat: float
    el: float
    degree_days: float
    extrapolated_heat: float  # heat on days colder than any measured day
    months: tuple[tuple[float, float, float], ...]  # (heat, el, pv) per calendar month, heat and el sum to the year


class WeatherDay(NamedTuple):
    day: str  # YYYY-MM-DD
    temp: float
    irradiation: float | None

    @property
    def month(self) -> int:
        return int(self.day[5:7])


@dataclass(frozen=True)
class TypicalYear:
    rows: tuple[Usage, ...]  # heating, hot water
    total: Usage
    cooling: Usage | None  # measured, not rated
    years: tuple[WeatherYear, ...]
    model: forecast.Model
    pv_model: solar.Model | None

    @property
    def span(self) -> str:
        return f"{self.years[0].year}–{self.years[-1].year}" if len(self.years) > 1 else self.years[0].year

    @property
    def months(self) -> tuple[Usage, ...]:
        """Heating and hot water per calendar month; heating from the weather years, hot water spread evenly over the days."""
        _, dhw = self.rows
        return tuple(
            Usage(
                label,
                fmean(y.months[i][0] for y in self.years) + dhw.heat * days / YEAR_DAYS,
                fmean(y.months[i][1] for y in self.years) + dhw.el * days / YEAR_DAYS,
                "",
            )
            for i, (label, days) in enumerate(zip(MONTH_LABELS, MONTH_DAYS))
        )

    @property
    def pv_months(self) -> tuple[float, ...] | None:
        """Modelled PV per calendar month, mean of the weather years."""
        return tuple(fmean(y.months[i][2] for y in self.years) for i in range(len(MONTHS))) if self.pv_model else None


@dataclass(frozen=True)
class Certificate(TypicalYear):
    area: float

    @property
    def final(self) -> float:
        return self.total.el / self.area

    @property
    def primary(self) -> float:
        return self.final * PRIMARY_FACTOR

    @property
    def rating(self) -> str:
        return classify(self.final)

    @property
    def bands(self) -> list[Band]:
        lowers = [0, *(upper for _, upper in CLASSES[:-1])]
        return [
            Band(label, lower, (upper or SCALE_MAX) - lower, i / (len(CLASSES) - 1), label == self.rating)
            for i, ((label, upper), lower) in enumerate(zip(CLASSES, lowers))
        ]

    @property
    def markers(self) -> tuple[Marker, Marker]:
        return tuple(
            Marker(label, value, min(value / SCALE_MAX, 1.0))
            for label, value in (("Endenergie", self.final), ("Primärenergie", self.primary))
        )


def classify(final: float) -> str:
    return next(label for label, upper in CLASSES if upper is None or final <= upper)


def _weather_years(
    days: list[WeatherDay], model: forecast.Model, pv_model: solar.Model | None, current_year: str
) -> tuple[WeatherYear, ...]:
    """The models applied to every complete calendar year, scaled to 365 days."""
    by_year: dict[str, list[WeatherDay]] = defaultdict(list)
    for d in days:
        by_year[d.day[:4]].append(d)

    def heat(d: WeatherDay) -> float:
        return model.heat(d.temp)

    def el(d: WeatherDay) -> float:
        return model.el(d.temp)

    def pv(d: WeatherDay) -> float | None:
        return pv_model.pv(d.day, d.irradiation) if pv_model and d.irradiation is not None else None

    def weather_year(year: str, values: list[WeatherDay]) -> WeatherYear:
        def total(per_day: Callable[[WeatherDay], float | None], month: int | None = None) -> float:
            """Scaled to the days with a value, so single missing days do not lower the year"""
            known = [(d.month, v) for d in values if (v := per_day(d)) is not None]
            return sum(v for m, v in known if month in (None, m)) * YEAR_DAYS / len(known) if known else 0.0

        return WeatherYear(
            year,
            total(heat),
            total(el),
            total(lambda d: max(0.0, model.balance - d.temp)),
            total(lambda d: heat(d) if d.temp < model.temp_min else 0.0),
            tuple((total(heat, m), total(el, m), total(pv, m)) for m in MONTHS),
        )

    complete = sorted(y for y, values in by_year.items() if y < current_year and len(values) >= MIN_YEAR_DAYS)
    return tuple(weather_year(year, by_year[year]) for year in complete[-WEATHER_YEARS:])


def _measured(days: list[dict[str, float]], mode: str) -> tuple[float, float]:
    """(heat, electricity) sums of one heat pump mode"""
    return tuple(sum(d.get(f"{energy}_{mode}", 0.0) for d in days) for energy in ("heat", "el"))


def typical_year(
    daily: dict[str, dict[str, float]],
    today: str,
    pv_factor: float | None = None,
    measured: dict[str, dict[str, float]] | None = None,
) -> TypicalYear | None:
    """daily: {day: {metric: value}} of all days, source of the weather years; today (YYYY-MM-DD) and later days are ignored.
    pv_factor: correction of the measured PV; None skips the PV model.
    measured: days the models (heating curve, hot water, PV factor) are fitted to; defaults to daily."""
    measured = daily if measured is None else measured
    model = forecast.fit(forecast.points(measured, today))
    if not model:
        return None
    pv_model = solar.fit(solar.points(measured, today, pv_factor)) if pv_factor is not None else None
    weather = [
        WeatherDay(day, raw[forecast.TEMP_METRIC], raw.get(solar.IRRADIATION_METRIC))
        for day, raw in sorted(daily.items())
        if forecast.TEMP_METRIC in raw
    ]
    years = _weather_years(weather, model, pv_model, today[:4])
    # Complete days with heat pump data, same rule as forecast.points
    hp_days = [with_heat_fallback(raw) for day, raw in measured.items() if day < today and any(k.startswith("el_") for k in raw)]
    if not years or not hp_days:
        return None

    heating = Usage(
        "Heizung", fmean(y.heat for y in years), fmean(y.el for y in years),
        f"Heizkennlinie × Tagestemperaturen {years[0].year}–{years[-1].year}",
    )
    factor = YEAR_DAYS / len(hp_days)
    dhw_heat, dhw_el = _measured(hp_days, "dhw")
    dhw = Usage("Warmwasser", dhw_heat * factor, dhw_el * factor, f"Ø aus {len(hp_days)} Messtagen × {YEAR_DAYS}")
    cool_heat, cool_el = _measured(hp_days, "cooling")
    return TypicalYear(
        rows=(heating, dhw),
        total=Usage("Summe", heating.heat + dhw.heat, heating.el + dhw.el, ""),
        cooling=Usage("Kühlung", cool_heat, cool_el, f"gemessen an {len(hp_days)} Tagen, nicht bewertet") if cool_el else None,
        years=years,
        model=model,
        pv_model=pv_model,
    )


def build(daily: dict[str, dict[str, float]], today: str, area: float | None) -> Certificate | None:
    year = typical_year(daily, today) if area else None
    return Certificate(**vars(year), area=area) if year else None


def year_chart(year: TypicalYear) -> dict:
    """Monthly bars of the typical year in the format of charts.js; PV only with a PV model."""
    pv = year.pv_months
    chart = Chart("Typisches Jahr", ("hp_el", "hp_heat", *("pv",) * bool(pv)), bars=True)
    rows = [{"hp_el": u.el, "hp_heat": u.heat, "pv": pv[i] if pv else None} for i, u in enumerate(year.months)]
    return {"views": {"month": chart_view(list(MONTH_LABELS), rows, (chart,))}, "default": "month"}


def year_stats(year: TypicalYear) -> list[StatCard]:
    """Annual sums of the typical year and the PV model behind it."""
    pv = year.pv_months
    sums = StatCard("Jahressummen", (
        Stat("WP-Strom", year.total.el, "kwh", "kWh"),
        Stat("Wärme erzeugt", year.total.heat, "kwh", "kWh"),
        *((Stat("PV-Erzeugung", sum(pv), "kwh", "kWh"),) if pv else ()),
    ), f"Heizung und Warmwasser, Wetterjahre {year.span}")
    return [sums, *((solar.stats(year.pv_model),) if year.pv_model else ())]


def stats(c: Certificate, price: float | None) -> list[StatCard]:
    """Key figures of the rated year."""
    per_m2 = "kWh/(m²·a)"
    total = c.total
    annual = [
        Stat("WP-Strom", total.el, "kwh", "kWh"),
        Stat("Wärme erzeugt", total.heat, "kwh", "kWh"),
        Stat("CO₂-Emissionen", total.el * CO2_FACTOR, "kwh", "kg"),
    ]
    if price:
        annual.append(Stat("Stromkosten", total.el * price, "kwh", "€"))
    return [
        StatCard("Kennwerte je m²", (
            Stat("Endenergie", c.final, "dec", per_m2),
            Stat("Primärenergie", c.primary, "dec", per_m2),
            Stat("Wärme erzeugt", total.heat / c.area, "dec", per_m2),
            Stat("CO₂-Emissionen", c.final * CO2_FACTOR, "dec", "kg/(m²·a)"),
        ), f"Bezugsfläche {fmt(c.area)} m²"),
        StatCard("Jahreswerte", tuple(annual), "Heizung und Warmwasser im typischen Jahr"),
        StatCard("Wärmepumpe", (
            Stat("Jahresarbeitszahl", total.cop, "ratio", ""),
            Stat("Anteil Umweltwärme", 1 - total.el / total.heat, "pct", "%"),
        ), "Umweltwärme = erzeugte Wärme − WP-Strom"),
    ]


def method_stats(c: Certificate) -> list[StatCard]:
    """How the typical year was derived, incl. the spread between weather years."""
    heating, dhw = c.rows
    finals = [(y.el + dhw.el) / c.area for y in c.years]
    return [
        StatCard(f"Typisches Jahr {c.span}", (
            Stat("Wetterjahre", len(c.years), "kwh", ""),
            Stat("Heizgradtage", fmean(y.degree_days for y in c.years), "kwh", "Kd"),
            Stat("Endenergie min.", min(finals), "dec", "kWh/(m²·a)"),
            Stat("Endenergie max.", max(finals), "dec", "kWh/(m²·a)"),
            Stat("Heizwärme extrapoliert", sum(y.extrapolated_heat for y in c.years) / sum(y.heat for y in c.years), "pct", "%"),
        ), f"Extrapoliert: Tage kälter als der kälteste Messtag ({fmt(c.model.temp_min, 'dec')} °C)".replace("-", "−")),
        StatCard("Heizstrom je Wetterjahr", tuple(Stat(y.year, y.el, "kwh", "kWh") for y in c.years), "Heizkennlinie auf die Tagesmittel des Jahres angewendet"),
        *forecast.stats(c.model),
    ]
