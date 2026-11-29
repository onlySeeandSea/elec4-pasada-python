"""All SQL lives here. Views and API endpoints call these functions."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from . import fares
from .db import rows
from .pagination import Page, PageRequest, fetch_page


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


# ---------- users ----------

USER_FIELDS = "id, full_name, email, phone, role, created_at"


USER_ORDER = "role, full_name, id"


def _user_filter(role: str | None, q: str | None) -> tuple[str, list]:
    where, args = "WHERE 1=1", []
    if role:
        where += " AND role = ?"
        args.append(role)
    if q:
        where += " AND (full_name LIKE ? OR email LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    return where, args


def list_users(conn, role: str | None = None, q: str | None = None) -> list[dict]:
    where, args = _user_filter(role, q)
    return rows(conn.execute(f"SELECT {USER_FIELDS} FROM users {where} ORDER BY {USER_ORDER}", args))


def page_users(conn, request: PageRequest, role: str | None = None, q: str | None = None) -> Page:
    where, args = _user_filter(role, q)
    return fetch_page(conn, f"SELECT {USER_FIELDS} FROM users", where, args, USER_ORDER, request)


def get_user(conn, user_id: int) -> dict:
    row = conn.execute(f"SELECT {USER_FIELDS} FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise NotFound("User not found")
    return dict(row)


def find_user_by_email(conn, email: str):
    return conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()


def create_user(conn, user: dict, password_hash: str | None = None) -> dict:
    """`user` comes from validation.validate_user()."""
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO users (full_name, email, phone, role, password_hash) VALUES (?, ?, ?, ?, ?)",
                (user["full_name"], user["email"], user["phone"], user["role"],
                 password_hash or generate_password_hash(user["password"])),
            )
    except sqlite3.IntegrityError as exc:
        raise Conflict("An account with this email already exists") from exc
    return get_user(conn, cursor.lastrowid)


# ---------- routes ----------

def list_routes(conn, active_only: bool = False) -> list[dict]:
    since = (date.today() - timedelta(days=30)).isoformat()
    result = rows(conn.execute(
        """SELECT r.*,
                  (SELECT COUNT(*) FROM jeepneys j WHERE j.route_id = r.id) AS jeepneys,
                  (SELECT COUNT(*) FROM trips t WHERE t.route_id = r.id AND t.trip_date >= ?) AS trips_30d
           FROM routes r""" + (" WHERE r.active = 1" if active_only else "") + " ORDER BY r.distance_km",
        (since,)))
    for r in result:
        r["regular_fare"] = fares.regular_fare(r["distance_km"])
        r["discounted_fare"] = fares.discounted_fare(r["distance_km"])
    return result


def get_route(conn, route_id: int) -> dict:
    row = conn.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
    if row is None:
        raise NotFound("Route not found")
    return dict(row)


def create_route(conn, route: dict) -> dict:
    try:
        with conn:
            cursor = conn.execute("INSERT INTO routes (code, origin, destination, distance_km) VALUES (?, ?, ?, ?)",
                                  (route["code"], route["origin"], route["destination"], route["distance_km"]))
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"Route {route['code']} already exists") from exc
    return get_route(conn, cursor.lastrowid)


def set_route_active(conn, route_id: int, active: bool) -> dict:
    get_route(conn, route_id)
    with conn:
        conn.execute("UPDATE routes SET active = ? WHERE id = ?", (int(active), route_id))
    return get_route(conn, route_id)


# ---------- jeepneys ----------

JEEPNEY_SELECT = """
    SELECT j.*, r.code AS route_code, r.origin, r.destination, r.distance_km,
           o.full_name AS operator_name, d.full_name AS driver_name, d.email AS driver_email
    FROM jeepneys j JOIN routes r ON r.id = j.route_id JOIN users o ON o.id = j.operator_id
    LEFT JOIN users d ON d.id = j.driver_id"""


JEEPNEY_ORDER = "route_code, plate_no"


def _jeepney_filter(operator_id: int | None) -> tuple[str, list]:
    return ("WHERE j.operator_id = ?", [operator_id]) if operator_id else ("", [])


def list_jeepneys(conn, operator_id: int | None = None) -> list[dict]:
    where, args = _jeepney_filter(operator_id)
    return rows(conn.execute(f"{JEEPNEY_SELECT} {where} ORDER BY r.code, j.plate_no", args))


def page_jeepneys(conn, request: PageRequest, operator_id: int | None = None) -> Page:
    where, args = _jeepney_filter(operator_id)
    # ORDER BY applies to the outer query, so it names the selected columns, not the table aliases.
    return fetch_page(conn, f"SELECT * FROM ({JEEPNEY_SELECT} {where})", "", args, JEEPNEY_ORDER, request)


def jeepney_counts(conn, operator_id: int | None = None) -> dict:
    where, args = _jeepney_filter(operator_id)
    row = conn.execute(f"SELECT COUNT(*) AS units, SUM(j.driver_id IS NULL) AS no_driver FROM jeepneys j {where}", args).fetchone()
    return {"units": row["units"], "no_driver": row["no_driver"] or 0}


def jeepney_for_driver(conn, driver_id: int) -> dict | None:
    row = conn.execute(JEEPNEY_SELECT + " WHERE j.driver_id = ?", (driver_id,)).fetchone()
    return dict(row) if row else None


def assign_driver(conn, jeepney_id: int, driver_id: int | None) -> dict:
    if not conn.execute("SELECT 1 FROM jeepneys WHERE id = ?", (jeepney_id,)).fetchone():
        raise NotFound("Jeepney not found")
    if driver_id is not None:
        driver = conn.execute("SELECT role FROM users WHERE id = ?", (driver_id,)).fetchone()
        if driver is None or driver["role"] != "driver":
            raise Conflict("Choose a driver account")
        if conn.execute("SELECT 1 FROM vehicles WHERE driver_id = ? AND jeepney_id IS NULL", (driver_id,)).fetchone():
            raise Conflict("This driver already drives a tricycle, motorcycle taxi or car")
        with conn:
            conn.execute("UPDATE jeepneys SET driver_id = NULL WHERE driver_id = ?", (driver_id,))
            conn.execute("UPDATE jeepneys SET driver_id = ? WHERE id = ?", (driver_id, jeepney_id))
    else:
        with conn:
            conn.execute("UPDATE jeepneys SET driver_id = NULL WHERE id = ?", (jeepney_id,))
    from .bookings import sync_jeepney_vehicles   # the jeepney's special-trip unit follows its driver
    with conn:
        sync_jeepney_vehicles(conn)
    return dict(conn.execute(JEEPNEY_SELECT + " WHERE j.id = ?", (jeepney_id,)).fetchone())


def unassigned_drivers(conn) -> list[dict]:
    return rows(conn.execute(
        "SELECT id, full_name, email FROM users WHERE role = 'driver' "
        "AND id NOT IN (SELECT driver_id FROM jeepneys WHERE driver_id IS NOT NULL) "
        "AND id NOT IN (SELECT driver_id FROM vehicles WHERE driver_id IS NOT NULL AND jeepney_id IS NULL) ORDER BY full_name"))


# ---------- trips ----------

TRIP_SELECT = """
    SELECT t.*, j.plate_no, j.body_name, r.code AS route_code, r.origin, r.destination,
           d.full_name AS driver_name, (t.regular_pax + t.discounted_pax) AS passengers,
           ROUND(t.fare_collected - t.expected_fare, 2) AS variance
    FROM trips t JOIN jeepneys j ON j.id = t.jeepney_id JOIN routes r ON r.id = t.route_id
    JOIN users d ON d.id = t.driver_id"""


def trip_scope(user: dict) -> tuple[str, list]:
    """Drivers see their own trips, operators their jeepneys' trips, admins everything."""
    if user["role"] == "driver":
        return " AND t.driver_id = ?", [user["id"]]
    if user["role"] == "operator":
        return " AND j.operator_id = ?", [user["id"]]
    if user["role"] == "admin":
        return "", []
    return " AND 1 = 0", []   # passengers and any other role see no trips


TRIP_ORDER = "t.trip_date DESC, t.departure_time DESC, t.id DESC"


def _trip_filter(user: dict, route: str | None, date_from: str | None, date_to: str | None,
                 source: str | None) -> tuple[str, list]:
    where, args = trip_scope(user)
    if route:
        where += " AND r.code = ?"
        args.append(route)
    if date_from:
        where += " AND t.trip_date >= ?"
        args.append(date_from)
    if date_to:
        where += " AND t.trip_date <= ?"
        args.append(date_to)
    if source:
        where += " AND t.source = ?"
        args.append(source)
    return "WHERE 1=1" + where, args


def list_trips(conn, user: dict, route: str | None = None, date_from: str | None = None,
               date_to: str | None = None, source: str | None = None, limit: int = 200) -> list[dict]:
    where, args = _trip_filter(user, route, date_from, date_to, source)
    return rows(conn.execute(f"{TRIP_SELECT} {where} ORDER BY {TRIP_ORDER} LIMIT ?", [*args, max(1, min(int(limit), 1000))]))


def page_trips(conn, user: dict, request: PageRequest, route: str | None = None, date_from: str | None = None,
               date_to: str | None = None, source: str | None = None) -> Page:
    where, args = _trip_filter(user, route, date_from, date_to, source)
    order = "trip_date DESC, departure_time DESC, id DESC"
    return fetch_page(conn, f"SELECT * FROM ({TRIP_SELECT} {where})", "", args, order, request)


def create_trip(conn, driver: dict, trip: dict, weather, holidays) -> dict:
    """A driver logs one trip in the app (validated by validation.validate_trip)."""
    jeep = jeepney_for_driver(conn, driver["id"])
    if jeep is None:
        raise Conflict("You are not assigned to a jeepney yet. Ask the cooperative office.")
    expected = fares.expected_collection(jeep["distance_km"], trip["regular_pax"], trip["discounted_pax"])
    rain = weather.rain_for([trip["trip_date"]]).get(trip["trip_date"])
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO trips (trip_date, departure_time, jeepney_id, driver_id, route_id, regular_pax, "
                "discounted_pax, fare_collected, expected_fare, rain_mm, is_holiday, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'app')",
                (trip["trip_date"], trip["departure_time"], jeep["id"], driver["id"], jeep["route_id"],
                 trip["regular_pax"], trip["discounted_pax"], trip["fare_collected"], expected, rain,
                 int(holidays.is_holiday(trip["trip_date"]))),
            )
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"A trip for {jeep['plate_no']} at {trip['departure_time']} on {trip['trip_date']} is already logged") from exc
    return dict(conn.execute(TRIP_SELECT + " WHERE t.id = ?", (cursor.lastrowid,)).fetchone())


# ---------- dashboard ----------

def dashboard_stats(conn, user: dict, days: int = 14, today: str | None = None) -> dict:
    end = date.fromisoformat(today) if today else date.today()
    start = (end - timedelta(days=days - 1)).isoformat()
    where, args = trip_scope(user)
    base = "FROM trips t JOIN jeepneys j ON j.id = t.jeepney_id JOIN routes r ON r.id = t.route_id WHERE t.trip_date BETWEEN ? AND ?" + where
    params = [start, end.isoformat(), *args]
    totals = dict(conn.execute(
        "SELECT COUNT(*) AS trips, COALESCE(SUM(t.regular_pax + t.discounted_pax), 0) AS passengers, "
        "COALESCE(ROUND(SUM(t.fare_collected), 2), 0) AS collected, COALESCE(ROUND(SUM(t.expected_fare), 2), 0) AS expected, "
        "COALESCE(SUM(CASE WHEN t.fare_collected < t.expected_fare * 0.9 THEN 1 ELSE 0 END), 0) AS short_trips " + base,
        params).fetchone())
    daily_rows = {r["trip_date"]: dict(r) for r in conn.execute(
        "SELECT t.trip_date, COUNT(*) AS trips, SUM(t.regular_pax + t.discounted_pax) AS passengers, "
        "ROUND(SUM(t.fare_collected), 2) AS collected, MAX(t.rain_mm) AS rain_mm " + base + " GROUP BY t.trip_date",
        params)}
    daily = []
    for i in range(days):  # fill days with no trips so the chart has no gaps
        day = (end - timedelta(days=days - 1 - i)).isoformat()
        daily.append(daily_rows.get(day, {"trip_date": day, "trips": 0, "passengers": 0, "collected": 0, "rain_mm": None}))
    by_route = rows(conn.execute(
        "SELECT r.code, r.origin, r.destination, COUNT(*) AS trips, SUM(t.regular_pax + t.discounted_pax) AS passengers, "
        "ROUND(SUM(t.fare_collected), 2) AS collected " + base + " GROUP BY r.id ORDER BY collected DESC LIMIT 10",
        params))
    totals["collection_rate"] = round(totals["collected"] / totals["expected"] * 100, 1) if totals["expected"] else 0
    counts = {r["role"]: r["n"] for r in conn.execute("SELECT role, COUNT(*) AS n FROM users GROUP BY role")}
    fleet = dict(conn.execute("SELECT COUNT(*) AS jeepneys, COUNT(driver_id) AS with_driver FROM jeepneys"
                              + (" WHERE operator_id = ?" if user["role"] == "operator" else ""),
                              [user["id"]] if user["role"] == "operator" else []).fetchone())
    return {"start": start, "end": end.isoformat(), "days": days, "totals": totals, "daily": daily,
            "by_route": by_route, "users": counts, "fleet": fleet}


RUN_SELECT = "SELECT p.*, u.full_name AS run_by_name FROM pipeline_runs p LEFT JOIN users u ON u.id = p.run_by"


def list_pipeline_runs(conn, limit: int = 10) -> list[dict]:
    return rows(conn.execute(RUN_SELECT + " ORDER BY p.id DESC LIMIT ?", (limit,)))


def page_pipeline_runs(conn, request: PageRequest) -> Page:
    return fetch_page(conn, RUN_SELECT, "", [], "p.id DESC", request)


def table_counts(conn) -> dict:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("users", "routes", "jeepneys", "trips", "boundaries", "pipeline_runs")}


# ---------- boundaries and online payments ----------

BOUNDARY_SELECT = """
    SELECT b.*, j.plate_no, j.body_name, r.code AS route_code, r.origin, r.destination,
           d.full_name AS driver_name, d.email AS driver_email, o.full_name AS operator_name
    FROM boundaries b JOIN jeepneys j ON j.id = b.jeepney_id JOIN routes r ON r.id = j.route_id
    JOIN users d ON d.id = b.driver_id JOIN users o ON o.id = b.operator_id"""


def boundary_scope(user: dict) -> tuple[str, list]:
    """Drivers see their own boundaries, operators their jeepneys', admins all of them."""
    if user["role"] == "driver":
        return " AND b.driver_id = ?", [user["id"]]
    if user["role"] == "operator":
        return " AND b.operator_id = ?", [user["id"]]
    if user["role"] == "admin":
        return "", []
    return " AND 1 = 0", []


def sync_boundaries(conn) -> int:
    """Create the boundary owed for every jeepney-day that has trips (safe to run again: one per day)."""
    cur = conn.execute("""
        INSERT OR IGNORE INTO boundaries (jeepney_id, driver_id, operator_id, work_date, amount)
        SELECT t.jeepney_id, MIN(t.driver_id), j.operator_id, t.trip_date, j.boundary_rate
        FROM trips t JOIN jeepneys j ON j.id = t.jeepney_id
        GROUP BY t.jeepney_id, t.trip_date""")
    return cur.rowcount


def _boundary_filter(conn, user: dict, status: str | None) -> tuple[str, list]:
    sync_boundaries(conn)
    conn.commit()
    where, args = boundary_scope(user)
    if status in ("paid", "unpaid"):
        where += " AND b.status = ?"
        args.append(status)
    return "WHERE 1 = 1" + where, args


def list_boundaries(conn, user: dict, status: str | None = None, limit: int = 200) -> list[dict]:
    where, args = _boundary_filter(conn, user, status)
    return rows(conn.execute(f"{BOUNDARY_SELECT} {where} ORDER BY b.work_date DESC, j.plate_no LIMIT ?",
                             [*args, max(1, min(int(limit), 1000))]))


def page_boundaries(conn, user: dict, request: PageRequest, status: str | None = None) -> Page:
    where, args = _boundary_filter(conn, user, status)
    return fetch_page(conn, f"SELECT * FROM ({BOUNDARY_SELECT} {where})", "", args, "work_date DESC, plate_no, id", request)


def boundary_totals(conn, user: dict) -> dict:
    where, args = boundary_scope(user)
    row = conn.execute(f"""
        SELECT COUNT(*) AS days,
               COALESCE(SUM(CASE WHEN b.status = 'paid' THEN b.amount END), 0) AS paid,
               COALESCE(SUM(CASE WHEN b.status = 'unpaid' THEN b.amount END), 0) AS unpaid,
               COALESCE(SUM(CASE WHEN b.status = 'unpaid' THEN 1 END), 0) AS unpaid_days,
               COALESCE(SUM(CASE WHEN b.method = 'xendit' THEN 1 END), 0) AS paid_online
        FROM boundaries b WHERE 1 = 1{where}""", args).fetchone()
    return dict(row)


def get_boundary(conn, boundary_id: int) -> dict:
    row = conn.execute(BOUNDARY_SELECT + " WHERE b.id = ?", (boundary_id,)).fetchone()
    if not row:
        raise NotFound("Boundary not found")
    return dict(row)


ONLINE_SELECT = """
    SELECT p.*, b.work_date, b.receipt_no, j.plate_no
    FROM online_payments p JOIN boundaries b ON b.id = p.boundary_id JOIN jeepneys j ON j.id = b.jeepney_id"""


def list_online_payments(conn, driver_id: int | None = None, status: str | None = None, limit: int = 50) -> list[dict]:
    where, args = "", []
    if driver_id:
        where += " AND p.driver_id = ?"
        args.append(driver_id)
    if status:
        where += " AND p.status = ?"
        args.append(status)
    args.append(max(1, min(int(limit), 500)))
    return rows(conn.execute(ONLINE_SELECT + " WHERE 1 = 1" + where + " ORDER BY p.id DESC LIMIT ?", args))


def find_online_payment(conn, external_id: str) -> dict | None:
    row = conn.execute(ONLINE_SELECT + " WHERE p.external_id = ?", (str(external_id),)).fetchone()
    return dict(row) if row else None


def open_checkout(conn, boundary_id: int, amount: float, now_iso: str) -> dict | None:
    """A checkout still open for the same boundary and amount, so pressing Pay twice reuses it."""
    row = conn.execute("""
        SELECT * FROM online_payments
        WHERE boundary_id = ? AND status = 'pending' AND amount = ? AND checkout_url IS NOT NULL
          AND (expires_at IS NULL OR expires_at > ?)
        ORDER BY id DESC LIMIT 1""", (boundary_id, amount, now_iso)).fetchone()
    return dict(row) if row else None


def create_online_payment(conn, boundary_id: int, driver_id: int, external_id: str, amount: float) -> None:
    with conn:
        conn.execute("INSERT INTO online_payments (boundary_id, driver_id, external_id, amount) VALUES (?, ?, ?, ?)",
                     (boundary_id, driver_id, external_id, amount))


def attach_invoice(conn, external_id: str, invoice_id: str, checkout_url: str, expires_at: str | None) -> None:
    with conn:
        conn.execute("UPDATE online_payments SET invoice_id = ?, checkout_url = ?, expires_at = ?, updated_at = datetime('now') "
                     "WHERE external_id = ?", (invoice_id, checkout_url, expires_at, external_id))


def set_online_status(conn, external_id: str, status: str, note: str | None = None) -> None:
    with conn:
        conn.execute("UPDATE online_payments SET status = ?, note = COALESCE(?, note), updated_at = datetime('now') "
                     "WHERE external_id = ?", (status, note, external_id))


def complete_online_payment(conn, external_id: str, paid_amount: float, channel: str | None, invoice_id: str,
                            paid_at: str) -> dict:
    """Mark the boundary paid once Xendit confirmed it. A second call changes nothing.

    Returns {"status": ..., "receipt_no": ..., "duplicate": bool}.
    """
    with conn:  # one transaction
        online = find_online_payment(conn, external_id)
        if online is None:
            raise NotFound("Online payment not found")
        if online["status"] in ("paid", "review"):
            return {"status": online["status"], "receipt_no": online["receipt_no"], "duplicate": True}
        boundary = conn.execute("SELECT * FROM boundaries WHERE id = ?", (online["boundary_id"],)).fetchone()
        if round(paid_amount, 2) != round(online["amount"], 2):
            note = f"Xendit reported {paid_amount:.2f}, expected {online['amount']:.2f}"
        elif boundary["status"] == "paid":
            note = f"Paid online, but the boundary was already paid ({boundary['method']}, {boundary['receipt_no']})"
        else:
            note = None
        if note:
            conn.execute("UPDATE online_payments SET status = 'review', note = ?, updated_at = datetime('now') WHERE external_id = ?",
                         (note, external_id))
            return {"status": "review", "receipt_no": None, "duplicate": False}
        tail = "".join(ch for ch in invoice_id if ch.isalnum())[-6:].upper()
        receipt_no = f"BR-{paid_at[:10].replace('-', '')}-{tail}"
        conn.execute("UPDATE boundaries SET status = 'paid', method = 'xendit', receipt_no = ?, reference = ?, paid_at = ? WHERE id = ?",
                     (receipt_no, invoice_id, paid_at, boundary["id"]))
        conn.execute("UPDATE online_payments SET status = 'paid', channel = ?, updated_at = datetime('now') WHERE external_id = ?",
                     (channel, external_id))
        return {"status": "paid", "receipt_no": receipt_no, "duplicate": False}
