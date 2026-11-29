"""Integration tests: the whole Flask app with the full sample data in memory.

The data is seeded once in setUpModule, so tests in this file share one database.

Fake API sessions replace Open-Meteo and Nager.Date, so no internet is needed.
"""
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from pasada import create_app
from pasada.db import connect
from pasada.seed import DEMO_PASSWORD, seed
from pasada.services.external import HolidayService, WeatherService

from pasada.services.routing import PlaceSearch

from .fakes import FakeResponse, FakeRouting, FakeSession, FakeXendit

TODAY = date.today()


_shared = {}
WEBHOOK_TOKEN = "test-callback-token"


def setUpModule():
    """Seed once for the whole file (seeding hashes 80 passwords, which takes a few seconds)."""
    tmp = Path(tempfile.mkdtemp())
    conn = connect(":memory:")
    seeded = seed(conn, tmp / "raw", today=TODAY)
    days = [(TODAY - timedelta(days=d)).isoformat() for d in range(3)]
    weather = WeatherService("https://w.test", 0, 0, session=FakeSession(FakeResponse(200, {
        "daily": {"time": sorted(days), "precipitation_sum": [1.0, 25.0, 0.0]}})))
    holidays = HolidayService("https://h.test", session=FakeSession(FakeResponse(200, [{"date": f"{TODAY.year}-12-25", "localName": "Pasko"}])))
    xendit = FakeXendit()
    app = create_app({
        "TESTING": True, "SECRET_KEY": "test", "DATABASE": ":memory:", "DB_CONNECTION": conn,
        "RAW_DIR": str(tmp / "raw"), "REJECTS_DIR": str(tmp / "rejects"), "AUTO_SEED": False,
        "XENDIT_WEBHOOK_TOKEN": WEBHOOK_TOKEN,
    }, weather=weather, holidays=holidays, payments=xendit, routing=FakeRouting(), places=PlaceSearch("", enabled=False))
    _shared.update(tmp=tmp, conn=conn, seeded=seeded, app=app, xendit=xendit)


def tearDownModule():
    _shared["conn"].close()
    shutil.rmtree(_shared["tmp"], ignore_errors=True)


class AppTestCase(unittest.TestCase):
    """Gives each test the shared app, database connection and a login helper."""

    @classmethod
    def setUpClass(cls):
        cls.app = _shared["app"]
        cls.conn = _shared["conn"]
        cls.seeded = _shared["seeded"]

    def client_for(self, email, password=DEMO_PASSWORD):
        client = self.app.test_client()
        response = client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(response.status_code, 200, response.get_json())
        return client


class SampleDataTest(AppTestCase):
    def test_at_least_20_users_per_role(self):
        counts = dict(self.conn.execute("SELECT role, COUNT(*) FROM users GROUP BY role").fetchall())
        for role in ("admin", "operator", "driver"):
            self.assertGreaterEqual(counts[role], 20, role)

    def test_at_least_20_rows_in_every_main_table(self):
        for table in ("routes", "jeepneys", "trips"):
            self.assertGreaterEqual(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 20, table)

    def test_passwords_are_hashed(self):
        hashes = [r[0] for r in self.conn.execute("SELECT password_hash FROM users LIMIT 3")]
        self.assertTrue(all(h.startswith("scrypt:") for h in hashes))
        self.assertEqual(len(set(hashes)), 3)  # a different salt for every user

    def test_raw_csv_logs_were_written_for_the_pipeline(self):
        self.assertEqual(self.seeded["raw_files"], 6)


class AuthTest(AppTestCase):
    def test_existing_users_of_each_role_can_log_in(self):
        for email in ("admin01@pasada.test", "operator07@pasada.test", "driver20@pasada.test"):
            client = self.client_for(email)
            self.assertEqual(client.get("/api/me").get_json()["user"]["email"], email)

    def test_wrong_password_is_refused(self):
        response = self.app.test_client().post("/api/auth/login", json={"email": "admin01@pasada.test", "password": "wrong1234"})
        self.assertEqual(response.status_code, 401)

    def test_a_new_driver_can_sign_up_and_is_logged_in(self):
        client = self.app.test_client()
        response = client.post("/api/auth/register", json={"full_name": "Lito Bagsit", "email": "lito.bagsit@example.test",
                                                           "phone": "09185550101", "password": "Biyahe2026", "role": "admin"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["user"]["role"], "driver")  # role from the form is ignored
        self.assertIsNone(client.get("/api/me").get_json()["jeepney"])
        self.client_for("lito.bagsit@example.test", "Biyahe2026")

    def test_duplicate_email_and_bad_input(self):
        client = self.app.test_client()
        dup = client.post("/api/auth/register", json={"full_name": "Copy", "email": "DRIVER01@pasada.test", "password": "abc12345"})
        self.assertEqual(dup.status_code, 409)
        bad = client.post("/api/auth/register", json={"full_name": "X", "email": "nope", "password": "1"})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(set(bad.get_json()["details"]), {"full_name", "email", "password"})

    def test_logout_ends_the_session(self):
        client = self.client_for("admin02@pasada.test")
        self.assertEqual(client.post("/api/auth/logout").status_code, 204)
        self.assertEqual(client.get("/api/me").status_code, 401)


class RoleTest(AppTestCase):
    def test_role_checks_on_the_api(self):
        driver = self.client_for("driver03@pasada.test")
        operator = self.client_for("operator03@pasada.test")
        self.assertEqual(driver.get("/api/users").status_code, 403)
        self.assertEqual(driver.get("/api/jeepneys").status_code, 403)
        self.assertEqual(operator.post("/api/pipeline/run").status_code, 403)
        self.assertEqual(self.app.test_client().get("/api/trips").status_code, 401)

    def test_operators_see_only_their_own_jeepneys_and_trips(self):
        operator = self.client_for("operator01@pasada.test")
        jeeps = operator.get("/api/jeepneys").get_json()["jeepneys"]
        self.assertEqual(len(jeeps), 2)
        plates = {j["plate_no"] for j in jeeps}
        trips = operator.get("/api/trips?limit=1000").get_json()["trips"]
        self.assertTrue(trips)
        self.assertTrue(all(t["plate_no"] in plates for t in trips))

    def test_pages_redirect_or_block_by_role(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/dashboard").status_code, 302)
        driver = self.client_for("driver04@pasada.test")
        self.assertEqual(driver.get("/pipeline").status_code, 302)
        admin = self.client_for("admin04@pasada.test")
        for path in ("/dashboard", "/trips", "/jeepneys", "/routes", "/fares", "/pipeline", "/accounts", "/architecture", "/compare"):
            with self.subTest(path=path):
                self.assertEqual(admin.get(path).status_code, 200)


class TripTest(AppTestCase):
    def test_driver_logs_a_trip_with_expected_fare_and_weather(self):
        driver = self.client_for("driver05@pasada.test")
        jeep = driver.get("/api/me").get_json()["jeepney"]
        day = (TODAY - timedelta(days=1)).isoformat()
        response = driver.post("/api/trips", json={"trip_date": day, "departure_time": "18:40", "regular_pax": 10,
                                                   "discounted_pax": 2, "fare_collected": 100})
        self.assertEqual(response.status_code, 201, response.get_json())
        trip = response.get_json()["trip"]
        self.assertEqual(trip["plate_no"], jeep["plate_no"])
        self.assertEqual(trip["source"], "app")
        self.assertEqual(trip["rain_mm"], 25.0)
        self.assertLess(trip["variance"], 0)
        again = driver.post("/api/trips", json={"trip_date": day, "departure_time": "18:40", "regular_pax": 1, "fare_collected": 10})
        self.assertEqual(again.status_code, 409)

    def test_bad_trip_and_driver_without_jeepney(self):
        driver = self.client_for("driver06@pasada.test")
        bad = driver.post("/api/trips", json={"trip_date": "2099-01-01", "departure_time": "6pm", "regular_pax": -1})
        self.assertEqual(bad.status_code, 400)
        waiting = self.client_for("driver40@pasada.test")  # drivers 37-40 have no jeepney in the sample data
        response = waiting.post("/api/trips", json={"trip_date": TODAY.isoformat(), "departure_time": "06:00",
                                                    "regular_pax": 5, "fare_collected": 50})
        self.assertEqual(response.status_code, 409)

    def test_driver_form_page_shows_field_errors(self):
        driver = self.client_for("driver07@pasada.test")
        page = driver.post("/trips/new", data={"trip_date": TODAY.isoformat(), "departure_time": "", "regular_pax": "x", "fare_collected": ""})
        self.assertEqual(page.status_code, 400)
        self.assertIn(b"Must be a whole number", page.data)


class AdminTest(AppTestCase):
    def test_admin_creates_a_route_and_an_operator(self):
        admin = self.client_for("admin05@pasada.test")
        route = admin.post("/api/routes", json={"code": "DGP-STO", "origin": "Dagupan City", "destination": "Santo Tomas", "distance_km": 21})
        self.assertEqual(route.status_code, 201)
        self.assertEqual(admin.post("/api/routes", json={"code": "DGP-STO", "origin": "Dagupan City", "destination": "Sto. Tomas", "distance_km": 3}).status_code, 409)
        user = admin.post("/api/users", json={"full_name": "Nida Operator", "email": "nida@pasada.test", "role": "operator", "password": "Opera2026"})
        self.assertEqual(user.status_code, 201)

    def test_admin_assigns_a_waiting_driver(self):
        admin = self.client_for("admin06@pasada.test")
        jeep = next(j for j in admin.get("/api/jeepneys").get_json()["jeepneys"] if j["driver_id"] is None)
        driver_id = self.conn.execute("SELECT id FROM users WHERE email = 'driver38@pasada.test'").fetchone()[0]
        response = admin.put(f"/api/jeepneys/{jeep['id']}/driver", json={"driver_id": driver_id})
        self.assertEqual(response.get_json()["jeepney"]["driver_id"], driver_id)

    def test_stats_cover_every_day_in_the_period(self):
        admin = self.client_for("admin07@pasada.test")
        stats = admin.get("/api/stats?days=14").get_json()
        self.assertEqual(len(stats["daily"]), 14)
        self.assertGreater(stats["totals"]["trips"], 0)
        self.assertGreaterEqual(stats["users"]["driver"], 40)

    def test_pipeline_runs_from_the_api_and_is_idempotent(self):
        admin = self.client_for("admin08@pasada.test")
        first = admin.post("/api/pipeline/run")
        self.assertEqual(first.status_code, 201)
        body = first.get_json()
        self.assertGreater(body["stats"]["rows_stored"], 150)
        self.assertEqual(len(body["rejected"]), 7)  # the seed plants 6 bad rows and 1 repeated line
        second = admin.post("/api/pipeline/run").get_json()
        self.assertEqual(second["stats"]["rows_stored"], 0)
        runs = admin.get("/api/pipeline/runs").get_json()["runs"]
        self.assertGreaterEqual(len(runs), 2)


class PublicEndpointTest(AppTestCase):
    def test_health_fare_routes_holidays(self):
        client = self.app.test_client()
        self.assertEqual(client.get("/api/health").get_json()["status"], "ok")
        self.assertEqual(client.get("/api/fare?km=10").get_json()["regular"], 23.75)
        self.assertEqual(client.get("/api/fare?km=abc").status_code, 400)
        self.assertGreaterEqual(len(client.get("/api/routes").get_json()["routes"]), 20)
        holidays = client.get(f"/api/holidays/{TODAY.year}").get_json()
        self.assertEqual(holidays["source"], "api")

    def test_unknown_endpoint_and_security_headers(self):
        client = self.app.test_client()
        response = client.get("/api/nothing-here")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error"], "Endpoint not found")
        self.assertEqual(client.get("/").headers["X-Content-Type-Options"], "nosniff")


if __name__ == "__main__":
    unittest.main()


class BoundaryPaymentTest(AppTestCase):
    """Paying the daily boundary online with a fake Xendit (no network)."""

    def setUp(self):
        self.xendit = _shared["xendit"]

    def unpaid_for(self, client):
        rows = client.get("/api/boundaries?status=unpaid").get_json()["boundaries"]
        self.assertTrue(rows, "sample data should leave a few unpaid days")
        return rows[0]

    def last_invoice_id(self):
        return list(self.xendit.invoices)[-1]

    def test_sample_data_has_paid_and_unpaid_boundaries(self):
        self.assertGreaterEqual(self.seeded["boundaries"], 20)
        counts = dict(self.conn.execute("SELECT status, COUNT(*) FROM boundaries GROUP BY status").fetchall())
        self.assertGreaterEqual(counts["paid"], 20)
        self.assertGreaterEqual(counts["unpaid"], 20)

    def test_driver_pays_online_and_gets_a_receipt_once(self):
        driver = self.client_for("driver11@pasada.test")
        boundary = self.unpaid_for(driver)
        page = driver.post(f"/boundaries/{boundary['id']}/pay")
        self.assertEqual(page.status_code, 302)
        self.assertTrue(page.headers["Location"].startswith("https://checkout-staging.xendit.co/web/"))
        sent = self.xendit.created[-1]
        self.assertEqual(sent["amount"], boundary["amount"])
        self.assertIn("/boundaries/return?ref=PS-", sent["success_url"])
        # Pressing Pay again reuses the open checkout instead of creating a second invoice.
        self.assertEqual(driver.post(f"/boundaries/{boundary['id']}/pay").headers["Location"], page.headers["Location"])
        ref = sent["external_id"]

        # Back from Xendit before paying: nothing is recorded.
        driver.get(f"/boundaries/return?ref={ref}")
        self.assertEqual(self.conn.execute("SELECT status FROM boundaries WHERE id = ?", (boundary["id"],)).fetchone()[0], "unpaid")

        self.xendit.pay(self.last_invoice_id())
        back = driver.get(f"/boundaries/return?ref={ref}", follow_redirects=True)
        self.assertIn("Boundary paid. Receipt BR-", back.get_data(as_text=True))
        row = self.conn.execute("SELECT status, method, receipt_no, reference FROM boundaries WHERE id = ?", (boundary["id"],)).fetchone()
        self.assertEqual((row["status"], row["method"]), ("paid", "xendit"))
        self.assertEqual(row["reference"], self.last_invoice_id())
        again = driver.post("/api/boundaries/confirm", json={"external_id": ref}).get_json()
        self.assertTrue(again["duplicate"])
        self.assertEqual(driver.post(f"/api/boundaries/{boundary['id']}/pay-online").status_code, 409)

    def test_only_the_driver_can_pay_their_own_boundary(self):
        owner = self.client_for("driver12@pasada.test")
        boundary = self.unpaid_for(owner)
        other = self.client_for("driver13@pasada.test")
        self.assertEqual(other.post(f"/api/boundaries/{boundary['id']}/pay-online").status_code, 403)
        operator = self.client_for("operator01@pasada.test")
        self.assertEqual(operator.post(f"/api/boundaries/{boundary['id']}/pay-online").status_code, 403)
        self.assertEqual(owner.post("/api/boundaries/999999/pay-online").status_code, 404)

    def test_webhook_needs_the_token_and_confirms_with_xendit(self):
        driver = self.client_for("driver14@pasada.test")
        boundary = self.unpaid_for(driver)
        started = driver.post(f"/api/boundaries/{boundary['id']}/pay-online").get_json()
        invoice_id = self.last_invoice_id()
        client = self.app.test_client()
        body = {"id": invoice_id, "external_id": started["external_id"], "status": "PAID"}
        self.assertEqual(client.post("/api/webhooks/xendit", json=body).status_code, 401)
        self.assertEqual(client.post("/api/webhooks/xendit", json=body, headers={"x-callback-token": "wrong"}).status_code, 401)
        ok = {"x-callback-token": WEBHOOK_TOKEN}
        # Xendit has not confirmed yet, so the callback body alone changes nothing.
        self.assertEqual(client.post("/api/webhooks/xendit", json=body, headers=ok).get_json()["status"], "pending")
        self.xendit.pay(invoice_id)
        self.assertEqual(client.post("/api/webhooks/xendit", json=body, headers=ok).get_json()["status"], "paid")
        self.assertTrue(client.post("/api/webhooks/xendit", json=body, headers=ok).get_json()["duplicate"])
        sample = client.post("/api/webhooks/xendit", json={"id": "inv_sample", "external_id": "invoice_123"}, headers=ok)
        self.assertEqual(sample.get_json()["ignored"], "unknown external_id")

    def test_wrong_amount_is_flagged_for_the_office(self):
        driver = self.client_for("driver15@pasada.test")
        boundary = self.unpaid_for(driver)
        started = driver.post(f"/api/boundaries/{boundary['id']}/pay-online").get_json()
        self.xendit.pay(self.last_invoice_id(), amount=boundary["amount"] - 100)
        self.assertEqual(driver.post("/api/boundaries/confirm", json={"external_id": started["external_id"]}).get_json()["status"], "review")
        self.assertEqual(self.conn.execute("SELECT status FROM boundaries WHERE id = ?", (boundary["id"],)).fetchone()[0], "unpaid")
        page = self.client_for("admin01@pasada.test").get("/boundaries").get_data(as_text=True)
        self.assertIn("Online payments to check", page)

    def test_expired_checkout_is_marked_expired(self):
        driver = self.client_for("driver16@pasada.test")
        boundary = self.unpaid_for(driver)
        started = driver.post(f"/api/boundaries/{boundary['id']}/pay-online").get_json()
        self.xendit.expire(self.last_invoice_id())
        self.assertEqual(driver.post("/api/boundaries/confirm", json={"external_id": started["external_id"]}).get_json()["status"], "expired")

    def test_operators_see_only_their_units_and_pages_render(self):
        operator = self.client_for("operator02@pasada.test")
        data = operator.get("/api/boundaries").get_json()
        own = {r[0] for r in self.conn.execute(
            "SELECT j.plate_no FROM jeepneys j JOIN users u ON u.id = j.operator_id WHERE u.email = 'operator02@pasada.test'")}
        self.assertTrue(data["boundaries"])
        self.assertTrue(all(b["plate_no"] in own for b in data["boundaries"]))
        self.assertEqual(operator.get("/boundaries").status_code, 200)
        driver_page = self.client_for("driver17@pasada.test").get("/dashboard").get_data(as_text=True)
        self.assertIn("Boundary to pay", driver_page)
        self.assertIn("Test mode", driver_page)


PLAZA = {"name": "Dagupan City Plaza", "lat": 16.0433, "lng": 120.3333}
TAPUAC = {"name": "Tapuac, Dagupan", "lat": 16.0383, "lng": 120.3460}
LINGAYEN = {"name": "Lingayen town proper", "lat": 16.0218, "lng": 120.2319}


class RideBookingTest(AppTestCase):
    """Passengers book, drivers accept, phones share location, the office watches the live map."""

    def book(self, client, vehicle_type="tricycle", pickup=PLAZA, dropoff=TAPUAC):
        response = client.post("/api/bookings", json={"pickup": pickup, "dropoff": dropoff, "vehicle_type": vehicle_type})
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["booking"]

    def test_a_new_passenger_signs_up_on_the_login_page(self):
        client = self.app.test_client()
        response = client.post("/?tab=register", data={"action": "register", "role": "passenger", "full_name": "Liza Soriano",
                                                       "email": "liza.soriano@example.test", "password": "Sakay2026"})
        self.assertEqual(response.status_code, 302)
        me = client.get("/api/me").get_json()
        self.assertEqual(me["user"]["role"], "passenger")
        self.assertIn("Book a ride", client.get("/dashboard").get_data(as_text=True))

    def test_passengers_cannot_see_trips_boundaries_or_the_live_map(self):
        passenger = self.client_for("passenger10@pasada.test")
        for url in ("/api/trips", "/api/boundaries", "/api/vehicles/live"):
            self.assertEqual(passenger.get(url).status_code, 403, url)

    def test_estimate_gives_a_fare_for_every_vehicle_type(self):
        passenger = self.client_for("passenger11@pasada.test")
        data = passenger.post("/api/rides/estimate", json={"pickup": PLAZA, "dropoff": LINGAYEN}).get_json()
        quotes = {q["vehicle_type"]: q for q in data["quotes"]}
        self.assertEqual(set(quotes), {"jeepney", "tricycle", "motorcycle", "car"})
        self.assertFalse(quotes["tricycle"]["available"])             # about 14 km: too far for a tricycle
        self.assertTrue(quotes["car"]["available"])
        self.assertGreater(len(data["route"]["path"]), 2)

    def test_bad_places_are_refused(self):
        passenger = self.client_for("passenger11@pasada.test")
        manila = {"name": "Manila", "lat": 14.5995, "lng": 120.9842}
        response = passenger.post("/api/rides/estimate", json={"pickup": manila, "dropoff": PLAZA})
        self.assertEqual(response.status_code, 400)
        self.assertIn("pickup", response.get_json()["details"])
        same = passenger.post("/api/rides/estimate", json={"pickup": PLAZA, "dropoff": PLAZA})
        self.assertIn("dropoff", same.get_json()["details"])

    def test_full_ride_with_gps_tracking(self):
        passenger = self.client_for("passenger12@pasada.test")
        booking = self.book(passenger)
        self.assertEqual((booking["status"], booking["fare"]), ("requested", 40.0))   # about 1.9 km: 30 + 10
        again = passenger.post("/api/bookings", json={"pickup": PLAZA, "dropoff": TAPUAC, "vehicle_type": "car"})
        self.assertEqual(again.status_code, 409)                      # one ride at a time

        motor = self.client_for("driver51@pasada.test")               # motorcycle taxi: not this request
        self.assertNotIn(booking["id"], [r["id"] for r in motor.get("/api/rides/open").get_json()["requests"]])
        self.assertEqual(motor.post(f"/api/bookings/{booking['id']}/accept").status_code, 403)

        driver = self.client_for("driver42@pasada.test")              # tricycle
        self.assertIn(booking["id"], [r["id"] for r in driver.get("/api/rides/open").get_json()["requests"]])
        accepted = driver.post(f"/api/bookings/{booking['id']}/accept").get_json()["booking"]
        self.assertEqual(accepted["status"], "accepted")
        self.assertGreater(len(accepted["approach_path"]), 1)
        self.assertEqual(self.client_for("driver43@pasada.test").post(f"/api/bookings/{booking['id']}/accept").status_code, 409)

        sent = driver.post("/api/vehicles/me/location", json={"lat": 16.0420, "lng": 120.3350, "heading": 140})
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(sent.get_json()["booking_id"], booking["id"])
        seen = passenger.get(f"/api/bookings/{booking['id']}").get_json()["booking"]
        self.assertEqual(seen["tracking"], "gps")
        self.assertEqual(seen["vehicle"]["heading"], 140)
        self.assertEqual(len(seen["trail"]), 1)

        self.assertEqual(driver.post(f"/api/bookings/{booking['id']}/complete").status_code, 409)   # not on board yet
        self.assertEqual(driver.post(f"/api/bookings/{booking['id']}/start").get_json()["booking"]["status"], "on_trip")
        done = driver.post(f"/api/bookings/{booking['id']}/complete").get_json()["booking"]
        self.assertEqual(done["status"], "completed")
        self.assertEqual(driver.get("/api/vehicles/me").get_json()["vehicle"]["status"], "available")

    def test_location_outside_pangasinan_is_refused(self):
        driver = self.client_for("driver44@pasada.test")
        response = driver.post("/api/vehicles/me/location", json={"lat": 14.5995, "lng": 120.9842})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(driver.post("/api/vehicles/me/location", json={"lat": "north"}).status_code, 400)

    def test_passenger_cancels_and_others_cannot_see_the_ride(self):
        passenger = self.client_for("passenger13@pasada.test")
        booking = self.book(passenger, "motorcycle")
        stranger = self.client_for("passenger14@pasada.test")
        self.assertEqual(stranger.get(f"/api/bookings/{booking['id']}").status_code, 404)
        self.assertEqual(stranger.post(f"/api/bookings/{booking['id']}/cancel").status_code, 404)
        cancelled = passenger.post(f"/api/bookings/{booking['id']}/cancel", json={}).get_json()["booking"]
        self.assertEqual((cancelled["status"], cancelled["cancel_reason"]), ("cancelled", "Cancelled by the passenger"))
        self.assertEqual(passenger.post(f"/api/bookings/{booking['id']}/cancel").status_code, 409)

    def test_demo_simulation_drives_the_ride_to_the_end(self):
        from datetime import timedelta
        from pasada import bookings
        passenger = self.client_for("passenger15@pasada.test")
        booking = self.book(passenger, "car", PLAZA, TAPUAC)
        started = passenger.post(f"/api/bookings/{booking['id']}/simulate").get_json()["booking"]
        self.assertEqual((started["status"], started["tracking"]), ("accepted", "simulated"))
        self.assertIsNotNone(started["vehicle"])
        user = {"id": started["passenger_id"], "role": "passenger"}
        later = bookings.utcnow() + timedelta(minutes=30)
        with self.app.app_context():
            final = bookings.detail(self.conn, booking["id"], user, speedup=8, now=later)
        self.assertEqual((final["status"], final["phase"]), ("completed", "done"))
        self.assertAlmostEqual(final["vehicle"]["lat"], TAPUAC["lat"], places=3)

    def test_live_map_admin_sees_all_operator_sees_own(self):
        admin = self.client_for("admin01@pasada.test").get("/api/vehicles/live").get_json()["vehicles"]
        self.assertEqual({v["vehicle_type"] for v in admin}, {"jeepney", "tricycle", "motorcycle", "car"})
        operator = self.client_for("operator01@pasada.test").get("/api/vehicles/live").get_json()["vehicles"]
        self.assertTrue(operator)
        self.assertTrue(all(v["vehicle_type"] == "jeepney" for v in operator))
        self.assertLess(len(operator), len(admin))

    def test_tricycle_driver_cannot_also_get_a_jeepney(self):
        admin = self.client_for("admin01@pasada.test")
        driver41 = self.conn.execute("SELECT id FROM users WHERE email = 'driver41@pasada.test'").fetchone()["id"]
        response = admin.put("/api/jeepneys/40/driver", json={"driver_id": driver41})
        self.assertEqual(response.status_code, 409)

    def test_ride_pages_render(self):
        passenger = self.client_for("passenger16@pasada.test")
        self.assertIn('data-page="book"', passenger.get("/book").get_data(as_text=True))
        booking = self.book(passenger, "tricycle")
        page = passenger.get(f"/bookings/{booking['id']}").get_data(as_text=True)
        self.assertIn('data-page="ride"', page)
        self.assertIn("maplibre-gl", page)
        self.assertEqual(passenger.get("/book").status_code, 302)     # a ride is in progress: go to it
        passenger.post(f"/api/bookings/{booking['id']}/cancel")
        self.assertIn('data-page="driver"', self.client_for("driver45@pasada.test").get("/rides").get_data(as_text=True))
        self.assertEqual(self.client_for("driver45@pasada.test").get("/dashboard").status_code, 302)   # straight to /rides
        self.assertIn('data-page="live"', self.client_for("admin01@pasada.test").get("/live").get_data(as_text=True))


class PaginationTest(AppTestCase):
    def test_trips_page_shows_one_page_and_keeps_filters(self):
        admin = self.client_for("admin01@pasada.test")
        html = admin.get("/trips?source=seed&page=2").get_data(as_text=True)
        self.assertIn('aria-current="page">2<', html)
        self.assertIn("/trips?source=seed&amp;page=3#list", html)       # next page keeps the filter
        self.assertIn('href="/trips?source=seed#list"', html)          # page 1 has no ?page=
        rows = html.split("<tbody>")[1].split("</tbody>")[0].count("<tr")
        self.assertEqual(rows, 25)

    def test_api_pages_match_the_full_list(self):
        admin = self.client_for("admin01@pasada.test")
        full = admin.get("/api/users").get_json()["users"]
        first = admin.get("/api/users?page=1&per_page=50").get_json()
        self.assertEqual(first["pagination"]["total"], len(full))
        self.assertEqual(first["pagination"]["pages"], -(-len(full) // 50))
        ids = []
        for n in range(1, first["pagination"]["pages"] + 1):
            ids += [u["id"] for u in admin.get(f"/api/users?page={n}&per_page=50").get_json()["users"]]
        self.assertEqual(ids, [u["id"] for u in full])
        self.assertNotIn("pagination", admin.get("/api/jeepneys").get_json())   # unchanged without ?page=
        jeeps = admin.get("/api/jeepneys?per_page=15&page=3").get_json()
        self.assertEqual((jeeps["pagination"]["page"], len(jeeps["jeepneys"])), (3, 10))

    def test_scoped_and_clamped(self):
        driver = self.client_for("driver01@pasada.test")
        data = driver.get("/api/boundaries?page=999&per_page=5").get_json()
        self.assertEqual(data["pagination"]["page"], data["pagination"]["pages"])
        self.assertTrue(all(b["driver_email"] == "driver01@pasada.test" for b in data["boundaries"]))
        self.assertIn("totals", data)
        passenger = self.client_for("passenger01@pasada.test")
        rides = passenger.get("/api/bookings?page=1").get_json()
        self.assertTrue(all(b["passenger_id"] == rides["bookings"][0]["passenger_id"] for b in rides["bookings"]))
        self.assertEqual(self.client_for("admin01@pasada.test").get("/accounts?page=abc").status_code, 200)

    def test_every_paged_page_renders(self):
        admin = self.client_for("admin01@pasada.test")
        for url in ("/accounts?page=2", "/jeepneys?page=2", "/pipeline?page=1", "/boundaries?page=3", "/trips?page=4"):
            with self.subTest(url=url):
                response = admin.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertIn('class="pager"', response.get_data(as_text=True))
        self.assertEqual(self.client_for("passenger01@pasada.test").get("/dashboard?page=2").status_code, 200)
        self.assertEqual(self.client_for("driver41@pasada.test").get("/rides?page=2").status_code, 200)
