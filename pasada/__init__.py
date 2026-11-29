"""Pasada: trip logs, fares and boundary checks for a Pangasinan jeepney cooperative."""
from __future__ import annotations

import logging
from datetime import date

from flask import Flask

from .config import Config
from .db import close_db, connect


def create_app(overrides: dict | None = None, weather=None, holidays=None, payments=None, routing=None, places=None) -> Flask:
    """Application factory. Tests pass overrides and fake API services."""
    from werkzeug.middleware.proxy_fix import ProxyFix

    from .services.external import HolidayService, WeatherService
    from .services.payments import XenditClient
    from .services.routing import PlaceSearch, RoutingService

    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    app.extensions["weather"] = weather or WeatherService(
        app.config["WEATHER_API_URL"], app.config["LATITUDE"], app.config["LONGITUDE"], timeout=app.config["HTTP_TIMEOUT"])
    app.extensions["holidays"] = holidays or HolidayService(app.config["HOLIDAY_API_URL"], timeout=app.config["HTTP_TIMEOUT"])

    app.extensions["payments"] = payments or XenditClient(app.config["XENDIT_SECRET_KEY"], app.config["XENDIT_API_URL"])
    app.extensions["routing"] = routing or RoutingService(
        app.config["OSRM_URL"], app.config["ORS_API_URL"], app.config["ORS_API_KEY"], timeout=app.config["HTTP_TIMEOUT"] + 2)
    app.extensions["places"] = places or PlaceSearch(app.config["NOMINATIM_URL"], timeout=app.config["HTTP_TIMEOUT"] + 2)
    # Render sits in front of the app: trust its X-Forwarded-Proto/Host so return links use https.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

    app.teardown_appcontext(close_db)

    from .api import api
    from .auth import load_current_user
    from .views import views

    app.before_request(load_current_user)
    app.register_blueprint(views)
    app.register_blueprint(api, url_prefix="/api")

    @app.template_filter("peso")
    def peso(value):
        return f"₱{float(value or 0):,.2f}"

    @app.template_filter("nice_date")
    def nice_date(value):
        if not value:
            return "—"
        d = date.fromisoformat(str(value)[:10])
        return f"{d.strftime('%b')} {d.day}, {d.year}"

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    # Load the sample data the first time the app starts with an empty database.
    if app.config.get("AUTO_SEED", True) and app.config["DATABASE"] != ":memory:":
        from .seed import seed_if_empty
        conn = connect(app.config["DATABASE"])
        result = seed_if_empty(conn, app.config["RAW_DIR"])
        if result:
            app.logger.info("Loaded sample data: %s", result)
        conn.close()

    return app
