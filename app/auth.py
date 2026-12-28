from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from urllib.parse import urlsplit

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from .db import current_store, utcnow
from .settings import current_settings

bp = Blueprint("auth", __name__)

MAX_FAILURES = 5
FAILURE_WINDOW_SECONDS = 15 * 60
SHARE_DAYS = 30  # validity of a link to the shared report
PUBLIC_ENDPOINTS = {"auth.login", "views.sync_endpoint", "views.ingest_endpoint", "views.shared", "static"}


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf() -> None:
    sent, expected = request.form.get("csrf", ""), session.get("csrf", "")
    if not expected or not hmac.compare_digest(sent, expected):
        abort(400)


def redirect_back():
    """To the page the form was sent from"""
    same_site = urlsplit(request.referrer or "").netloc == request.host
    return redirect(request.referrer if same_site else url_for("views.index"), 303)


def require_login():
    if request.endpoint in PUBLIC_ENDPOINTS or session.get("auth"):
        return None
    return redirect(url_for("auth.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("auth"):
        return redirect(url_for("views.index"))

    error, status = None, 200
    if request.method == "POST":
        check_csrf()
        store = current_store()
        ip = request.remote_addr or "unknown"
        if store.login_failures(ip, FAILURE_WINDOW_SECONDS) >= MAX_FAILURES:
            error, status = "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.", 429
        elif check_password_hash(current_settings().password_hash, request.form.get("password", "")):
            session.clear()
            session.permanent = True
            session["auth"] = True
            return redirect(url_for("views.index"))
        else:
            store.add_login_failure(ip)
            time.sleep(1)
            error, status = "Falsches Passwort.", 401
    return render_template("login.html", error=error), status


@bp.post("/logout")
def logout():
    check_csrf()
    session.clear()
    return redirect(url_for("auth.login"))


def _share_hash(token: str) -> str:
    """Only the hash is stored, so the database does not give away working links. The token is random: no salt needed."""
    return hashlib.sha256(token.encode()).hexdigest()


def share_expiry(token: str) -> str | None:
    """UTC timestamp until which the link is valid; None if it is unknown, expired or revoked"""
    return current_store().shares().get(_share_hash(token))


def share_count() -> int:
    return len(current_store().shares())


@bp.post("/teilen")
def create_share():
    check_csrf()
    token = secrets.token_urlsafe(32)
    current_store().add_share(_share_hash(token), utcnow(-SHARE_DAYS * 24 * 3600))
    # Behind the proxy of the hoster the app may see plain http
    scheme = "https" if current_settings().cookie_secure else None
    flash(url_for("views.shared", token=token, _external=True, _scheme=scheme), "share")
    return redirect_back()


@bp.post("/teilen/beenden")
def revoke_shares():
    check_csrf()
    current_store().delete_shares()
    flash("Alle Freigaben sind beendet, die Links funktionieren nicht mehr.", "info")
    return redirect_back()
