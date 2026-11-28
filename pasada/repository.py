"""All SQL lives here. Views and API endpoints call these functions."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from . import fares
from .db import rows


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


# ---------- users ----------

USER_FIELDS = "id, full_name, email, phone, role, created_at"


def list_users(conn, role: str | None = None, q: str | None = None) -> list[dict]:
    sql, args = f"SELECT {USER_FIELDS} FROM users WHERE 1=1", []
    if role:
        sql += " AND role = ?"
        args.append(role)
    if q:
        sql += " AND (full_name LIKE ? OR email LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    return rows(conn.execute(sql + " ORDER BY role, full_name", args))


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


def list_jeepneys(conn, operator_id: int | None = None) -> list[dict]:
    if operator_id:
        return rows(conn.execute(JEEPNEY_SELECT + " WHERE j.operator_id = ? ORDER BY r.code, j.plate_no", (operator_id,)))
    return rows(conn.execute(JEEPNEY_SELECT + " ORDER BY r.code, j.plate_no"))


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
        with conn:
            conn.execute("UPDATE jeepneys SET driver_id = NULL WHERE driver_id = ?", (driver_id,))
            conn.execute("UPDATE jeepneys SET driver_id = ? WHERE id = ?", (driver_id, jeepney_id))
    else:
        with conn:
            conn.execute("UPDATE jeepneys SET driver_id = NULL WHERE id = ?", (jeepney_id,))
    return dict(conn.execute(JEEPNEY_SELECT + " WHERE j.id = ?", (jeepney_id,)).fetchone())


def unassigned_drivers(conn) -> list[dict]:
    return rows(conn.execute(
        "SELECT id, full_name, email FROM users WHERE role = 'driver' "
        "AND id NOT IN (SELECT driver_id FROM jeepneys WHERE driver_id IS NOT NULL) ORDER BY full_name"))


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
    return "", []


def list_trips(conn, user: dict, route: str | None = None, date_from: str | None = None,
               date_to: str | None = None, source: str | None = None, limit: int = 200) -> list[dict]:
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
    args.append(max(1, min(int(limit), 1000)))
    return rows(conn.execute(TRIP_SELECT + " WHERE 1=1" + where + " ORDER BY t.trip_date DESC, t.departure_time DESC LIMIT ?", args))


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


def list_pipeline_runs(conn, limit: int = 10) -> list[dict]:
    return rows(conn.execute(
        "SELECT p.*, u.full_name AS run_by_name FROM pipeline_runs p LEFT JOIN users u ON u.id = p.run_by "
        "ORDER BY p.id DESC LIMIT ?", (limit,)))


def table_counts(conn) -> dict:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("users", "routes", "jeepneys", "trips", "pipeline_runs")}
