"""Unit tests: geometry, ride fares, the trip simulation, and the routing / place-search services."""
import unittest
from datetime import datetime, timedelta, timezone

import requests

from pasada import geo, rides
from pasada.services.routing import PlaceSearch, RoutingService, _Throttle

from .fakes import FakeHttp, FakeResponse

DAGUPAN = [120.3333, 16.0433]
LINGAYEN = [120.2319, 16.0218]
EAST_1KM = [120.3333 + 1 / 107, 16.0433]   # about 1 km east of the plaza


class GeoTest(unittest.TestCase):
    def test_distance_between_dagupan_and_lingayen_is_about_11_km(self):
        self.assertAlmostEqual(geo.haversine_m(DAGUPAN, LINGAYEN) / 1000, 11.1, delta=0.3)

    def test_bearing_points_east_and_north(self):
        self.assertAlmostEqual(geo.bearing_deg(DAGUPAN, EAST_1KM), 90, delta=0.5)
        self.assertAlmostEqual(geo.bearing_deg(DAGUPAN, [DAGUPAN[0], DAGUPAN[1] + 0.01]), 0, delta=0.5)

    def test_point_along_a_path_and_past_its_end(self):
        path = [DAGUPAN, EAST_1KM]
        half = geo.point_along(path, geo.path_length_m(path) / 2)
        self.assertAlmostEqual(half["lng"], (DAGUPAN[0] + EAST_1KM[0]) / 2, places=5)
        self.assertAlmostEqual(half["heading"], 90, delta=0.5)
        end = geo.point_along(path, 999_999)
        self.assertEqual((end["lng"], end["lat"]), tuple(EAST_1KM))

    def test_project_onto_path_finds_progress_or_says_off_route(self):
        path = [DAGUPAN, EAST_1KM]
        near = [DAGUPAN[0] + 0.5 / 107, DAGUPAN[1] + 0.0001]   # 500 m along, 11 m off the line
        self.assertAlmostEqual(geo.project_onto_path(path, near), 500, delta=15)
        self.assertIsNone(geo.project_onto_path(path, [DAGUPAN[0], DAGUPAN[1] + 0.01]))   # 1.1 km away

    def test_thin_keeps_the_ends(self):
        path = [[120 + i / 1000, 16] for i in range(1000)]
        short = geo.thin(path, 50)
        self.assertEqual(len(short), 50)
        self.assertEqual(short[0], path[0])
        self.assertEqual(short[-1], [round(path[-1][0], 6), 16])

    def test_service_area(self):
        self.assertTrue(geo.in_service_area(*DAGUPAN))
        self.assertFalse(geo.in_service_area(121.0, 14.6))   # Manila


class FareTest(unittest.TestCase):
    def test_sample_fare_rules(self):
        self.assertEqual(rides.fare("tricycle", 1.0, 5), 30)        # base fare covers the first km
        self.assertEqual(rides.fare("tricycle", 3.2, 9), 60)        # + 3 started km x 10
        self.assertEqual(rides.fare("motorcycle", 2.0, 5), 50)
        self.assertEqual(rides.fare("motorcycle", 6.5, 12), 100)
        self.assertEqual(rides.fare("car", 10, 20), 45 + 150 + 40)  # base + per km + per minute
        self.assertEqual(rides.fare("jeepney", 4, 15), 300)
        self.assertEqual(rides.fare("jeepney", 18, 40), 300 + 13 * 25)

    def test_quotes_explain_why_a_vehicle_cannot_go(self):
        quotes = {q["vehicle_type"]: q for q in rides.quotes(14.0, 25, passengers=2)}
        self.assertFalse(quotes["tricycle"]["available"])
        self.assertIn("Too far", quotes["tricycle"]["reason"])
        self.assertFalse(quotes["motorcycle"]["available"])          # one seat only
        self.assertTrue(quotes["car"]["available"])
        self.assertGreater(quotes["tricycle"]["minutes"], quotes["motorcycle"]["minutes"])


class SimulationTest(unittest.TestCase):
    start = datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc)

    def at(self, seconds):
        approach = geo.straight_path([120.33, 16.04], DAGUPAN, 4)
        trip = geo.straight_path(DAGUPAN, EAST_1KM, 4)
        return rides.simulate("car", approach, trip, self.start.isoformat(), self.start + timedelta(seconds=seconds), speedup=8)

    def test_phases_in_order(self):
        # car: 28 km/h x 8 = about 62 m per second; the approach is about 510 m (8 s), the trip about 1 km (16 s).
        self.assertEqual(self.at(2)["phase"], "to_pickup")
        self.assertEqual(self.at(10)["phase"], "at_pickup")
        self.assertEqual(self.at(20)["phase"], "on_trip")
        done = self.at(120)
        self.assertEqual(done["phase"], "done")
        self.assertEqual((done["lng"], done["lat"]), (round(EAST_1KM[0], 6), EAST_1KM[1]))
        self.assertEqual(done["seconds_left"], 0)

    def test_progress_only_moves_forward(self):
        progress = [self.at(s)["progress_m"] for s in range(0, 40, 2)]
        self.assertEqual(progress, sorted(progress))


def osrm_ok(path=((120.33, 16.04), (120.34, 16.05))):
    return FakeResponse(200, {"code": "Ok", "routes": [{"distance": 2500.0, "duration": 300.0,
                                                         "geometry": {"type": "LineString", "coordinates": [list(p) for p in path]}}]})


def ors_ok():
    return FakeResponse(200, {"features": [{"geometry": {"coordinates": [[120.33, 16.04], [120.335, 16.045], [120.34, 16.05]]},
                                            "properties": {"summary": {"distance": 2600.0, "duration": 330.0}}}]})


def no_wait():
    return _Throttle(0)


class RoutingServiceTest(unittest.TestCase):
    def test_osrm_route_is_parsed_and_cached(self):
        http = FakeHttp(get=[osrm_ok()])
        service = RoutingService("https://osrm.test/routed-car", session=http, throttle=no_wait())
        first = service.route(DAGUPAN, EAST_1KM)
        self.assertEqual((first["source"], first["distance_km"], first["duration_min"]), ("osrm", 2.5, 5.0))
        self.assertIn("/route/v1/driving/120.333300,16.043300;", http.calls[0]["url"])
        self.assertIn("Pasada", http.calls[0]["headers"]["User-Agent"])
        self.assertTrue(service.route(DAGUPAN, EAST_1KM)["cached"])
        self.assertEqual(len(http.calls), 1)

    def test_openrouteservice_is_used_first_when_a_key_is_set(self):
        http = FakeHttp(get=[osrm_ok()], post=[ors_ok()])
        service = RoutingService("https://osrm.test", "https://api.heigit.test/openrouteservice", "free-key", session=http, throttle=no_wait())
        result = service.route(DAGUPAN, EAST_1KM)
        self.assertEqual(result["source"], "openrouteservice")
        self.assertEqual(http.calls[0]["url"], "https://api.heigit.test/openrouteservice/v2/directions/driving-car/geojson")
        self.assertEqual(http.calls[0]["headers"]["Authorization"], "free-key")

    def test_falls_back_to_osrm_then_to_an_estimate(self):
        http = FakeHttp(get=[osrm_ok()], post=[FakeResponse(403, {})])
        service = RoutingService("https://osrm.test", "https://ors.test", "bad-key", session=http, throttle=no_wait())
        self.assertEqual(service.route(DAGUPAN, EAST_1KM)["source"], "osrm")
        offline = RoutingService("https://osrm.test", session=FakeHttp(error=requests.ConnectionError("offline")), throttle=no_wait())
        estimate = offline.route(DAGUPAN, LINGAYEN)
        self.assertEqual(estimate["source"], "estimate")
        self.assertAlmostEqual(estimate["distance_km"], 11.1 * 1.3, delta=0.5)
        self.assertGreater(len(estimate["path"]), 2)

    def test_osrm_no_route_is_an_error_not_a_crash(self):
        http = FakeHttp(get=[FakeResponse(200, {"code": "NoRoute", "routes": []})])
        result = RoutingService("https://osrm.test", session=http, throttle=no_wait()).route(DAGUPAN, EAST_1KM)
        self.assertEqual(result["source"], "estimate")

    def test_throttle_keeps_one_second_between_calls(self):
        clock = {"t": 100.0}
        slept = []
        throttle = _Throttle(1.0, clock=lambda: clock["t"], sleep=lambda s: (slept.append(round(s, 2)), clock.__setitem__("t", clock["t"] + s)))
        throttle.wait()
        clock["t"] += 0.3
        throttle.wait()
        self.assertEqual(slept, [0.7])


class PlaceSearchTest(unittest.TestCase):
    def test_landmarks_match_every_word(self):
        names = [p["name"] for p in PlaceSearch.landmarks("dagupan plaza")]
        self.assertEqual(names, ["Dagupan City Plaza"])

    def test_nominatim_results_inside_the_service_area_only(self):
        http = FakeHttp(get=[FakeResponse(200, [
            {"lat": "16.0420", "lon": "120.3400", "display_name": "Some Mall, Arellano Street, Dagupan, Pangasinan, Philippines"},
            {"lat": "14.5995", "lon": "120.9842", "display_name": "Manila, Philippines"},
        ])])
        found = PlaceSearch("https://nominatim.test", session=http, throttle=no_wait()).search("some mall")
        self.assertEqual(found, [{"name": "Some Mall, Arellano Street, Dagupan", "lat": 16.042, "lng": 120.34, "source": "openstreetmap"}])
        self.assertEqual(http.calls[0]["params"]["countrycodes"], "ph")
        self.assertIn("Pasada", http.calls[0]["headers"]["User-Agent"])

    def test_search_falls_back_to_landmarks_when_offline(self):
        search = PlaceSearch("https://nominatim.test", session=FakeHttp(error=requests.Timeout("slow")), throttle=no_wait())
        self.assertEqual([p["name"] for p in search.search("Lingayen")], ["Lingayen town proper"])

    def test_short_queries_never_call_the_api(self):
        http = FakeHttp(get=[FakeResponse(200, [])])
        PlaceSearch("https://nominatim.test", session=http, throttle=no_wait()).search("da")
        self.assertEqual(http.calls, [])
