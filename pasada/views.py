"""Web pages (server-rendered with Jinja templates)."""
from __future__ import annotations

import json
from datetime import date

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash

from . import boundary_payments, bookings, fares, repository as repo, rides
from .config import ROOT
from .auth import login_required, roles_required, sign_in, sign_out
from .db import get_db
from .pagination import read_page
from .pipeline import run_pipeline
from .services.payments import PaymentError
from .pipeline.stages import AcquireStage, CleanStage, DeduplicateStage, EnrichStage, ReportStage, StoreStage, ValidateStage
from .validation import ROLES, ValidationError, validate_route, validate_trip, validate_user

views = Blueprint("views", __name__)

STAGES = [AcquireStage, CleanStage, ValidateStage, DeduplicateStage, EnrichStage, StoreStage, ReportStage]


@views.app_template_global()
def page_url(number: int, anchor: str = "") -> str:
    """The current page's address with ?page= changed and every other filter kept (route, dates, status...)."""
    args = request.args.to_dict()
    args.pop("page", None)
    if number > 1:
        args["page"] = number
    return url_for(request.endpoint, **(request.view_args or {}), **args) + (f"#{anchor}" if anchor else "")


@views.app_context_processor
def nav_flags():
    """Drivers of a tricycle, motorcycle taxi or car have no jeepney: hide jeepney-only pages in the menu."""
    if g.get("user") and g.user["role"] == "driver":
        return {"has_jeepney": repo.jeepney_for_driver(get_db(), g.user["id"]) is not None}
    return {"has_jeepney": False}


@views.app_errorhandler(404)
def not_found(_exc):
    if request.path.startswith("/api/"):
        return {"error": "Endpoint not found"}, 404
    return render_template("error.html", title="Page not found", message="That page does not exist."), 404


# ---------- log in / sign up ----------

@views.route("/", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("views.dashboard"))
    form, errors, tab = {}, {}, request.args.get("tab", "login")
    if request.method == "POST":
        form = request.form.to_dict()
        if form.get("action") == "register":
            tab = "register"
            try:
                role = form.get("role") if form.get("role") in ("driver", "passenger") else "passenger"
                user = repo.create_user(get_db(), validate_user({**form, "role": role}, allow_roles=("driver", "passenger")))
                sign_in(user)
                flash(f"Welcome, {user['full_name']}. Your {role} account is ready.", "ok")
                return redirect(url_for("views.dashboard"))
            except ValidationError as exc:
                errors = exc.errors
            except repo.Conflict as exc:
                errors = {"email": str(exc)}
        else:
            row = repo.find_user_by_email(get_db(), form.get("email", ""))
            if row and check_password_hash(row["password_hash"], form.get("password", "")):
                sign_in(row)
                target = request.args.get("next", "")
                return redirect(target if target.startswith("/") and not target.startswith("//") else url_for("views.dashboard"))
            errors = {"password": "Incorrect email or password"}
    return render_template("login.html", form=form, errors=errors, tab=tab)


@views.post("/logout")
def logout():
    sign_out()
    flash("You are logged out.", "ok")
    return redirect(url_for("views.login"))


# ---------- dashboard ----------

@views.get("/dashboard")
@login_required
def dashboard():
    db = get_db()
    if g.user["role"] == "passenger":
        speedup = current_app.config["SIMULATION_SPEEDUP"]
        mine = bookings.page_bookings(db, g.user, read_page(request.args, per_page=10), speedup=speedup)
        active = next(iter(bookings.list_bookings(db, g.user, status="active", limit=1)), None)
        return render_template("passenger.html", rides=mine, active=active)
    if g.user["role"] == "driver":
        jeep = repo.jeepney_for_driver(db, g.user["id"])
        if jeep is None and bookings.vehicle_for_driver(db, g.user["id"]):
            return redirect(url_for("views.driver_rides"))
        trips = repo.list_trips(db, g.user, limit=15)
        return render_template("driver.html", jeep=jeep, trips=trips, today=date.today().isoformat(), form={}, errors={},
                               fare=(fares.regular_fare(jeep["distance_km"]), fares.discounted_fare(jeep["distance_km"])) if jeep else None,
                               **_driver_boundaries(db))
    days = int(request.args.get("days", 14))
    stats = repo.dashboard_stats(db, g.user, max(7, min(days, 60)))
    return render_template("dashboard.html", stats=stats, days=stats["days"])


@views.post("/trips/new")
@roles_required("driver")
def log_trip():
    db = get_db()
    form = request.form.to_dict()
    try:
        trip = repo.create_trip(db, g.user, validate_trip(form), current_app.extensions["weather"], current_app.extensions["holidays"])
        short = trip["fare_collected"] < trip["expected_fare"] * 0.9
        flash(f"Trip logged: {trip['departure_time']} on {trip['trip_date']}, {trip['passengers']} passengers. "
              f"Expected fare ₱{trip['expected_fare']:,.2f}" + (". Collected is more than 10% below that." if short else "."),
              "warn" if short else "ok")
        return redirect(url_for("views.dashboard"))
    except ValidationError as exc:
        errors = exc.errors
    except repo.Conflict as exc:
        errors = {"departure_time": str(exc)}
    jeep = repo.jeepney_for_driver(db, g.user["id"])
    return render_template("driver.html", jeep=jeep, trips=repo.list_trips(db, g.user, limit=15), today=date.today().isoformat(),
                           form=form, errors=errors,
                           fare=(fares.regular_fare(jeep["distance_km"]), fares.discounted_fare(jeep["distance_km"])) if jeep else None,
                           **_driver_boundaries(db)), 400


def _driver_boundaries(db) -> dict:
    unpaid = repo.list_boundaries(db, g.user, status="unpaid", limit=10)
    return {"unpaid_boundaries": unpaid, "payments_on": current_app.extensions["payments"].enabled}


# ---------- boundaries (online payment with Xendit, test mode) ----------

@views.get("/boundaries")
@roles_required("admin", "operator", "driver")
def boundaries():
    db = get_db()
    status = request.args.get("status") or None
    payments = current_app.extensions["payments"]
    return render_template("boundaries.html", boundaries=repo.page_boundaries(db, g.user, read_page(request.args), status=status),
                           totals=repo.boundary_totals(db, g.user), status=status, payments=payments,
                           online=repo.list_online_payments(db, driver_id=g.user["id"] if g.user["role"] == "driver" else None,
                                                            status="review" if g.user["role"] != "driver" else None, limit=20))


@views.post("/boundaries/<int:boundary_id>/pay")
@roles_required("driver")
def pay_boundary(boundary_id: int):
    try:
        checkout = boundary_payments.start_checkout(get_db(), current_app.extensions["payments"], g.user, boundary_id,
                                                     url_for("views.boundary_return", _external=True))
    except repo.NotFound:
        flash("That boundary does not exist.", "error")
        return redirect(url_for("views.boundaries"))
    except (boundary_payments.CheckoutRefused, PaymentError) as exc:
        flash(str(exc), "error")
        return redirect(url_for("views.boundaries"))
    return redirect(checkout["checkout_url"])


def _confirm_and_flash(ref: str, cancelled: bool = False):
    online = repo.find_online_payment(get_db(), ref)
    if online is None or online["driver_id"] != g.user["id"]:
        flash("That payment was not found.", "error")
        return
    try:
        result = boundary_payments.confirm(get_db(), current_app.extensions["payments"], ref)
    except (PaymentError, boundary_payments.CheckoutRefused) as exc:
        flash(f"Could not check the payment with Xendit: {exc}", "error")
        return
    if result["status"] == "paid":
        flash(f"Boundary paid. Receipt {result['receipt_no']}.", "ok")
    elif result["status"] == "review":
        flash("Xendit received a payment that does not match this boundary. The cooperative office will check it.", "warn")
    elif result["status"] == "expired":
        flash("That checkout expired. Press Pay boundary online to start a new one.", "warn")
    elif cancelled:
        flash("The online payment was cancelled or did not go through. Nothing was charged.", "warn")
    else:
        flash("Xendit has not confirmed the payment yet. Press Check payment in a moment.", "warn")


@views.get("/boundaries/return")
@roles_required("driver")
def boundary_return():
    ref = request.args.get("ref", "")
    _confirm_and_flash(ref, cancelled=request.args.get("cancelled") == "1")
    return redirect(url_for("views.boundaries"))


@views.post("/boundaries/check/<ref>")
@roles_required("driver")
def check_boundary_payment(ref: str):
    _confirm_and_flash(ref)
    return redirect(url_for("views.boundaries"))


# ---------- trips ----------

@views.get("/trips")
@roles_required("admin", "operator", "driver")
def trips():
    a = request.args
    db = get_db()
    result = repo.page_trips(db, g.user, read_page(a, per_page=25), a.get("route") or None, a.get("from") or None,
                             a.get("to") or None, a.get("source") or None)
    return render_template("trips.html", trips=result, routes=repo.list_routes(db), args=a)


# ---------- routes and fares ----------

@views.route("/routes", methods=["GET", "POST"])
@login_required
def routes():
    db = get_db()
    form, errors = {}, {}
    if request.method == "POST":
        if g.user["role"] != "admin":
            flash("Only admins can change routes.", "error")
            return redirect(url_for("views.routes"))
        if "toggle" in request.form:
            route = repo.set_route_active(db, int(request.form["toggle"]), request.form.get("active") == "1")
            flash(f"Route {route['code']} is now {'active' if route['active'] else 'suspended'}.", "ok")
            return redirect(url_for("views.routes"))
        form = request.form.to_dict()
        try:
            route = repo.create_route(db, validate_route(form))
            flash(f"Added route {route['code']}.", "ok")
            return redirect(url_for("views.routes"))
        except ValidationError as exc:
            errors = exc.errors
        except repo.Conflict as exc:
            errors = {"code": str(exc)}
    return render_template("routes.html", routes=repo.list_routes(db), form=form, errors=errors)


@views.get("/fares")
def fare_table():
    km = request.args.get("km", "")
    result = None
    try:
        if km:
            result = {"km": float(km), "regular": fares.regular_fare(float(km)), "discounted": fares.discounted_fare(float(km))}
    except ValueError:
        flash("Enter a distance greater than 0 km.", "error")
    return render_template("fares.html", matrix=fares.fare_matrix(40), result=result, km=km, rules=fares)


# ---------- jeepneys ----------

@views.route("/jeepneys", methods=["GET", "POST"])
@roles_required("admin", "operator")
def jeepneys():
    db = get_db()
    if request.method == "POST":
        if g.user["role"] != "admin":
            flash("Only admins can assign drivers.", "error")
        else:
            driver = request.form.get("driver_id") or None
            try:
                jeep = repo.assign_driver(db, int(request.form["jeepney_id"]), int(driver) if driver else None)
                flash(f"{jeep['plate_no']} now has {jeep['driver_name'] or 'no driver'}.", "ok")
            except (repo.NotFound, repo.Conflict) as exc:
                flash(str(exc), "error")
        return redirect(url_for("views.jeepneys", page=request.args.get("page")) + "#list")
    operator = g.user["id"] if g.user["role"] == "operator" else None
    return render_template("jeepneys.html", jeepneys=repo.page_jeepneys(db, read_page(request.args), operator),
                           counts=repo.jeepney_counts(db, operator), free_drivers=repo.unassigned_drivers(db))


# ---------- accounts ----------

@views.route("/accounts", methods=["GET", "POST"])
@roles_required("admin")
def accounts():
    db = get_db()
    form, errors = {}, {}
    if request.method == "POST":
        form = request.form.to_dict()
        try:
            user = repo.create_user(db, validate_user(form))
            flash(f"Created {user['role']} account for {user['full_name']}.", "ok")
            return redirect(url_for("views.accounts", role=user["role"]))
        except ValidationError as exc:
            errors = exc.errors
        except repo.Conflict as exc:
            errors = {"email": str(exc)}
    role = request.args.get("role") if request.args.get("role") in ROLES else None
    return render_template("accounts.html", users=repo.page_users(db, read_page(request.args, per_page=25), role, request.args.get("q")), role=role,
                           q=request.args.get("q", ""), form=form, errors=errors, roles=ROLES)


# ---------- pipeline ----------

@views.route("/pipeline", methods=["GET", "POST"])
@roles_required("admin")
def pipeline():
    db = get_db()
    result = None
    if request.method == "POST":
        cfg = current_app.config
        result = run_pipeline(db, cfg["RAW_DIR"], cfg["REJECTS_DIR"], current_app.extensions["weather"],
                              current_app.extensions["holidays"], run_by=g.user["id"], today=cfg.get("TODAY"))
        if result["status"] == "success":
            s = result["stats"]
            flash(f"Pipeline finished: {s.get('rows_stored', 0)} new trips stored, {len(result['rejected'])} rows set aside.", "ok")
        else:
            flash(f"Pipeline stopped: {result['error']}", "error")
    runs = repo.page_pipeline_runs(db, read_page(request.args, per_page=10))
    latest = repo.list_pipeline_runs(db, limit=1)
    for run in [*runs, *latest]:
        run["log"] = json.loads(run["stage_log"] or "{}")
    last = latest[0] if latest else None
    return render_template("pipeline.html", runs=runs, last=last, result=result,
                           stages=[(cls.name, cls.description) for cls in STAGES])


# ---------- rides: booking, tracking, driver console, live map ----------

def _map_settings() -> dict:
    cfg = current_app.config
    return {"style": cfg["MAP_STYLE_URL"], "poll": cfg["TRACKING_POLL_SECONDS"],
            "center": [cfg["LONGITUDE"], cfg["LATITUDE"]], "types": rides.VEHICLE_TYPES, "speedup": cfg["SIMULATION_SPEEDUP"]}


@views.get("/book")
@roles_required("passenger")
def book():
    active = next(iter(bookings.list_bookings(get_db(), g.user, status="active", limit=1,
                                              speedup=current_app.config["SIMULATION_SPEEDUP"])), None)
    if active:
        flash("You already have a ride in progress.", "warn")
        return redirect(url_for("views.ride", booking_id=active["id"]))
    from .services.routing import LANDMARKS
    return render_template("book.html", landmarks=LANDMARKS, map=_map_settings())


@views.get("/bookings/<int:booking_id>")
@login_required
def ride(booking_id: int):
    db = get_db()
    try:
        booking = bookings.detail(db, booking_id, g.user, current_app.config["SIMULATION_SPEEDUP"])
    except repo.NotFound:
        return render_template("error.html", title="Ride not found", message="That ride does not exist or is not yours."), 404
    vehicle = bookings.vehicle_for_driver(db, g.user["id"]) if g.user["role"] == "driver" else None
    return render_template("ride.html", booking=booking, vehicle=vehicle, map=_map_settings())


@views.get("/rides")
@roles_required("driver")
def driver_rides():
    db = get_db()
    vehicle = bookings.vehicle_for_driver(db, g.user["id"])
    current = next(iter(bookings.list_bookings(db, g.user, status="active", limit=1,
                                               speedup=current_app.config["SIMULATION_SPEEDUP"])), None)
    history = bookings.page_bookings(db, g.user, read_page(request.args, per_page=10), status="past")
    return render_template("rides.html", vehicle=vehicle, current=current, history=history, map=_map_settings(),
                           jeep=repo.jeepney_for_driver(db, g.user["id"]))


@views.get("/live")
@roles_required("admin", "operator")
def live():
    db = get_db()
    return render_template("live.html", active=bookings.list_bookings(db, g.user, status="active", limit=50,
                                                                      speedup=current_app.config["SIMULATION_SPEEDUP"]),
                           map=_map_settings())


# ---------- docs pages ----------

@views.get("/architecture")
def architecture():
    # The same standalone page that is kept in the repository as docs/architecture.html.
    return current_app.response_class((ROOT / "docs" / "architecture.html").read_text(encoding="utf-8"), mimetype="text/html")


@views.get("/compare")
def compare():
    return render_template("compare.html")
