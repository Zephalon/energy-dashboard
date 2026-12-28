from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field, replace
from statistics import fmean
from datetime import date, datetime, timedelta, tzinfo

from . import plants

MONTH_KEY = re.compile(r"\d{4}-(0[1-9]|1[0-2])")  # YYYY-MM
DEFAULT_MONTHS = 12  # default range: the latest n complete months with data
RECENT_DAYS = 30  # quick selection: the latest n days before today
TABLE_MAX_DAYS = 60  # ranges up to n days are listed day by day in the table, longer ones by month
DAILY_MAX_MONTHS = 3  # ranges up to n months preselect the daily chart view
SAX_KEYS = ("pv", "grid_import", "grid_export", "bat_charge", "bat_discharge")
HEAT_MODES = ("heating", "dhw")  # modes that produce heat; cooling is excluded from heat and COP
DISPLAY_FROM = "2026-05"  # YYYY-MM, earlier months are hidden


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    kind: str = "kwh"  # kwh | pct | ratio | temp | irr
    kpi_label: str = ""
    ref: bool = False  # reference series in charts: dashed line without points

    @property
    def title(self) -> str:
        return self.kpi_label or self.label

    @property
    def unit(self) -> str:
        return {"kwh": "kWh", "pct": "%", "ratio": "", "temp": "°C", "irr": "kWh/m²"}[self.kind]


@dataclass(frozen=True)
class Group:
    label: str
    columns: tuple[Column, ...]


GROUPS = (
    Group("Solar & Netz", (
        Column("pv", "PV-Erzeugung"),
        Column("grid_import", "Netzbezug"),
        Column("grid_export", "Einspeisung"),
    )),
    Group("Haus", (
        Column("house", "Verbrauch gesamt", kpi_label="Hausverbrauch"),
        Column("house_without_hp", "ohne WP"),
    )),
    Group("Wärmepumpe", (
        Column("el_heating", "Strom Heizen"),
        Column("el_dhw", "Strom Warmwasser"),
        Column("el_cooling", "Strom Kühlung"),
        Column("hp_el", "Strom gesamt", kpi_label="WP-Strom"),
        Column("hp_heat", "Wärme erzeugt"),
        Column("cop", "Arbeitszahl", "ratio", kpi_label="WP-Arbeitszahl"),
    )),
    Group("Quoten", (
        Column("hp_share", "WP-Anteil", "pct"),
        Column("autarky", "Autarkie", "pct"),
        Column("self_use", "Eigenverbrauch", "pct"),
    )),
)
CHART_COLUMNS = (  # chart-only series, not shown in the table
    Column("pv_main", "Hauptanlage"),  # PV the battery measures; the other plants get their column from column()
    Column("heat_heating", "Heizen"),
    Column("heat_dhw", "Warmwasser"),
    Column("heat_cooling", "Kühlung"),
    Column("temp_mean", "Außentemperatur", "temp"),  # daily mean; months: mean of the days
    Column("irradiation", "Globalstrahlung", "irr"),  # daily and monthly sum
    # Normals of the reference years (see climate.py); the charts name the years in the title
    Column("temp_norm", "Ø Vorjahre", "temp", ref=True),
    Column("irradiation_norm", "Ø Vorjahre", "irr", ref=True),
)
MEAN_KEYS = ("temp_mean",)  # not summed per month (see db.NON_ENERGY), averaged over the days instead
COLUMNS = {c.key: c for c in (*(c for g in GROUPS for c in g.columns), *CHART_COLUMNS)}
def column(key: str) -> Column:
    return COLUMNS.get(key) or Column(key, plants.label(key))


HP_MODES = (("Heizen", "el_heating"), ("Warmwasser", "el_dhw"), ("Kühlung", "el_cooling"))
KPI_KEYS = ("pv", "house", "hp_el", "cop", "autarky")


@dataclass(frozen=True)
class Meter:
    """Segmented bar under a KPI card.

    Shows `source` (default: the KPI itself), divided by `ref` if set, on the lo..hi scale.
    better: which end is good ("high" | "low"); None means neutral, without a rating.
    bands: the bad/mid and mid/good thresholds in value units; default: thirds of the scale.
    caption: text under the bar, "{}" is replaced by the shown value in percent.
    """

    caption: str = ""
    source: str | None = None
    ref: str | None = None
    lo: float = 0.0
    hi: float = 1.0
    better: str | None = None
    bands: tuple[float, float] | None = None


@dataclass(frozen=True)
class Gauge:
    fill: float  # 0..1, position on the meter's scale
    rating: str  # bad | mid | good | neutral
    caption: str


@dataclass(frozen=True)
class Kpi:
    column: Column
    value: float | None
    gauge: Gauge | None


RATING_LABELS = {"bad": "schwach", "mid": "mittel", "good": "gut"}
KPI_METERS = {
    "pv": Meter("{} % der PV-Erzeugung im Haus verbraucht (Eigenverbrauch)", source="self_use", better="high"),
    "house": Meter("Hausverbrauch entspricht {} % der PV-Erzeugung", ref="pv"),
    "hp_el": Meter("{} % des Hausverbrauchs entfallen auf die Wärmepumpe", source="hp_share"),
    # Rule of thumb for modern heat pumps: below 3 weak, from 4 good
    "cop": Meter("Skala 2,5 bis 5,0, schwach unter 3,0, gut ab 4,0", lo=2.5, hi=5.0, better="high", bands=(3.0, 4.0)),
    "autarky": Meter("{} % des Hausverbrauchs ohne Netzbezug gedeckt", better="high"),
}


@dataclass(frozen=True)
class Chart:
    title: str
    keys: tuple[str, ...]  # all keys must share one kind
    stacked: bool = False  # stacked bars instead of lines
    bars: bool = False  # grouped bars instead of lines
    # Context series (e.g. weather) in a slim chart below, sharing the x axis; one kind, like keys
    context: tuple[str, ...] = ()
    digits: int | None = None  # decimals of the values in the tooltip, default: by kind (charts.js)

    @property
    def bar(self) -> bool:
        return self.stacked or self.bars


CHARTS = (
    Chart("Energie", ("pv", "grid_import", "house", "hp_el"), context=("irradiation", "irradiation_norm")),
    Chart("WP erzeugte Energie nach Nutzung", ("heat_heating", "heat_dhw", "heat_cooling"), stacked=True),
    Chart("WP-Arbeitszahl", ("cop",), context=("temp_mean", "temp_norm")),
    Chart("Quoten", ("hp_share", "autarky", "self_use")),
)


def charts(weather: bool, normals: bool = True, plant_keys: tuple[str, ...] = ()) -> tuple[Chart, ...]:
    """Overview charts; without weather data the context series are dropped, without normals their reference series.

    plant_keys: metrics of further solar plants, they get a chart of the yield per plant.
    """
    energy, *rest = CHARTS
    by_plant = (Chart("PV-Erzeugung nach Anlage", ("pv_main", *plant_keys), stacked=True, digits=1),) if plant_keys else ()
    return tuple(
        c if weather and normals else replace(c, context=tuple(k for k in c.context if weather and not COLUMNS[k].ref))
        for c in (energy, *by_plant, *rest)
    )


def count_label(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


@dataclass(frozen=True)
class DateRange:
    """Selected days, both ends included"""

    first: date
    last: date

    @property
    def iso(self) -> tuple[str, str]:
        return self.first.isoformat(), self.last.isoformat()

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    @property
    def _month_keys(self) -> tuple[str, str]:
        first, last = self.iso
        return first[:7], last[:7]

    @property
    def is_months(self) -> bool:
        """Whether the range consists of complete calendar months"""
        return self == month_days(*self._month_keys)

    @property
    def label(self) -> str:
        """MM.YYYY–MM.YYYY for complete months, else DD.MM.YYYY–DD.MM.YYYY; a single month or day only once"""
        ends = map(month_label, self._month_keys) if self.is_months else map(day_label, self.iso)
        return "–".join(dict.fromkeys(ends))

    @property
    def size(self) -> str:
        """Length in months or days, fitting the label"""
        if self.is_months:
            n = (self.last.year - self.first.year) * 12 + self.last.month - self.first.month + 1
            return count_label(n, "Monat", "Monate")
        return count_label(self.days, "Tag", "Tage")

    def clamp(self, bounds: DateRange) -> DateRange:
        first, last = (min(max(day, bounds.first), bounds.last) for day in (self.first, self.last))
        return DateRange(first, last)

    def month(self, key: str) -> DateRange:
        """The part of the month key (YYYY-MM) within the range"""
        return month_days(key, key).clamp(self)


@dataclass
class Period:
    key: str  # YYYY-MM
    values: dict[str, float | None]
    raw: dict[str, float]  # source values incl. heat fallback, summed for ranges
    days: dict[str, int] = field(default_factory=dict)  # source -> days with data
    coverage: str = ""
    label: str = ""


@dataclass
class Selection:
    total: dict[str, float | None]
    months: list[Period]  # newest first
    days: dict[str, int]  # source -> days with data
    range: DateRange


@dataclass(frozen=True)
class Stat:
    label: str
    value: float | None
    kind: str  # fmt kind
    unit: str
    share: float | None = None  # optional fraction shown next to the value


@dataclass(frozen=True)
class StatCard:
    title: str
    stats: tuple[Stat, ...]
    note: str = ""


def _sum(values) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) if values else None


def _sum_prefix(raw: dict[str, float], prefix: str) -> float | None:
    return _sum(v for k, v in raw.items() if k.startswith(prefix))


def _sum_modes(raw: dict[str, float], energy: str, modes=HEAT_MODES) -> float | None:
    return _sum(raw.get(f"{energy}_{m}") for m in modes)


def _ratio(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b else None


def with_heat_fallback(raw: dict[str, float]) -> dict[str, float]:
    """Fill missing heat_<mode> with el_<mode> + env_<mode>, before summing, so totals match months."""
    filled = dict(raw)
    for m in HEAT_MODES:
        el, env = raw.get(f"el_{m}"), raw.get(f"env_{m}")
        if f"heat_{m}" not in raw and el is not None and env is not None:
            filled[f"heat_{m}"] = el + env
    return filled


def pv_total(raw: dict[str, float]) -> float | None:
    """The PV the battery measures plus the plants it does not see."""
    return raw["pv"] + (_sum_prefix(raw, plants.PREFIX) or 0) if raw.get("pv") is not None else None


def derive(raw: dict[str, float]) -> dict[str, float | None]:
    values: dict[str, float | None] = {**raw, "pv_main": raw.get("pv"), "pv": pv_total(raw)}
    pv, grid_import, grid_export, bat_charge, bat_discharge = (values.get(k) for k in SAX_KEYS)

    house = None
    if all(values.get(k) is not None for k in SAX_KEYS):
        house = pv + grid_import - grid_export + bat_discharge - bat_charge

    hp_el = _sum_prefix(raw, "el_")  # all modes, incl. cooling
    hp_el_heat = _sum_modes(raw, "el")  # heating + hot water only
    hp_heat = _sum_modes(raw, "heat")

    import_share = _ratio(grid_import, house)
    values.update(
        house=house,
        house_without_hp=house - hp_el if house is not None and hp_el is not None else None,
        hp_el=hp_el,
        hp_el_heat=hp_el_heat,
        hp_heat=hp_heat,
        cop=_ratio(hp_heat, hp_el_heat),
        hp_share=_ratio(hp_el, house),
        autarky=1 - import_share if import_share is not None else None,
        # without any yield nothing was given away either: 100 %, not a gap in the charts
        self_use=(_ratio(pv - grid_export, pv) if pv else 1.0) if pv is not None and grid_export is not None else None,
    )
    return values


def _coverage(days: dict[str, int], labels: dict[str, str]) -> str:
    return " · ".join(f"{labels.get(s, s)}: {count_label(n, 'Tag', 'Tage')}" for s, n in sorted(days.items()))


def day_label(key: str) -> str:
    """YYYY-MM-DD -> DD.MM.YYYY"""
    y, m, d = key.split("-")
    return f"{d}.{m}.{y}"


def month_label(key: str) -> str:
    """YYYY-MM -> MM.YYYY"""
    y, m = key.split("-")
    return f"{m}.{y}"


def part_label(part: DateRange) -> str:
    """Label of (a part of) one month: MM.YYYY if complete, else DD.–DD.MM.YYYY"""
    if part.is_months or part.days == 1:
        return part.label
    return f"{part.first:%d}.–{day_label(part.iso[1])}"


def _add(target: dict, source: dict) -> None:
    for key, value in source.items():
        target[key] = target.get(key, 0) + value


def build_months(
    totals: dict[str, dict[str, float]],
    coverage: dict[str, dict[str, int]],
    labels: dict[str, str],
    display_from: str = DISPLAY_FROM,
    within: DateRange | None = None,
) -> list[Period]:
    """All months from display_from on, newest first.

    within: the days covered by totals if limited, so the labels of cut months name them.
    """
    months = []
    for key in sorted(totals, reverse=True):
        if key < display_from:
            continue
        raw = with_heat_fallback(totals[key])
        days = coverage.get(key, {})
        label = part_label(within.month(key)) if within else month_label(key)
        months.append(Period(key, derive(raw), raw, days, _coverage(days, labels), label))
    return months


def default_range(keys: list[str], current: str) -> DateRange:
    """Latest DEFAULT_MONTHS complete months (before the running month `current`, YYYY-MM).

    Falls back to all months if none is complete yet. keys: newest first.
    """
    complete = [k for k in keys if k < current] or keys
    return month_days(complete[min(DEFAULT_MONTHS, len(complete)) - 1], complete[0])


def recent_range(today: date) -> DateRange:
    """The RECENT_DAYS days before the running (incomplete) day"""
    return DateRange(today - timedelta(days=RECENT_DAYS), today - timedelta(days=1))


def selectable_range(keys: list[str], today: date) -> DateRange:
    """From the first month with data to yesterday, the running day is incomplete. keys: newest first."""
    first = date.fromisoformat(f"{keys[-1]}-01")
    return DateRange(first, max(first, today - timedelta(days=1)))


def _parse_bound(value: str | None, last: bool) -> date | None:
    """YYYY-MM-DD, or YYYY-MM for the first or last day of a month; None if invalid"""
    try:
        if value and MONTH_KEY.fullmatch(value):
            month = month_days(value, value)
            return month.last if last else month.first
        return date.fromisoformat(value or "")
    except ValueError:
        return None


def resolve_range(bounds: DateRange, start: str | None, end: str | None, default: DateRange) -> DateRange:
    """Validate a requested range: invalid ends fall back to the default, others are clamped and ordered."""
    first = _parse_bound(start, last=False) or default.first
    last = _parse_bound(end, last=True) or default.last
    return DateRange(min(first, last), max(first, last)).clamp(bounds)


def select(months: list[Period], selected: DateRange) -> Selection:
    """months: built from the selected days only"""
    raw: dict[str, float] = {}
    days: dict[str, int] = {}
    for m in months:
        _add(raw, m.raw)
        _add(days, m.days)
    return Selection(derive(raw), months, days, selected)


def month_days(start: str, end: str) -> DateRange:
    """YYYY-MM keys -> first day of start to last day of end"""
    y, m = map(int, end.split("-"))
    return DateRange(date.fromisoformat(f"{start}-01"), date(y, m, calendar.monthrange(y, m)[1]))


Rows = list[dict[str, float | None]]
Days = list[tuple[str, dict[str, float | None]]]  # (YYYY-MM-DD, values), oldest first


def build_days(daily: dict[str, dict[str, float]], first: date, last: date) -> Days:
    """Every calendar day in [first, last], oldest first; days without data stay empty (gaps in charts)."""
    days = []
    day = first
    while day <= last:
        raw = daily.get(day.isoformat())
        days.append((day.isoformat(), derive(with_heat_fallback(raw)) if raw else {}))
        day += timedelta(days=1)
    return days


PLANT_COLORS = 4  # --series-plant_1.. in theme.css


def _color(key: str, keys: tuple[str, ...]) -> str:
    """Name of the color token: the key itself, further solar plants take turns."""
    if key in COLUMNS:
        return key
    return f"{plants.PREFIX}{[k for k in keys if k not in COLUMNS].index(key) % PLANT_COLORS + 1}"


def _plot(keys: tuple[str, ...], rows: Rows, titles: dict[str, str]) -> dict:
    """Kind, unit and series of one chart; all keys share the kind of the first."""
    return {
        "kind": column(keys[0]).kind,
        "unit": column(keys[0]).unit,
        "series": [
            {"key": k, "label": titles.get(k, column(k).title), "color": _color(k, keys), "ref": column(k).ref, "values": [r.get(k) for r in rows]}
            for k in keys
        ],
    }


def chart_view(labels: list[str], rows: Rows, charts: tuple[Chart, ...] = CHARTS, titles: dict[str, str] | None = None) -> dict:
    """titles: series labels by key that replace the column titles"""
    titles = titles or {}
    return {
        "labels": labels,
        "charts": [
            {
                "title": c.title,
                "stacked": c.stacked,
                "bar": c.bar,
                "digits": c.digits,
                **_plot(c.keys, rows, titles),
                "context": {"title": COLUMNS[c.context[0]].title, **_plot(c.context, rows, titles)} if c.context else None,
            }
            for c in charts
        ],
    }


def _month_means(days: Days) -> dict[str, dict[str, float]]:
    """{YYYY-MM: {key: mean over the days with a value}} for MEAN_KEYS"""
    values: dict[tuple[str, str], list[float]] = {}
    for day, v in days:
        for key in MEAN_KEYS:
            if v.get(key) is not None:
                values.setdefault((day[:7], key), []).append(v[key])
    means: dict[str, dict[str, float]] = {}
    for (month, key), vs in values.items():
        means.setdefault(month, {})[key] = fmean(vs)
    return means


def chart_data(
    selection: Selection,
    days: Days,
    charts: tuple[Chart, ...] = CHARTS,
    extra: dict[str, dict[str, float]] | None = None,
    titles: dict[str, str] | None = None,
) -> dict:
    """Monthly and (if any) daily chart views; short ranges preselect the daily view.

    extra: more values per row, keyed by month (YYYY-MM) or day (YYYY-MM-DD); titles: see chart_view.
    """
    months = selection.months[::-1]
    means = _month_means(days)
    extra = extra or {}
    rows = [{**m.values, **means.get(m.key, {}), **extra.get(m.key, {})} for m in months]
    views = {"month": chart_view([m.label for m in months], rows, charts, titles)}
    if days:
        views["day"] = chart_view([day_label(k) for k, _ in days], [{**v, **extra.get(k, {})} for k, v in days], charts, titles)
    daily = "day" in views and len(selection.months) <= DAILY_MAX_MONTHS
    return {"views": views, "default": "day" if daily else "month"}


def _scale(value: float | None, factor: float) -> float | None:
    return value * factor if value is not None else None


def gauge(meter: Meter, key: str, total: dict[str, float | None]) -> Gauge | None:
    value = total.get(meter.source or key)
    if meter.ref:
        value = _ratio(value, total.get(meter.ref))
    if value is None:
        return None
    fill = min(max((value - meter.lo) / (meter.hi - meter.lo), 0.0), 1.0)
    if meter.better is None:
        rating = "neutral"
    else:
        step = (meter.hi - meter.lo) / 3
        low, high = meter.bands or (meter.lo + step, meter.lo + 2 * step)
        level = (value >= low) + (value >= high)  # 0 below, 1 between, 2 above the bands
        rating = ("bad", "mid", "good")[level if meter.better == "high" else 2 - level]
    return Gauge(fill, rating, meter.caption.format(fmt(value, "pct")))


def kpis(total: dict[str, float | None]) -> list[Kpi]:
    return [
        Kpi(COLUMNS[k], total.get(k), gauge(KPI_METERS[k], k, total) if k in KPI_METERS else None)
        for k in KPI_KEYS
    ]


@dataclass(frozen=True)
class ReportValue:
    title: str
    value: float | None
    kind: str  # fmt kind
    unit: str
    note: str


def report_values(total: dict[str, float | None]) -> list[ReportValue]:
    """The few values of the shared report, in words for people who do not know the house"""

    def share(key: str, text: str) -> str:
        return f"{fmt(total[key], 'pct')} % {text}" if total.get(key) is not None else ""

    return [
        ReportValue("Solarstrom erzeugt", total.get("pv"), "kwh", "kWh", share("self_use", "davon selbst genutzt")),
        ReportValue("Strom verbraucht", total.get("house"), "kwh", "kWh", share("hp_share", "davon für die Wärmepumpe")),
        ReportValue("Autarkie", total.get("autarky"), "pct", "%", "des Verbrauchs ohne Strom aus dem Netz gedeckt"),
        ReportValue("Wärmepumpe", total.get("cop"), "ratio", "", "kWh Wärme aus 1 kWh Strom (Arbeitszahl)"),
    ]


def report_chart(selection: Selection) -> dict:
    """Solar yield per month. No daily values on purpose: the consumption per day shows when nobody is at home."""
    chart = Chart("Solarstrom pro Monat", ("pv",), bars=True)
    months = selection.months[::-1]
    return {"views": {"month": chart_view([m.label for m in months], [m.values for m in months], (chart,))}, "default": "month"}


def range_stats(
    selection: Selection, area_m2: float | None, price: float | None, plant_keys: tuple[str, ...] = ()
) -> tuple[list[StatCard], str]:
    """Averages use days with data, so incomplete months are not diluted. plant_keys: see charts()."""
    t = selection.total
    days, hp_days = selection.days.get("sax"), selection.days.get("vaillant")
    month_factor = 365.25 / 12

    def per_day(key: str, n: int | None) -> float | None:
        return _ratio(t.get(key), n)

    cards = [StatCard("Ø Stromverbrauch pro Tag", (
        Stat("mit Wärmepumpe", per_day("house", days), "dec", "kWh"),
        Stat("ohne Wärmepumpe", per_day("house_without_hp", days), "dec", "kWh"),
        Stat("Wärmepumpe", per_day("hp_el", hp_days), "dec", "kWh"),
    ))]
    if plant_keys:
        cards.append(StatCard("PV nach Anlage", tuple(
            Stat(column(key).label, t.get(key), "kwh", "kWh", _ratio(t.get(key), t.get("pv")))
            for key in ("pv_main", *plant_keys)
        ), "Summe im Zeitraum, Anteil an der PV-Erzeugung"))
    hp_el = t.get("hp_el")
    if hp_el:
        cards.append(StatCard("WP-Strom nach Nutzung", tuple(
            Stat(label, t.get(key), "kwh", "kWh", _ratio(t.get(key), hp_el))
            for label, key in HP_MODES
        ), "Summe im Zeitraum, Anteil am WP-Strom"))
    if price:
        monthly = month_factor * price
        period = " · ".join(
            f"{label} {fmt(_scale(t.get(key), price), 'eur')} €"
            for label, key in (("Netzbezug", "grid_import"), ("Verbrauch", "house"))
            if t.get(key) is not None
        )
        cards.append(StatCard("Ø Stromkosten pro Monat", (
            Stat("Netzbezug", _scale(per_day("grid_import", days), monthly), "eur", "€"),
            Stat("Hausverbrauch", _scale(per_day("house", days), monthly), "eur", "€"),
            Stat("davon Wärmepumpe", _scale(per_day("hp_el", hp_days), monthly), "eur", "€"),
        ), f"Im Zeitraum: {period}" if period else ""))
    if area_m2:
        cards.append(StatCard("Heizenergie pro m²", (
            Stat("WP-Strom", _scale(t.get("hp_el_heat"), 1 / area_m2), "dec", "kWh/m²"),
            Stat("Wärme erzeugt", _scale(t.get("hp_heat"), 1 / area_m2), "dec", "kWh/m²"),
        ), "Summe im Zeitraum, Heizen + Warmwasser, ohne Kühlung"))

    basis = [count_label(days or 0, "Tag", "Tage"), selection.range.label]
    if hp_days is not None and hp_days != days:
        basis.append(f"Wärmepumpe: {count_label(hp_days, 'Tag', 'Tage')}")
    if area_m2:
        basis.append(f"{fmt(area_m2)} m²")
    if price:
        basis.append(f"{_de(price, 2)} €/kWh ohne Grundgebühr")
    return cards, " · ".join(basis)


def _de(value: float, digits: int) -> str:
    return f"{value:,.{digits}f}".translate(str.maketrans(",.", ".,"))


def fmt(value: float | None, kind: str = "kwh") -> str:
    if value is None:
        return "–"
    if kind == "pct":
        return f"{value * 100:.0f}"
    if kind in ("ratio", "dec", "temp", "irr"):
        return _de(value, 1)
    if kind == "money":
        return _de(value, 2)
    return _de(value, 0)


def format_local(iso: str | None, tz: tzinfo) -> str:
    if not iso:
        return "nie"
    return datetime.fromisoformat(iso).astimezone(tz).strftime("%d.%m.%Y %H:%M")
