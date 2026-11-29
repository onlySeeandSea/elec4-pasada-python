"""Vehicle types, ride fares and the trip simulation.

Pure functions only (no database), so they are easy to unit test.

FARE RULES ARE SAMPLES FOR THE CLASS, not official LTFRB, LGU or ride-hailing rates.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from . import geo

# label, seats, fare rule (base fare covers base_km; then per started km; car also per minute),
# longest trip allowed, average city speed used by the simulation.
VEHICLE_TYPES = {
    "jeepney": {"label": "Jeepney (special trip)", "seats": 16, "base": 300, "base_km": 5, "per_km": 25, "per_min": 0,
                "max_km": 80, "speed_kmh": 22},
    "tricycle": {"label": "Tricycle", "seats": 3, "base": 30, "base_km": 1, "per_km": 10, "per_min": 0,
                 "max_km": 10, "speed_kmh": 18},
    "motorcycle": {"label": "Motorcycle taxi", "seats": 1, "base": 50, "base_km": 2, "per_km": 10, "per_min": 0,
                   "max_km": 40, "speed_kmh": 30},
    "car": {"label": "Car", "seats": 4, "base": 45, "base_km": 0, "per_km": 15, "per_min": 2,
            "max_km": 80, "speed_kmh": 28},
}
SPEED_FACTOR = {"car": 1.0, "motorcycle": 0.9, "jeepney": 1.15, "tricycle": 1.3}
STATUSES = ("requested", "accepted", "on_trip", "completed", "cancelled")
ACTIVE = ("requested", "accepted", "on_trip")
PICKUP_WAIT_S = 6           # simulated driver waits this long (real seconds) at the pickup point


class RideError(Exception):
    """A booking action that is not allowed right now (wrong status, wrong person, too far...)."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def fare(vehicle_type: str, km: float, minutes: float) -> int:
    """Sample fare in whole pesos."""
    rule = VEHICLE_TYPES[vehicle_type]
    extra_km = max(0, math.ceil(round(km - rule["base_km"], 3)))
    return int(round(rule["base"] + rule["per_km"] * extra_km + rule["per_min"] * minutes))


def eta_minutes(vehicle_type: str, car_minutes: float) -> int:
    return max(1, round(car_minutes * SPEED_FACTOR[vehicle_type]))


def quotes(distance_km: float, car_minutes: float, passengers: int = 1) -> list[dict]:
    """Fare and travel time for every vehicle type on one route, and whether each can take the trip."""
    result = []
    for key, rule in VEHICLE_TYPES.items():
        minutes = eta_minutes(key, car_minutes)
        reason = None
        if distance_km > rule["max_km"]:
            reason = f"Too far for a {rule['label'].lower()} (up to {rule['max_km']} km)"
        elif passengers > rule["seats"]:
            reason = f"Seats {rule['seats']} passenger{'s' if rule['seats'] > 1 else ''}"
        result.append({"vehicle_type": key, "label": rule["label"], "seats": rule["seats"], "minutes": minutes,
                       "fare": fare(key, distance_km, minutes), "available": reason is None, "reason": reason})
    return result


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def simulate(vehicle_type: str, approach: list, trip: list, started_at: str, now: datetime, speedup: float) -> dict:
    """Where a simulated vehicle is now.

    The vehicle drives the approach path to the pickup, waits PICKUP_WAIT_S seconds, then drives the
    trip path, at the type's average speed sped up `speedup` times so a class can watch a whole trip.
    Returns {"phase": to_pickup | at_pickup | on_trip | done, "progress_m" (along approach + trip),
    "lng", "lat", "heading", "seconds_left"}.
    """
    speed = VEHICLE_TYPES[vehicle_type]["speed_kmh"] * 1000 / 3600 * speedup   # meters per real second
    approach_m = geo.path_length_m(approach) if len(approach) > 1 else 0.0
    trip_m = geo.path_length_m(trip)
    elapsed = max(0.0, (now - parse_time(started_at)).total_seconds())
    t_approach = approach_m / speed
    t_trip = trip_m / speed
    if elapsed < t_approach:
        progress, phase = elapsed * speed, "to_pickup"
        point = geo.point_along(approach, progress)
        left = t_approach - elapsed + PICKUP_WAIT_S + t_trip
    elif elapsed < t_approach + PICKUP_WAIT_S:
        progress, phase = approach_m, "at_pickup"
        point = geo.point_along(trip, 0)
        left = t_approach + PICKUP_WAIT_S - elapsed + t_trip
    elif elapsed < t_approach + PICKUP_WAIT_S + t_trip:
        on_trip = (elapsed - t_approach - PICKUP_WAIT_S) * speed
        progress, phase = approach_m + on_trip, "on_trip"
        point = geo.point_along(trip, on_trip)
        left = t_approach + PICKUP_WAIT_S + t_trip - elapsed
    else:
        progress, phase = approach_m + trip_m, "done"
        point = geo.point_along(trip, trip_m)
        left = 0
    return {"phase": phase, "progress_m": round(progress, 1), "lng": round(point["lng"], 6),
            "lat": round(point["lat"], 6), "heading": point["heading"], "seconds_left": round(left)}
