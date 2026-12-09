from __future__ import annotations

import hmac
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, jsonify, render_template, request, url_for

from . import certificate, climate, forecast, metrics, solar, sync
from .db import current_store
from .settings import current_settings

bp = Blueprint("views", __name__)


def _sync_info(settings, store) -> list[dict]:
    tz = ZoneInfo(settings.timezone)
    states = store.states()
    return [
        {
            "label": sync.LABELS[source],
            "success": metrics.format_local(states[source]["last_success"] if source in states else None, tz),
            "error": states[source]["last_error"] if source in states else None,
        }
        for source in settings.sources
    ]


@bp.get("/")
def index():
    settings, store = current_settings(), current_store()
    context = {
        "pv_factor": settings.pv_correction_factor,
        "groups": metrics.GROUPS,
        "sync_info": _sync_info(settings, store),
        "weather": "dwd" in settings.sources,
    }
    months = metrics.build_months(*store.monthly(), sync.LABELS, settings.pv_correction_factor)
    if not months:
        return render_template("months.html", selection=None, **context)

    keys = [m.key for m in months]
    today = sync.local_today(settings)
    default = metrics.default_range(keys, current=today.isoformat()[:7])
    start, end = metrics.resolve_range(keys, request.args.get("from"), request.args.get("to"), default)
    selection = metrics.select(months, start, end, settings.pv_correction_factor)
    # Daily chart view without the running (incomplete) day
    first, last = metrics.month_days(start, end)
    last = min(last, today - timedelta(days=1))
    measured = store.daily(first.isoformat(), last.isoformat())
    days = metrics.build_days(measured, first, last, settings.pv_correction_factor)
    # Weather normals: the same calendar days of the reference years before the selection
    normals = climate.normals(store.daily("0000", "9999"), start[:4]) if context["weather"] else None
    stats, stats_basis = metrics.range_stats(selection, settings.house_area_m2, settings.electricity_price)
    return render_template(
        "months.html",
        selection=selection,
        months=months,
        range_from=start,
        range_to=end,
        is_default=(start, end) == default,
        default_months=metrics.DEFAULT_MONTHS,
        kpis=metrics.kpis(selection.total),
        chart=metrics.chart_data(
            selection,
            days,
            metrics.charts(context["weather"], bool(normals)),
            climate.chart_rows(normals, measured, first, last) if normals else None,
            normals.titles if normals else None,
        ),
        normals=normals,
        weather_cmp=climate.compare(normals, measured) if normals else [],
        smooth_days=climate.SMOOTH_DAYS,
        hdd_base=climate.HDD_BASE,
        stats=stats,
        stats_basis=stats_basis,
        **context,
    )


@bp.get("/prognosen")
def forecast_page():
    settings, store = current_settings(), current_store()
    context = {"sync_info": _sync_info(settings, store), "has_location": "dwd" in settings.sources}
    # All months with recorded house data are selectable here, earlier periods may contain the coldest days.
    # Weather-only months (DWD backfill) are skipped, they hold nothing to fit the models to.
    months = [m for m in metrics.build_months(*store.monthly(), sync.LABELS, display_from="") if m.days.keys() & sync.MEASURED]
    if not months:
        return render_template("prognosen.html", model=None, **context)

    keys = [m.key for m in months]
    today = sync.local_today(settings).isoformat()
    default = metrics.default_range(keys, current=today[:7])
    start, end = metrics.resolve_range(keys, request.args.get("from"), request.args.get("to"), default)
    complete = sync.complete_before(settings, store)
    measured = store.daily(*(d.isoformat() for d in metrics.month_days(start, end)))
    points = forecast.points(measured, complete)
    model = forecast.fit(points)
    context.update(
        months=months,
        range_from=start,
        range_to=end,
        is_default=(start, end) == default,
        points=points,
        model=model,
        min_days=forecast.MIN_HEATING_DAYS,
        min_heat_kwh=metrics.fmt(forecast.MIN_HEAT_KWH),
        span=metrics.span_label(start, end),
        pv_min_days=solar.MIN_MONTH_DAYS,
    )
    if model:
        rows = forecast.curve(model)
        context.update(
            stats=forecast.stats(model),
            table=forecast.table(rows, settings.electricity_price),
            chart=forecast.chart_data(points, rows),
            cop_chart=forecast.cop_chart_data(points, rows),
        )
    # Typical year: models fitted to the selected range, applied to all DWD weather years
    pv_factor = settings.pv_correction_factor if "sax" in settings.sources else None
    year = certificate.typical_year(store.daily("0000", "9999"), complete, pv_factor, measured)
    if year:
        context.update(year=year, year_stats=certificate.year_stats(year), year_chart=certificate.year_chart(year))
    return render_template("prognosen.html", **context)


@bp.get("/energieausweis")
def certificate_page():
    settings, store = current_settings(), current_store()
    today = sync.local_today(settings)
    has_pv = "sax" in settings.sources
    cert = certificate.build(
        store.daily("0000", "9999"), sync.complete_before(settings, store), settings.house_area_m2,
        settings.pv_correction_factor if has_pv else None, request.args.get("pv"),
    )
    context = {
        "sync_info": _sync_info(settings, store),
        "cert": cert,
        "today": metrics.day_label(today.isoformat()),
        "min_days": forecast.MIN_HEATING_DAYS,
        "weather_years": certificate.WEATHER_YEARS,
    }
    if cert:
        renewables = ["Umweltwärme (Wärmepumpe)"] + ["Photovoltaik"] * has_pv
        context.update(
            # Master data comes from the environment only, missing values show as "–"
            building=[
                ("Gebäudetyp", settings.building_type),
                ("Adresse", settings.building_address),
                ("Baujahr Gebäude", settings.building_year),
                ("Baujahr Wärmeerzeuger", settings.heating_year),
                ("Anzahl Wohnungen", settings.building_units),
                ("Bezugsfläche", f"{metrics.fmt(cert.area)} m²"),
                ("Wesentlicher Energieträger", "Strom (Wärmepumpe)"),
                ("Erneuerbare Energien", ", ".join(renewables)),
            ],
            has_pv=has_pv,
            pv_options=[
                (url_for("views.certificate_page", pv=key), label, cert.pv_mode == key)
                for key, label in ((None, "Ohne PV"), *cert.pv_modes)
            ],
            stats=certificate.stats(cert, settings.electricity_price),
            method=certificate.method_stats(cert),
            primary_factor=certificate.PRIMARY_FACTOR,
            co2_factor=certificate.CO2_FACTOR,
        )
    return render_template("energieausweis.html", **context)


@bp.get("/sync")
def sync_endpoint():
    """Für externe Scheduler (z. B. cron-job.org). Optional ?from=YYYY-MM für Backfill."""
    settings = current_settings()
    supplied = request.headers.get("X-Sync-Token") or request.args.get("token", "")
    if not settings.sync_token or not hmac.compare_digest(supplied, settings.sync_token):
        abort(404)

    start = None
    if request.args.get("from"):
        try:
            start = date.fromisoformat(f"{request.args['from']}-01")
        except ValueError:
            abort(400)
    sources = request.args.getlist("source") or None
    return jsonify(sync.run(settings, current_store(), sources=sources, start=start))
