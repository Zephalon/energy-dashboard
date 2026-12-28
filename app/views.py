from __future__ import annotations

import hmac
from datetime import date
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, jsonify, render_template, request, url_for

from . import auth, certificate, climate, forecast, metrics, plants, solar, sync
from .db import current_store
from .settings import current_settings

bp = Blueprint("views", __name__)
LABELS = {**sync.LABELS, plants.SOURCE: plants.LABEL}


def _sync_info(settings, store) -> list[dict]:
    tz = ZoneInfo(settings.timezone)
    states = store.states()
    reported = [plants.SOURCE] * (plants.SOURCE in states)  # sent by the bridge, not fetched
    return [
        {
            "label": LABELS[source],
            "success": metrics.format_local(states[source]["last_success"] if source in states else None, tz),
            "error": states[source]["last_error"] if source in states else None,
        }
        for source in [*settings.sources, *reported]
    ]


def _range_url(endpoint: str, selected: metrics.DateRange) -> str:
    first, last = selected.iso
    return url_for(endpoint, **{"from": first, "to": last})


def _require_token(expected: str | None, supplied: str | None) -> None:
    """Answers like an unknown address, so nobody learns that there is something to guess."""
    if not expected or not hmac.compare_digest((supplied or "").encode(), expected.encode()):
        abort(404)


def _ranges(keys: list[str], today: date) -> tuple[metrics.DateRange, metrics.DateRange]:
    """(selectable range, default range); keys: months with data, newest first"""
    bounds = metrics.selectable_range(keys, today)
    return bounds, metrics.default_range(keys, current=today.isoformat()[:7]).clamp(bounds)


def _select(store, selected: metrics.DateRange) -> metrics.Selection:
    return metrics.select(metrics.build_months(*store.monthly(*selected.iso), LABELS, within=selected), selected)


def _certificate(settings, store, pv_mode: str | None = None) -> certificate.Certificate | None:
    return certificate.build(
        store.daily("0000", "9999"), sync.complete_before(settings, store), settings.house_area_m2,
        "sax" in settings.sources, pv_mode,
    )


@bp.get("/teilen/<token>")
def shared(token: str):
    """Short report for anyone with a valid link, see auth.create_share. Everything else stays behind the login."""
    expires = auth.share_expiry(token)
    if not expires:
        return render_template("share_invalid.html"), 404
    settings, store = current_settings(), current_store()
    until = metrics.format_local(expires, ZoneInfo(settings.timezone))
    keys = [m.key for m in metrics.build_months(*store.monthly(), LABELS)]
    if not keys:
        return render_template("share.html", selection=None, until=until)
    _, selected = _ranges(keys, sync.local_today(settings))
    selection = _select(store, selected)
    return render_template(
        "share.html",
        until=until,
        selection=selection,
        values=metrics.report_values(selection.total),
        chart=metrics.report_chart(selection),
        cert=_certificate(settings, store),
    )


@bp.get("/")
def index():
    settings, store = current_settings(), current_store()
    context = {
        "groups": metrics.GROUPS,
        "sync_info": _sync_info(settings, store),
        "weather": "dwd" in settings.sources,
    }
    months = metrics.build_months(*store.monthly(), LABELS)
    if not months:
        return render_template("months.html", selection=None, **context)

    keys = [m.key for m in months]
    today = sync.local_today(settings)
    bounds, default = _ranges(keys, today)
    recent = metrics.recent_range(today).clamp(bounds)
    if request.args.get("days") == str(metrics.RECENT_DAYS):
        selected = recent
    else:
        selected = metrics.resolve_range(bounds, request.args.get("from"), request.args.get("to"), default)
    selection = _select(store, selected)
    plant_keys = tuple(sorted(key for key in selection.total if key.startswith(plants.PREFIX)))
    measured = store.daily(*selected.iso)
    days = metrics.build_days(measured, selected.first, selected.last)
    # Short ranges list their days in the table, newest first like the months; rows: (label, values, title, link)
    if selected.days <= metrics.TABLE_MAX_DAYS:
        table = {"label": "Tag", "rows": [(metrics.day_label(key), values, "", None) for key, values in reversed(days)]}
    else:
        table = {"label": "Monat", "rows": [
            (m.label, m.values, m.coverage, _range_url("views.index", selected.month(m.key))) for m in selection.months
        ]}
    # Weather normals: the same calendar days of the reference years before the selection
    normals = climate.normals(store.daily("0000", "9999"), str(selected.first.year)) if context["weather"] else None
    stats, stats_basis = metrics.range_stats(selection, settings.house_area_m2, settings.electricity_price, plant_keys)
    return render_template(
        "months.html",
        selection=selection,
        bounds=bounds,
        presets=[
            (url_for("views.index"), f"Letzte {metrics.DEFAULT_MONTHS} Monate", selected == default),
            (url_for("views.index", days=metrics.RECENT_DAYS), f"Letzte {metrics.RECENT_DAYS} Tage", selected == recent),
        ],
        table=table,
        kpis=metrics.kpis(selection.total),
        chart=metrics.chart_data(
            selection,
            days,
            metrics.charts(context["weather"], bool(normals), plant_keys),
            climate.chart_rows(normals, measured, selected.first, selected.last) if normals else None,
            normals.titles if normals else None,
        ),
        normals=normals,
        weather_cmp=climate.compare(normals, measured) if normals else [],
        smooth_days=climate.SMOOTH_DAYS,
        hdd_base=climate.HDD_BASE,
        stats=stats,
        stats_basis=stats_basis,
        plants_from=metrics.day_label(store.first_day(plants.SOURCE)) if plant_keys else None,
        plant_names=[plants.label(key) for key in plant_keys],
        **context,
    )


@bp.get("/prognosen")
def forecast_page():
    settings, store = current_settings(), current_store()
    context = {"sync_info": _sync_info(settings, store), "has_location": "dwd" in settings.sources}
    # All months with recorded house data are selectable here, earlier periods may contain the coldest days.
    # Weather-only months (DWD backfill) are skipped, they hold nothing to fit the models to.
    months = [m for m in metrics.build_months(*store.monthly(), LABELS, display_from="") if m.days.keys() & sync.MEASURED]
    if not months:
        return render_template("prognosen.html", model=None, **context)

    keys = [m.key for m in months]
    today = sync.local_today(settings)
    bounds, default = _ranges(keys, today)
    selected = metrics.resolve_range(bounds, request.args.get("from"), request.args.get("to"), default)
    complete = sync.complete_before(settings, store)
    measured = store.daily(*selected.iso)
    points = forecast.points(measured, complete)
    model = forecast.fit(points)
    context.update(
        selected=selected,
        bounds=bounds,
        presets=[(url_for("views.forecast_page"), "Standard", selected == default)],
        points=points,
        model=model,
        min_days=forecast.MIN_HEATING_DAYS,
        min_heat_kwh=metrics.fmt(forecast.MIN_HEAT_KWH),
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
    year = certificate.typical_year(store.daily("0000", "9999"), complete, "sax" in settings.sources, measured)
    if year:
        context.update(year=year, year_stats=certificate.year_stats(year), year_chart=certificate.year_chart(year))
    return render_template("prognosen.html", **context)


@bp.get("/energieausweis")
def certificate_page():
    settings, store = current_settings(), current_store()
    today = sync.local_today(settings)
    has_pv = "sax" in settings.sources
    cert = _certificate(settings, store, request.args.get("pv"))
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


@bp.post("/ingest")
def ingest_endpoint():
    """Meter readings of the solar plants from the bridge, see plants.py."""
    settings, store = current_settings(), current_store()
    _require_token(settings.ingest_token, request.headers.get(plants.TOKEN_HEADER))
    try:
        readings = plants.parse(request.get_json(silent=True))
    except ValueError:
        abort(400)
    day = sync.local_today(settings).isoformat()
    store.begin_sync(plants.SOURCE)
    added = store.add_readings(plants.SOURCE, day, readings)
    store.finish_sync(plants.SOURCE)
    return jsonify(day=day, added=added)


def _sync_messages(results: dict[str, str]) -> list[tuple[str, str]]:
    """(category, text) pairs that sum up the results of sync.run."""
    if results.get("status") == "busy":
        return [("info", "Es läuft bereits eine Synchronisation.")]
    outcomes = (
        ("ok", "info", "Aktualisiert: {}."),
        ("fresh", "info", "Übersprungen, da in der letzten Stunde schon abgefragt: {}."),
        ("error", "error", "Fehlgeschlagen: {}. Details am Ende der Seite."),
    )
    messages = []
    for prefix, category, text in outcomes:
        labels = [LABELS[source] for source, result in results.items() if result.startswith(prefix)]
        if labels:
            messages.append((category, text.format(", ".join(labels))))
    return messages


@bp.post("/sync")
def manual_sync():
    """Button in the profile menu; needs the login instead of the token."""
    auth.check_csrf()
    for category, text in _sync_messages(sync.run(current_settings(), current_store(), max_age=sync.MANUAL_MAX_AGE)):
        flash(text, category)
    return auth.redirect_back()


@bp.get("/sync")
def sync_endpoint():
    """Für externe Scheduler (z. B. cron-job.org). Optional ?from=YYYY-MM für Backfill."""
    settings = current_settings()
    _require_token(settings.sync_token, request.headers.get("X-Sync-Token") or request.args.get("token"))

    start = None
    if request.args.get("from"):
        try:
            start = date.fromisoformat(f"{request.args['from']}-01")
        except ValueError:
            abort(400)
    sources = request.args.getlist("source") or None
    return jsonify(sync.run(settings, current_store(), sources=sources, start=start))
