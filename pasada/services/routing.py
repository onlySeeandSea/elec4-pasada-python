"""Road routing and place search, from free services that need no credit card.

RoutingService
    1. OpenRouteService (api.heigit.org), only when ORS_API_KEY is set: free key, 2,000 routes a day.
    2. OSRM on the FOSSGIS server (routing.openstreetmap.de): no key, at most 1 request per second.
    3. If both fail, a straight-line estimate, so booking still works offline (source = "estimate").

PlaceSearch
    The built-in landmark list first; then Nominatim (OpenStreetMap), at most 1 request per second,
    with a User-Agent that names the app, results cached, and only when the user presses Search.

Both take a `session` (anything with .get/.post like the requests module) so tests can pass a fake.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict

import requests

from .. import geo

log = logging.getLogger(__name__)
USER_AGENT = "Pasada/1.0 (ELEC 4 class sample app; https://github.com/onlySeeandSea/elec4-pasada-python)"

# Built-in pickup and drop-off points. Coordinates are approximate town and city centers.
LANDMARKS = [
    {"name": "Dagupan City Plaza", "lat": 16.0433, "lng": 120.3333},
    {"name": "Tapuac, Dagupan", "lat": 16.0383, "lng": 120.3460},
    {"name": "Pantal, Dagupan", "lat": 16.0475, "lng": 120.3420},
    {"name": "Bonuan Binloc, Dagupan", "lat": 16.0700, "lng": 120.3380},
    {"name": "Calasiao town proper", "lat": 16.0119, "lng": 120.3594},
    {"name": "Mangaldan town proper", "lat": 16.0703, "lng": 120.4025},
    {"name": "Binmaley town proper", "lat": 16.0322, "lng": 120.2697},
    {"name": "Lingayen town proper", "lat": 16.0218, "lng": 120.2319},
    {"name": "Santa Barbara town proper", "lat": 16.0005, "lng": 120.4011},
    {"name": "Mapandan town proper", "lat": 16.0247, "lng": 120.4547},
    {"name": "San Fabian town proper", "lat": 16.1206, "lng": 120.4028},
    {"name": "San Carlos City proper", "lat": 15.9286, "lng": 120.3478},
    {"name": "Malasiqui town proper", "lat": 15.9187, "lng": 120.4167},
    {"name": "Manaoag town proper", "lat": 16.0439, "lng": 120.4861},
    {"name": "Urdaneta City proper", "lat": 15.9761, "lng": 120.5711},
]

class RoutingError(Exception):
    """A routing or search service answered with an error or unexpected data."""


class _Throttle:
    """Keeps at least `interval` seconds between calls to one service (shared by all users)."""

    def __init__(self, interval: float, clock=time.monotonic, sleep=time.sleep):
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self._last = None
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self.clock()
            if self._last is not None and now - self._last < self.interval:
                self.sleep(self.interval - (now - self._last))
            self._last = self.clock()


class _Cache(OrderedDict):
    def __init__(self, size: int = 500):
        super().__init__()
        self.size = size

    def put(self, key, value) -> None:
        self[key] = value
        self.move_to_end(key)
        while len(self) > self.size:
            self.popitem(last=False)


class RoutingService:
    def __init__(self, osrm_url: str, ors_url: str = "", ors_key: str = "", session=requests,
                 timeout: float = 6, interval: float = 1.0, throttle: _Throttle | None = None):
        self.osrm_url = osrm_url.rstrip("/")
        self.ors_url = ors_url.rstrip("/")
        self.ors_key = ors_key.strip()
        self.session = session
        self.timeout = timeout
        self.throttle = throttle or _Throttle(interval)
        self.cache = _Cache()
        self.last_source = "none"

    @property
    def providers(self) -> list[str]:
        return (["openrouteservice"] if self.ors_key else []) + ["osrm"]

    def route(self, start: list | tuple, end: list | tuple) -> dict:
        """Road route from start to end ([lng, lat] each).

        Returns {"path": [[lng, lat], ...], "distance_km", "duration_min" (by car), "source"}.
        Never raises: falls back to a straight-line estimate.
        """
        key = (round(start[0], 5), round(start[1], 5), round(end[0], 5), round(end[1], 5))
        if key in self.cache:
            return {**self.cache[key], "cached": True}
        result = None
        for provider in self.providers:
            try:
                result = self._ors(start, end) if provider == "openrouteservice" else self._osrm(start, end)
                break
            except (requests.RequestException, RoutingError, ValueError, KeyError, IndexError, TypeError) as exc:
                log.warning("%s routing failed: %s", provider, exc)
        if result is None:
            result = self.estimate(start, end)
        else:
            self.cache.put(key, result)
        self.last_source = result["source"]
        return {**result, "cached": False}

    def _osrm(self, start, end) -> dict:
        self.throttle.wait()
        url = f"{self.osrm_url}/route/v1/driving/{start[0]:.6f},{start[1]:.6f};{end[0]:.6f},{end[1]:.6f}"
        response = self.session.get(url, params={"overview": "full", "geometries": "geojson"},
                                    headers={"User-Agent": USER_AGENT}, timeout=self.timeout)
        if response.status_code != 200:
            raise RoutingError(f"OSRM returned HTTP {response.status_code}")
        data = response.json()
        if data.get("code") != "Ok" or not data.get("routes"):
            raise RoutingError(f"OSRM found no route ({data.get('code')})")
        best = data["routes"][0]
        return self._result(best["geometry"]["coordinates"], best["distance"], best["duration"], "osrm")

    def _ors(self, start, end) -> dict:
        response = self.session.post(f"{self.ors_url}/v2/directions/driving-car/geojson",
                                     json={"coordinates": [list(start), list(end)]},
                                     headers={"Authorization": self.ors_key, "User-Agent": USER_AGENT},
                                     timeout=self.timeout)
        if response.status_code != 200:
            raise RoutingError(f"OpenRouteService returned HTTP {response.status_code}")
        feature = response.json()["features"][0]
        summary = feature["properties"]["summary"]
        return self._result(feature["geometry"]["coordinates"], summary["distance"], summary["duration"], "openrouteservice")

    @staticmethod
    def _result(path, meters, seconds, source) -> dict:
        if not isinstance(path, list) or len(path) < 2:
            raise RoutingError("route has no geometry")
        return {"path": geo.thin(path), "distance_km": round(float(meters) / 1000, 2),
                "duration_min": round(float(seconds) / 60, 1), "source": source}

    @staticmethod
    def estimate(start, end) -> dict:
        """No service answered: straight line, 30% longer for real roads, 25 km/h in town."""
        km = geo.haversine_m(start, end) / 1000 * 1.3
        return {"path": geo.straight_path(start, end), "distance_km": round(km, 2),
                "duration_min": round(km / 25 * 60, 1), "source": "estimate"}


class PlaceSearch:
    def __init__(self, nominatim_url: str, session=requests, timeout: float = 6, interval: float = 1.0,
                 throttle: _Throttle | None = None, enabled: bool = True):
        self.url = nominatim_url.rstrip("/")
        self.session = session
        self.timeout = timeout
        self.throttle = throttle or _Throttle(interval)
        self.enabled = enabled and bool(self.url)
        self.cache = _Cache(200)

    @staticmethod
    def landmarks(q: str = "") -> list[dict]:
        words = q.lower().split()
        return [dict(p, source="landmark") for p in LANDMARKS if all(w in p["name"].lower() for w in words)]

    def search(self, q: str) -> list[dict]:
        """Landmarks that match first, then up to 5 OpenStreetMap results inside the service area."""
        q = " ".join(q.split())[:80]
        if len(q) < 3:
            return self.landmarks(q)
        found = self.landmarks(q)
        if not self.enabled:
            return found
        key = q.lower()
        if key not in self.cache:
            try:
                self.cache.put(key, self._nominatim(q))
            except (requests.RequestException, RoutingError, ValueError, KeyError, TypeError) as exc:
                log.warning("Nominatim search failed: %s", exc)
                return found
        names = {p["name"] for p in found}
        return found + [p for p in self.cache[key] if p["name"] not in names]

    def _nominatim(self, q: str) -> list[dict]:
        self.throttle.wait()
        west, south, east, north = geo.SERVICE_AREA
        response = self.session.get(f"{self.url}/search", params={
            "q": q, "format": "jsonv2", "countrycodes": "ph", "limit": 5,
            "viewbox": f"{west},{north},{east},{south}", "bounded": 1,
        }, headers={"User-Agent": USER_AGENT}, timeout=self.timeout)
        if response.status_code != 200:
            raise RoutingError(f"Nominatim returned HTTP {response.status_code}")
        places = []
        for item in response.json():
            lat, lng = float(item["lat"]), float(item["lon"])
            if geo.in_service_area(lng, lat):
                name = ", ".join(item.get("display_name", "").split(", ")[:3])
                places.append({"name": name, "lat": round(lat, 6), "lng": round(lng, 6), "source": "openstreetmap"})
        return places
