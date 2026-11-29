"""Booking a ride and tracking it live: the database side.

Flow:  requested --(driver accepts)--> accepted --(passenger picked up)--> on_trip --> completed
       requested / accepted --(passenger, driver or admin cancels)--> cancelled

Tracking is either
  "gps"        the driver's phone sends its position (POST /api/vehicles/me/location), or
  "simulated"  for class demos: the server works out where the vehicle would be from the time
               the simulation started; no background job is needed, so it works on Render's free plan.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import geo, rides
from .db import rows
from .pagination import Page, PageRequest, fetch_page
from .repository import NotFound
from .rides import RideError, VEHICLE_TYPES
from .validation import ValidationError, clean_text

REQUEST_TIMEOUT = timedelta(minutes=20)
SEARCH_RADIUS_KM = 15
TRAIL_LIMIT = 300


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


# ---------- vehicles ----------

VEHICLE_SELECT = """
    SELECT v.*, d.full_name AS driver_name, o.full_name AS operator_name
    FROM vehicles v LEFT JOIN users d ON d.id = v.driver_id LEFT JOIN users o ON o.id = v.operator_id"""


def sync_jeepney_vehicles(conn) -> None:
    """Every jeepney can also take special-trip bookings: keep a vehicles row in step with it."""
    conn.execute("""
        INSERT OR IGNORE INTO vehicles (vehicle_type, plate_no, label, seats, driver_id, operator_id, jeepney_id, status)
        SELECT 'jeepney', plate_no, body_name, capacity, NULL, operator_id, id, 'offline' FROM jeepneys""")
    conn.execute("UPDATE vehicles SET driver_id = NULL WHERE jeepney_id IS NOT NULL")
    conn.execute("""
        UPDATE vehicles SET driver_id = (SELECT j.driver_id FROM jeepneys j WHERE j.id = vehicles.jeepney_id)
        WHERE jeepney_id IS NOT NULL""")


def vehicle_for_driver(conn, driver_id: int) -> dict | None:
    row = conn.execute(VEHICLE_SELECT + " WHERE v.driver_id = ?", (driver_id,)).fetchone()
    return dict(row) if row else None


def set_vehicle_status(conn, driver: dict, status: str) -> dict:
    if status not in ("available", "offline"):
        raise ValidationError({"status": "must be available or offline"})
    vehicle = _driver_vehicle(conn, driver)
    if vehicle["status"] == "busy":
        raise RideError("Finish or cancel your current ride first.")
    conn.execute("UPDATE vehicles SET status = ? WHERE id = ?", (status, vehicle["id"]))
    conn.commit()
    return vehicle_for_driver(conn, driver["id"])


def _driver_vehicle(conn, driver: dict) -> dict:
    vehicle = vehicle_for_driver(conn, driver["id"])
    if vehicle is None:
        raise RideError("You have no vehicle yet. Ask the cooperative office to assign one.", 409)
    return vehicle


def validate_location(data: dict) -> dict:
    errors, out = {}, {}
    for field, low, high in (("lat", -90, 90), ("lng", -180, 180), ("heading", 0, 360)):
        value = data.get(field)
        if value in (None, "") and field == "heading":
            out[field] = None
            continue
        try:
            number = float(value)
            if not low <= number <= high:
                raise ValueError
            out[field] = number
        except (TypeError, ValueError):
            errors[field] = f"must be a number from {low} to {high}"
    if not errors and not geo.in_service_area(out["lng"], out["lat"]):
        errors["lat"] = "This position is outside the cooperative's service area in Pangasinan"
    if errors:
        raise ValidationError(errors)
    return out


def update_location(conn, driver: dict, data: dict, now: datetime | None = None) -> dict:
    """A driver's phone reports where it is. Also records the trail of an active GPS-tracked booking."""
    now = now or utcnow()
    point = validate_location(data)
    vehicle = _driver_vehicle(conn, driver)
    active = conn.execute("SELECT * FROM bookings WHERE vehicle_id = ? AND status IN ('accepted', 'on_trip')",
                          (vehicle["id"],)).fetchone()
    heading = point["heading"]
    if heading is None and vehicle["lat"] is not None:
        moved = geo.haversine_m([vehicle["lng"], vehicle["lat"]], [point["lng"], point["lat"]])
        heading = geo.bearing_deg([vehicle["lng"], vehicle["lat"]], [point["lng"], point["lat"]]) if moved > 3 else vehicle["heading"]
    conn.execute("UPDATE vehicles SET lat = ?, lng = ?, heading = ?, location_at = ?, location_source = 'gps' WHERE id = ?",
                 (point["lat"], point["lng"], heading, iso(now), vehicle["id"]))
    if active:
        if active["tracking"] == "simulated":
            conn.execute("UPDATE bookings SET tracking = 'gps', sim_started_at = NULL WHERE id = ?", (active["id"],))
        elif active["tracking"] == "none":
            conn.execute("UPDATE bookings SET tracking = 'gps' WHERE id = ?", (active["id"],))
        conn.execute("INSERT INTO trail_points (booking_id, lat, lng, heading, recorded_at) VALUES (?, ?, ?, ?, ?)",
                     (active["id"], point["lat"], point["lng"], heading, iso(now)))
        conn.execute("""DELETE FROM trail_points WHERE booking_id = ? AND id NOT IN
                        (SELECT id FROM trail_points WHERE booking_id = ? ORDER BY id DESC LIMIT ?)""",
                     (active["id"], active["id"], TRAIL_LIMIT))
    conn.commit()
    return {"vehicle": vehicle_for_driver(conn, driver["id"]), "booking_id": active["id"] if active else None}


# ---------- creating a booking ----------

def validate_place(data, field: str) -> dict:
    if not isinstance(data, dict):
        raise ValidationError({field: "Choose a place on the map or from the list"})
    name = clean_text(data.get("name"))[:80] or "Pinned location"
    try:
        lat, lng = float(data.get("lat")), float(data.get("lng"))
    except (TypeError, ValueError):
        raise ValidationError({field: "Choose a place on the map or from the list"})
    if not geo.in_service_area(lng, lat):
        raise ValidationError({field: "Pasada only serves Pangasinan for now; pick a place inside the map area"})
    return {"name": name, "lat": round(lat, 6), "lng": round(lng, 6)}


def validate_trip_request(data: dict) -> dict:
    errors = {}
    pickup = dropoff = None
    try:
        pickup = validate_place(data.get("pickup"), "pickup")
    except ValidationError as exc:
        errors.update(exc.errors)
    try:
        dropoff = validate_place(data.get("dropoff"), "dropoff")
    except ValidationError as exc:
        errors.update(exc.errors)
    try:
        passengers = int(data.get("passengers") or 1)
        if not 1 <= passengers <= 40:
            raise ValueError
    except (TypeError, ValueError):
        errors["passengers"] = "must be a whole number from 1 to 40"
        passengers = 1
    if pickup and dropoff and geo.haversine_m([pickup["lng"], pickup["lat"]], [dropoff["lng"], dropoff["lat"]]) < 150:
        errors["dropoff"] = "Drop-off must be at least 150 m from the pickup"
    if errors:
        raise ValidationError(errors)
    return {"pickup": pickup, "dropoff": dropoff, "passengers": passengers}


def estimate(routing, data: dict) -> dict:
    """Route and fares for every vehicle type (nothing is saved)."""
    trip = validate_trip_request(data)
    route = routing.route([trip["pickup"]["lng"], trip["pickup"]["lat"]], [trip["dropoff"]["lng"], trip["dropoff"]["lat"]])
    return {**trip, "route": route, "quotes": rides.quotes(route["distance_km"], route["duration_min"], trip["passengers"])}


def create_booking(conn, passenger: dict, routing, data: dict, now: datetime | None = None) -> dict:
    now = now or utcnow()
    vehicle_type = data.get("vehicle_type")
    if vehicle_type not in VEHICLE_TYPES:
        raise ValidationError({"vehicle_type": "Choose jeepney, tricycle, motorcycle or car"})
    if conn.execute("SELECT 1 FROM bookings WHERE passenger_id = ? AND status IN ('requested', 'accepted', 'on_trip')",
                    (passenger["id"],)).fetchone():
        raise RideError("You already have a ride in progress. Finish or cancel it first.")
    quote_data = estimate(routing, data)
    quote = next(q for q in quote_data["quotes"] if q["vehicle_type"] == vehicle_type)
    if not quote["available"]:
        raise ValidationError({"vehicle_type": quote["reason"]})
    route, pickup, dropoff = quote_data["route"], quote_data["pickup"], quote_data["dropoff"]
    cur = conn.execute("""
        INSERT INTO bookings (passenger_id, vehicle_type, passengers, pickup_name, pickup_lat, pickup_lng,
            dropoff_name, dropoff_lat, dropoff_lng, distance_km, duration_min, fare, route_path, route_source, requested_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (passenger["id"], vehicle_type, quote_data["passengers"], pickup["name"], pickup["lat"], pickup["lng"],
         dropoff["name"], dropoff["lat"], dropoff["lng"], route["distance_km"], quote["minutes"], quote["fare"],
         json.dumps(route["path"]), route["source"], iso(now)))
    conn.commit()
    return get_booking(conn, cur.lastrowid)


# ---------- reading bookings ----------

BOOKING_SELECT = """
    SELECT b.*, p.full_name AS passenger_name, d.full_name AS driver_name,
           v.plate_no, v.label AS vehicle_label, v.lat AS vehicle_lat, v.lng AS vehicle_lng,
           v.heading AS vehicle_heading, v.location_at AS vehicle_location_at, v.operator_id
    FROM bookings b JOIN users p ON p.id = b.passenger_id
    LEFT JOIN users d ON d.id = b.driver_id LEFT JOIN vehicles v ON v.id = b.vehicle_id"""


def get_booking(conn, booking_id: int) -> dict:
    row = conn.execute(BOOKING_SELECT + " WHERE b.id = ?", (booking_id,)).fetchone()
    if row is None:
        raise NotFound("Booking not found")
    return dict(row)


def can_view(conn, booking: dict, user: dict) -> bool:
    role = user["role"]
    if role == "admin":
        return True
    if role == "passenger":
        return booking["passenger_id"] == user["id"]
    if role == "operator":
        return booking["operator_id"] == user["id"]
    if role == "driver":
        if booking["driver_id"] == user["id"]:
            return True
        vehicle = vehicle_for_driver(conn, user["id"])
        return bool(vehicle and booking["status"] == "requested" and booking["vehicle_type"] == vehicle["vehicle_type"])
    return False


def expire_old_requests(conn, now: datetime | None = None) -> int:
    cutoff = iso((now or utcnow()) - REQUEST_TIMEOUT)
    cur = conn.execute("""UPDATE bookings SET status = 'cancelled', cancelled_at = ?,
                          cancel_reason = 'No driver accepted within 20 minutes'
                          WHERE status = 'requested' AND requested_at < ?""", (iso(now or utcnow()), cutoff))
    if cur.rowcount:
        conn.commit()
    return cur.rowcount


def advance_all(conn, now: datetime, speedup: float) -> None:
    """Bring every simulated ride up to date (lists show the right status without opening each ride)."""
    for b in rows(conn.execute("SELECT * FROM bookings WHERE tracking = 'simulated' AND status IN ('accepted', 'on_trip')")):
        advance(conn, b, now, speedup)


def _booking_filter(conn, user: dict, status: str | None, now: datetime | None, speedup: float | None) -> tuple[str, list]:
    expire_old_requests(conn, now)
    if speedup:
        advance_all(conn, now or utcnow(), speedup)
    where, args = " WHERE 1 = 1", []
    role = user["role"]
    if role == "passenger":
        where += " AND b.passenger_id = ?"
        args.append(user["id"])
    elif role == "driver":
        where += " AND b.driver_id = ?"
        args.append(user["id"])
    elif role == "operator":
        where += " AND v.operator_id = ?"
        args.append(user["id"])
    if status == "active":
        where += " AND b.status IN ('requested', 'accepted', 'on_trip')"
    elif status == "past":
        where += " AND b.status IN ('completed', 'cancelled')"
    elif status in rides.STATUSES:
        where += " AND b.status = ?"
        args.append(status)
    return where, args


def list_bookings(conn, user: dict, status: str | None = None, limit: int = 50, now: datetime | None = None,
                  speedup: float | None = None) -> list[dict]:
    where, args = _booking_filter(conn, user, status, now, speedup)
    args.append(max(1, min(int(limit), 200)))
    return [summary(b) for b in rows(conn.execute(BOOKING_SELECT + where + " ORDER BY b.requested_at DESC, b.id DESC LIMIT ?", args))]


def page_bookings(conn, user: dict, request: PageRequest, status: str | None = None, now: datetime | None = None,
                  speedup: float | None = None) -> Page:
    where, args = _booking_filter(conn, user, status, now, speedup)
    return fetch_page(conn, f"SELECT * FROM ({BOOKING_SELECT}{where})", "", args, "requested_at DESC, id DESC",
                      request, convert=lambda r: summary(dict(r)))


def open_requests(conn, driver: dict, now: datetime | None = None) -> list[dict]:
    """Requests a driver could accept: same vehicle type, nearest pickup first, within 15 km when we know where they are."""
    expire_old_requests(conn, now)
    vehicle = vehicle_for_driver(conn, driver["id"])
    if vehicle is None:
        return []
    found = []
    for b in rows(conn.execute(BOOKING_SELECT + " WHERE b.status = 'requested' AND b.vehicle_type = ? ORDER BY b.id",
                               (vehicle["vehicle_type"],))):
        item = summary(b)
        if vehicle["lat"] is not None:
            km = geo.haversine_m([vehicle["lng"], vehicle["lat"]], [b["pickup_lng"], b["pickup_lat"]]) / 1000
            if km > SEARCH_RADIUS_KM:
                continue
            item["pickup_away_km"] = round(km, 1)
        found.append(item)
    return sorted(found, key=lambda b: b.get("pickup_away_km", 0))


def summary(b: dict) -> dict:
    """A booking without its long paths (for lists)."""
    return {k: b[k] for k in (
        "id", "status", "vehicle_type", "passengers", "passenger_id", "driver_id", "pickup_name", "dropoff_name", "distance_km", "duration_min",
        "fare", "passenger_name", "driver_name", "plate_no", "vehicle_label", "requested_at", "accepted_at",
        "completed_at", "cancelled_at", "cancel_reason", "tracking", "route_source")} | {
        "label": VEHICLE_TYPES[b["vehicle_type"]]["label"]}


def detail(conn, booking_id: int, user: dict, speedup: float, now: datetime | None = None) -> dict:
    """Everything the tracking page needs, with the vehicle's current position."""
    now = now or utcnow()
    expire_old_requests(conn, now)
    booking = get_booking(conn, booking_id)
    if not can_view(conn, booking, user):
        raise NotFound("Booking not found")
    live = advance(conn, booking, now, speedup)
    booking = get_booking(conn, booking_id)
    approach = json.loads(booking["approach_path"] or "[]")
    trip = json.loads(booking["route_path"])
    trail = rows(conn.execute("SELECT lat, lng FROM trail_points WHERE booking_id = ? ORDER BY id", (booking_id,)))
    out = summary(booking) | {
        "pickup": {"name": booking["pickup_name"], "lat": booking["pickup_lat"], "lng": booking["pickup_lng"]},
        "dropoff": {"name": booking["dropoff_name"], "lat": booking["dropoff_lat"], "lng": booking["dropoff_lng"]},
        "approach_path": approach, "route_path": trip,
        "approach_m": round(geo.path_length_m(approach), 1) if len(approach) > 1 else 0,
        "trail": [[p["lng"], p["lat"]] for p in trail],
        "picked_up_at": booking["picked_up_at"],
        "vehicle": None, "phase": _phase(booking), "seconds_left": None, "progress_m": None,
    }
    if booking["vehicle_id"] and booking["vehicle_lat"] is not None:
        out["vehicle"] = {"lat": booking["vehicle_lat"], "lng": booking["vehicle_lng"], "heading": booking["vehicle_heading"],
                          "plate_no": booking["plate_no"], "label": booking["vehicle_label"], "at": booking["vehicle_location_at"]}
        out["progress_m"] = _progress(booking, approach, trip)
    if live:
        out["phase"], out["seconds_left"], out["progress_m"] = live["phase"], live["seconds_left"], live["progress_m"]
    return out


def _phase(b: dict) -> str:
    return {"requested": "finding_driver", "accepted": "to_pickup", "on_trip": "on_trip",
            "completed": "done", "cancelled": "cancelled"}[b["status"]]


def _progress(b: dict, approach: list, trip: list) -> float | None:
    """How far along approach + trip the GPS position is, so the map can animate along the road."""
    point = [b["vehicle_lng"], b["vehicle_lat"]]
    if b["status"] == "accepted" and len(approach) > 1:
        return geo.project_onto_path(approach, point)
    if b["status"] == "on_trip":
        along = geo.project_onto_path(trip, point)
        return None if along is None else round((geo.path_length_m(approach) if len(approach) > 1 else 0) + along, 1)
    return None


def advance(conn, booking: dict, now: datetime, speedup: float) -> dict | None:
    """Move a simulated booking forward to `now`: vehicle position and status. Returns the simulation state."""
    if booking["tracking"] != "simulated" or booking["status"] not in ("accepted", "on_trip") or not booking["sim_started_at"]:
        return None
    approach = json.loads(booking["approach_path"] or "[]")
    trip = json.loads(booking["route_path"])
    sim = rides.simulate(booking["vehicle_type"], approach, trip, booking["sim_started_at"], now, speedup)
    conn.execute("UPDATE vehicles SET lat = ?, lng = ?, heading = ?, location_at = ?, location_source = 'simulated' WHERE id = ?",
                 (sim["lat"], sim["lng"], sim["heading"], iso(now), booking["vehicle_id"]))
    if sim["phase"] == "on_trip" and booking["status"] == "accepted":
        conn.execute("UPDATE bookings SET status = 'on_trip', picked_up_at = ? WHERE id = ?", (iso(now), booking["id"]))
    elif sim["phase"] == "done":
        conn.execute("UPDATE bookings SET status = 'completed', picked_up_at = COALESCE(picked_up_at, ?), completed_at = ? WHERE id = ?",
                     (iso(now), iso(now), booking["id"]))
        conn.execute("UPDATE vehicles SET status = 'available' WHERE id = ?", (booking["vehicle_id"],))
    conn.commit()
    return sim


# ---------- driver actions ----------

def _load_for_driver(conn, booking_id: int, driver: dict) -> dict:
    booking = get_booking(conn, booking_id)
    if booking["driver_id"] != driver["id"]:
        raise NotFound("Booking not found")
    return booking


def accept(conn, booking_id: int, driver: dict, routing, simulated: bool = False, now: datetime | None = None) -> dict:
    now = now or utcnow()
    expire_old_requests(conn, now)
    vehicle = _driver_vehicle(conn, driver)
    booking = get_booking(conn, booking_id)
    if booking["status"] != "requested":
        raise RideError("This request was already taken or cancelled.")
    if booking["vehicle_type"] != vehicle["vehicle_type"]:
        raise RideError(f"This passenger asked for a {VEHICLE_TYPES[booking['vehicle_type']]['label'].lower()}.", 403)
    if vehicle["status"] == "busy":
        raise RideError("Finish your current ride first.")
    approach = None
    if vehicle["lat"] is not None:
        leg = routing.route([vehicle["lng"], vehicle["lat"]], [booking["pickup_lng"], booking["pickup_lat"]])
        approach = json.dumps(leg["path"])
    cur = conn.execute("""
        UPDATE bookings SET status = 'accepted', vehicle_id = ?, driver_id = ?, accepted_at = ?, approach_path = ?,
               tracking = ?, sim_started_at = ?
        WHERE id = ? AND status = 'requested'""",
        (vehicle["id"], driver["id"], iso(now), approach, "simulated" if simulated else "none",
         iso(now) if simulated else None, booking_id))
    if cur.rowcount != 1:
        raise RideError("This request was already taken or cancelled.")
    conn.execute("UPDATE vehicles SET status = 'busy' WHERE id = ?", (vehicle["id"],))
    conn.commit()
    return get_booking(conn, booking_id)


def simulate_drive(conn, booking_id: int, driver: dict, now: datetime | None = None) -> dict:
    """For class demos: let the server drive an accepted ride from where the vehicle is now."""
    now = now or utcnow()
    booking = _load_for_driver(conn, booking_id, driver)
    if booking["status"] != "accepted":
        raise RideError("Only a ride on its way to the pickup can be simulated.")
    approach = json.loads(booking["approach_path"] or "[]")
    if len(approach) < 2:
        approach = [[booking["pickup_lng"], booking["pickup_lat"]]]
    conn.execute("UPDATE bookings SET tracking = 'simulated', sim_started_at = ?, approach_path = ? WHERE id = ?",
                 (iso(now), json.dumps(approach), booking_id))
    conn.commit()
    return get_booking(conn, booking_id)


def start_trip(conn, booking_id: int, driver: dict, now: datetime | None = None) -> dict:
    booking = _load_for_driver(conn, booking_id, driver)
    if booking["status"] != "accepted":
        raise RideError("The ride must be accepted before the passenger is picked up.")
    if booking["tracking"] == "simulated":
        raise RideError("This ride is simulated; it starts by itself at the pickup.")
    conn.execute("UPDATE bookings SET status = 'on_trip', picked_up_at = ? WHERE id = ?", (iso(now or utcnow()), booking_id))
    conn.commit()
    return get_booking(conn, booking_id)


def complete(conn, booking_id: int, driver: dict, now: datetime | None = None) -> dict:
    booking = _load_for_driver(conn, booking_id, driver)
    if booking["status"] != "on_trip":
        raise RideError("Only a ride with the passenger on board can be completed.")
    conn.execute("UPDATE bookings SET status = 'completed', completed_at = ? WHERE id = ?", (iso(now or utcnow()), booking_id))
    conn.execute("UPDATE vehicles SET status = 'available' WHERE id = ?", (booking["vehicle_id"],))
    conn.commit()
    return get_booking(conn, booking_id)


def cancel(conn, booking_id: int, user: dict, reason: str = "", now: datetime | None = None) -> dict:
    booking = get_booking(conn, booking_id)
    allowed = (user["role"] == "admin" or booking["passenger_id"] == user["id"] or booking["driver_id"] == user["id"])
    if not allowed:
        raise NotFound("Booking not found")
    if booking["status"] not in ("requested", "accepted"):
        raise RideError("Only a ride that has not started can be cancelled.")
    who = {"passenger": "Cancelled by the passenger", "driver": "Cancelled by the driver", "admin": "Cancelled by the office"}
    text = clean_text(reason)[:120] or who.get(user["role"], "Cancelled")
    conn.execute("UPDATE bookings SET status = 'cancelled', cancelled_at = ?, cancel_reason = ? WHERE id = ?",
                 (iso(now or utcnow()), text, booking_id))
    if booking["vehicle_id"]:
        conn.execute("UPDATE vehicles SET status = 'available' WHERE id = ?", (booking["vehicle_id"],))
    conn.commit()
    return get_booking(conn, booking_id)


def demo_dispatch(conn, booking_id: int, user: dict, routing, now: datetime | None = None) -> dict:
    """Class demo: the nearest available sample driver of the right type accepts, and the drive is simulated."""
    booking = get_booking(conn, booking_id)
    if not (user["role"] == "admin" or booking["passenger_id"] == user["id"]):
        raise NotFound("Booking not found")
    if booking["status"] != "requested":
        raise RideError("A driver has already accepted this ride.")
    candidates = rows(conn.execute(VEHICLE_SELECT + """ WHERE v.vehicle_type = ? AND v.status = 'available'
                                   AND v.driver_id IS NOT NULL AND v.lat IS NOT NULL""", (booking["vehicle_type"],)))
    if not candidates:
        raise RideError(f"No {VEHICLE_TYPES[booking['vehicle_type']]['label'].lower()} is available right now.")
    pickup = [booking["pickup_lng"], booking["pickup_lat"]]
    nearest = min(candidates, key=lambda v: geo.haversine_m([v["lng"], v["lat"]], pickup))
    driver = {"id": nearest["driver_id"], "role": "driver"}
    return accept(conn, booking_id, driver, routing, simulated=True, now=now)


# ---------- live map ----------

def live_vehicles(conn, user: dict, speedup: float, now: datetime | None = None) -> list[dict]:
    """Positions of every vehicle the user may see (admin: all; operator: their own units)."""
    now = now or utcnow()
    advance_all(conn, now, speedup)
    sql, args = VEHICLE_SELECT + " WHERE v.driver_id IS NOT NULL AND v.lat IS NOT NULL", []
    if user["role"] == "operator":
        sql += " AND v.operator_id = ?"
        args.append(user["id"])
    active = {r["vehicle_id"]: r for r in rows(conn.execute(
        "SELECT id, vehicle_id, status, tracking FROM bookings WHERE status IN ('accepted', 'on_trip')"))}
    result = []
    for v in rows(conn.execute(sql + " ORDER BY v.vehicle_type, v.plate_no", args)):
        ride = active.get(v["id"])
        result.append({"id": v["id"], "vehicle_type": v["vehicle_type"], "plate_no": v["plate_no"], "label": v["label"],
                       "driver_name": v["driver_name"], "status": v["status"], "lat": v["lat"], "lng": v["lng"],
                       "heading": v["heading"], "location_source": v["location_source"], "location_at": v["location_at"],
                       "booking_id": ride["id"] if ride else None, "tracking": ride["tracking"] if ride else None})
    return result
