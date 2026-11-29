"""Small geometry helpers for routes and live tracking.

Coordinates follow GeoJSON order: [longitude, latitude]. Distances are in meters.
"""
from __future__ import annotations

import math

EARTH_RADIUS_M = 6_371_000

# Roughly the part of Pangasinan the sample cooperative serves (west, south, east, north).
SERVICE_AREA = (119.75, 15.70, 120.85, 16.35)


def haversine_m(a: list | tuple, b: list | tuple) -> float:
    """Great-circle distance between two [lng, lat] points."""
    lng1, lat1, lng2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def bearing_deg(a: list | tuple, b: list | tuple) -> float:
    """Compass direction from a to b: 0 = north, 90 = east."""
    lng1, lat1, lng2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lng2 - lng1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lng2 - lng1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def path_length_m(path: list) -> float:
    return sum(haversine_m(path[i], path[i + 1]) for i in range(len(path) - 1))


def point_along(path: list, distance_m: float) -> dict:
    """The point `distance_m` meters along a path, with the heading of that stretch of road."""
    if not path:
        raise ValueError("path is empty")
    if len(path) == 1 or distance_m <= 0:
        heading = bearing_deg(path[0], path[1]) if len(path) > 1 else 0.0
        return {"lng": path[0][0], "lat": path[0][1], "heading": round(heading, 1)}
    travelled = 0.0
    for i in range(len(path) - 1):
        a, b = path[i], path[i + 1]
        step = haversine_m(a, b)
        if step and travelled + step >= distance_m:
            t = (distance_m - travelled) / step
            return {"lng": a[0] + (b[0] - a[0]) * t, "lat": a[1] + (b[1] - a[1]) * t,
                    "heading": round(bearing_deg(a, b), 1)}
        travelled += step
    a, b = path[-2], path[-1]
    return {"lng": b[0], "lat": b[1], "heading": round(bearing_deg(a, b), 1)}


def project_onto_path(path: list, point: list | tuple, max_offset_m: float = 80) -> float | None:
    """How far along the path a GPS point is (meters), or None when it is off the road we expect.

    Uses a flat-earth approximation per segment, which is fine for city distances.
    """
    best = None
    travelled = 0.0
    lat_scale = 111_320.0
    for i in range(len(path) - 1):
        a, b = path[i], path[i + 1]
        lng_scale = 111_320.0 * math.cos(math.radians(a[1]))
        ax, ay = 0.0, 0.0
        bx, by = (b[0] - a[0]) * lng_scale, (b[1] - a[1]) * lat_scale
        px, py = (point[0] - a[0]) * lng_scale, (point[1] - a[1]) * lat_scale
        seg2 = bx * bx + by * by
        t = 0.0 if seg2 == 0 else max(0.0, min(1.0, (px * bx + py * by) / seg2))
        cx, cy = ax + bx * t, ay + by * t
        offset = math.hypot(px - cx, py - cy)
        step = haversine_m(a, b)
        if best is None or offset < best[0]:
            best = (offset, travelled + step * t)
        travelled += step
    if best is None or best[0] > max_offset_m:
        return None
    return round(best[1], 1)


def straight_path(a: list | tuple, b: list | tuple, points: int = 12) -> list:
    """A straight line split into points, used when no routing service answers."""
    return [[a[0] + (b[0] - a[0]) * i / points, a[1] + (b[1] - a[1]) * i / points] for i in range(points + 1)]


def in_service_area(lng: float, lat: float) -> bool:
    west, south, east, north = SERVICE_AREA
    return west <= lng <= east and south <= lat <= north


def thin(path: list, max_points: int = 400) -> list:
    """Keep at most `max_points` points (always the first and last) so pages stay small."""
    if len(path) <= max_points:
        return [[round(p[0], 6), round(p[1], 6)] for p in path]
    step = (len(path) - 1) / (max_points - 1)
    kept = [path[round(i * step)] for i in range(max_points)]
    kept[-1] = path[-1]
    return [[round(p[0], 6), round(p[1], 6)] for p in kept]
