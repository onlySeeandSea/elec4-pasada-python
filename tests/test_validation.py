import unittest
from datetime import date, timedelta

from pasada.validation import (ValidationError, normalize_phone, normalize_plate, parse_time, validate_route,
                               validate_trip, validate_user)


class UserValidationTest(unittest.TestCase):
    good = {"full_name": "  Lito   Bagsit ", "email": "Lito@Example.TEST", "phone": "+63 918 555 0101",
            "role": "driver", "password": "Biyahe2026"}

    def test_cleans_a_good_user(self):
        user = validate_user(self.good)
        self.assertEqual(user["full_name"], "Lito Bagsit")
        self.assertEqual(user["email"], "lito@example.test")
        self.assertEqual(user["phone"], "09185550101")

    def test_lists_every_problem_at_once(self):
        with self.assertRaises(ValidationError) as ctx:
            validate_user({"full_name": "X", "email": "nope", "phone": "123", "role": "boss", "password": "short"})
        self.assertEqual(set(ctx.exception.errors), {"full_name", "email", "phone", "role", "password"})

    def test_password_needs_letters_and_numbers(self):
        with self.assertRaises(ValidationError):
            validate_user({**self.good, "password": "onlyletters"})

    def test_public_sign_up_can_only_create_drivers(self):
        with self.assertRaises(ValidationError):
            validate_user({**self.good, "role": "admin"}, allow_roles=("driver",))


class TripValidationTest(unittest.TestCase):
    def test_accepts_a_trip_and_converts_types(self):
        trip = validate_trip({"trip_date": "2026-11-20", "departure_time": "6:30", "regular_pax": "12",
                              "discounted_pax": "3", "fare_collected": "₱1,234.50"})
        self.assertEqual(trip, {"trip_date": "2026-11-20", "departure_time": "06:30", "regular_pax": 12,
                                "discounted_pax": 3, "fare_collected": 1234.5})

    def test_rejects_future_dates_and_bad_numbers(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        with self.assertRaises(ValidationError) as ctx:
            validate_trip({"trip_date": tomorrow, "departure_time": "25:00", "regular_pax": "-1", "fare_collected": "abc"})
        self.assertEqual(set(ctx.exception.errors), {"trip_date", "departure_time", "regular_pax", "fare_collected"})


class HelpersTest(unittest.TestCase):
    def test_normalize_plate(self):
        for raw in ("abc1234", "ABC-1234", " abc 1234 "):
            self.assertEqual(normalize_plate(raw), "ABC 1234")
        self.assertEqual(normalize_plate("ltt 762"), "LTT 762")

    def test_normalize_phone(self):
        self.assertEqual(normalize_phone("0918-555-0101"), "09185550101")
        self.assertIsNone(normalize_phone(""))

    def test_parse_time_pads_single_digit_hours(self):
        errors = {}
        self.assertEqual(parse_time("5:45", "t", errors), "05:45")
        self.assertIsNone(parse_time("24:00", "t", errors))
        self.assertIn("t", errors)

    def test_route_code_format(self):
        self.assertEqual(validate_route({"code": "dgp-sto", "origin": "Dagupan City", "destination": "Santo Tomas",
                                         "distance_km": "21.46"})["distance_km"], 21.5)
        with self.assertRaises(ValidationError):
            validate_route({"code": "DAGUPAN", "origin": "A", "destination": "", "distance_km": "0"})


if __name__ == "__main__":
    unittest.main()
