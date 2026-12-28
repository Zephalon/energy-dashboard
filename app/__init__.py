from __future__ import annotations

import logging
import os
from datetime import timedelta

from flask import Flask

from . import auth, metrics, views
from .db import Store
from .settings import Settings, load_settings

CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'"
)


def _security_headers(response):
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or load_settings()
    settings.require_web()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=settings.secret_key,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=settings.cookie_secure,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        # Static files are cached long; url_for adds a version so changed files are fetched again.
        # Fonts get no version: theme.css loads them by plain relative URL and the preload links must match it.
        # To replace a font, rename its file.
        SEND_FILE_MAX_AGE_DEFAULT=timedelta(days=365),
    )

    @app.url_defaults
    def _static_version(endpoint, values):
        if endpoint != "static" or "filename" not in values or values["filename"].startswith("fonts/"):
            return
        try:
            values.setdefault("v", int(os.stat(os.path.join(app.static_folder, values["filename"])).st_mtime))
        except OSError:
            pass  # missing file: leave the URL as is, the request will 404
    app.extensions["settings"] = settings
    app.extensions["store"] = Store(settings.db_path)

    app.register_blueprint(auth.bp)
    app.register_blueprint(views.bp)
    app.before_request(auth.require_login)
    app.after_request(_security_headers)
    app.jinja_env.globals["csrf_token"] = auth.csrf_token
    app.jinja_env.globals["share_count"] = auth.share_count
    app.jinja_env.globals["share_days"] = auth.SHARE_DAYS
    app.jinja_env.globals["count_label"] = metrics.count_label
    app.jinja_env.globals["app_title"] = settings.app_title
    app.jinja_env.globals["rating_labels"] = metrics.RATING_LABELS
    app.jinja_env.filters["fmt"] = metrics.fmt
    return app
