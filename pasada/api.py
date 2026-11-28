"""REST API (JSON). Uses the same session cookie as the web pages."""
from __future__ import annotations

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.security import check_password_hash

from . import fares, repository as repo
from .auth import login_required, roles_required, sign_in, sign_out
from .db import get_db
from .pipeline import run_pipeline
from .validation import ROLES, ValidationError, validate_route, validate_trip, validate_user

api = Blueprint("api", __name__)


def body() -> dict:
    data = request.get_json(silent=True)
    if data is None and request.data:
        raise ValidationError({"body": "Send valid JSON"})
    return data or {}


@api.errorhandler(ValidationError)
def _invalid(exc):
    return jsonify(error="Please fix the highlighted fields", details=exc.errors), 400


@api.errorhandler(repo.NotFound)
def _not_found(exc):
    return jsonify(error=str(exc)), 404


@api.errorhandler(repo.Conflict)
def _conflict(exc):
    return jsonify(error=str(exc)), 409


@api.errorhandler(404)
def _no_endpoint(_exc):
    return jsonify(error="Endpoint not found"), 404


@api.errorhandler(405)
def _bad_method(_exc):
    return jsonify(error="Method not allowed"), 405


@api.errorhandler(500)
def _server_error(_exc):
    return jsonify(error="Something went wrong on the server"), 500


@api.get("/health")
def health():
    return jsonify(status="ok", service="pasada")


# ---------- auth ----------

@api.post("/auth/register")
def register():
    user = validate_user({**body(), "role": "driver"}, allow_roles=("driver",))
    created = repo.create_user(get_db(), user)
    sign_in(created)
    return jsonify(user=created), 201


@api.post("/auth/login")
def login():
    data = body()
    row = repo.find_user_by_email(get_db(), str(data.get("email", "")))
    if row is None or not check_password_hash(row["password_hash"], str(data.get("password", ""))):
        return jsonify(error="Incorrect email or password"), 401
    sign_in(row)
    return jsonify(user=repo.get_user(get_db(), row["id"]))


@api.post("/auth/logout")
def logout():
    sign_out()
    return "", 204


@api.get("/me")
@login_required
def me():
    return jsonify(user=g.user, jeepney=repo.jeepney_for_driver(get_db(), g.user["id"]) if g.user["role"] == "driver" else None)


# ---------- users ----------

@api.get("/users")
@roles_required("admin")
def users():
    role = request.args.get("role")
    if role and role not in ROLES:
        raise ValidationError({"role": f"must be one of {', '.join(ROLES)}"})
    return jsonify(users=repo.list_users(get_db(), role, request.args.get("q")))


@api.post("/users")
@roles_required("admin")
def create_user():
    return jsonify(user=repo.create_user(get_db(), validate_user(body()))), 201


# ---------- routes and fares ----------

@api.get("/routes")
def routes():
    return jsonify(routes=repo.list_routes(get_db(), active_only=request.args.get("active") == "1"))


@api.post("/routes")
@roles_required("admin")
def create_route():
    return jsonify(route=repo.create_route(get_db(), validate_route(body()))), 201


@api.put("/routes/<int:route_id>")
@roles_required("admin")
def update_route(route_id: int):
    data = body()
    if "active" not in data:
        raise ValidationError({"active": "send true or false"})
    return jsonify(route=repo.set_route_active(get_db(), route_id, bool(data["active"])))


@api.get("/fare")
def fare():
    try:
        km = float(request.args.get("km", ""))
        return jsonify(km=km, regular=fares.regular_fare(km), discounted=fares.discounted_fare(km))
    except ValueError:
        raise ValidationError({"km": "send a distance greater than 0, like ?km=12.5"})


# ---------- jeepneys ----------

@api.get("/jeepneys")
@roles_required("admin", "operator")
def jeepneys():
    operator = g.user["id"] if g.user["role"] == "operator" else None
    return jsonify(jeepneys=repo.list_jeepneys(get_db(), operator))


@api.put("/jeepneys/<int:jeepney_id>/driver")
@roles_required("admin")
def assign_driver(jeepney_id: int):
    driver_id = body().get("driver_id")
    return jsonify(jeepney=repo.assign_driver(get_db(), jeepney_id, int(driver_id) if driver_id else None))


# ---------- trips ----------

@api.get("/trips")
@login_required
def trips():
    a = request.args
    return jsonify(trips=repo.list_trips(get_db(), g.user, a.get("route"), a.get("from"), a.get("to"),
                                         a.get("source"), int(a.get("limit", 200))))


@api.post("/trips")
@roles_required("driver")
def create_trip():
    trip = repo.create_trip(get_db(), g.user, validate_trip(body()),
                            current_app.extensions["weather"], current_app.extensions["holidays"])
    return jsonify(trip=trip), 201


@api.get("/stats")
@roles_required("admin", "operator")
def stats():
    days = max(1, min(int(request.args.get("days", 14)), 90))
    return jsonify(repo.dashboard_stats(get_db(), g.user, days, request.args.get("today")))


# ---------- pipeline ----------

@api.post("/pipeline/run")
@roles_required("admin")
def pipeline_run():
    cfg = current_app.config
    result = run_pipeline(get_db(), cfg["RAW_DIR"], cfg["REJECTS_DIR"], current_app.extensions["weather"],
                          current_app.extensions["holidays"], run_by=g.user["id"], today=cfg.get("TODAY"))
    return jsonify(result), (201 if result["status"] == "success" else 500)


@api.get("/pipeline/runs")
@roles_required("admin")
def pipeline_runs():
    return jsonify(runs=repo.list_pipeline_runs(get_db()))


# ---------- external data ----------

@api.get("/holidays/<int:year>")
def holidays(year: int):
    if not 2000 <= year <= 2100:
        raise ValidationError({"year": "must be between 2000 and 2100"})
    service = current_app.extensions["holidays"]
    data = service.holidays(year)
    return jsonify(year=year, source=service.source, holidays=data)
