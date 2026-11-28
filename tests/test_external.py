import unittest

from pasada.services.external import HolidayService, WeatherService

from .fakes import FakeResponse, FakeSession, offline


class WeatherServiceTest(unittest.TestCase):
    def test_reads_daily_rain_from_open_meteo(self):
        session = FakeSession(FakeResponse(200, {"daily": {"time": ["2026-11-20", "2026-11-21"], "precipitation_sum": [0.4, 22.1]}}))
        service = WeatherService("https://weather.test", 16.04, 120.33, session=session)
        self.assertEqual(service.rain_for(["2026-11-21", "2026-11-20"]), {"2026-11-21": 22.1, "2026-11-20": 0.4})
        self.assertEqual(service.source, "api")
        params = session.calls[0]["params"]
        self.assertEqual((params["start_date"], params["end_date"]), ("2026-11-20", "2026-11-21"))
        self.assertEqual(params["timezone"], "Asia/Manila")

    def test_caches_days_it_already_has(self):
        session = FakeSession(FakeResponse(200, {"daily": {"time": ["2026-11-20"], "precipitation_sum": [3.0]}}))
        service = WeatherService("https://weather.test", 0, 0, session=session)
        service.rain_for(["2026-11-20"])
        service.rain_for(["2026-11-20"])
        self.assertEqual(len(session.calls), 1)

    def test_offline_leaves_rain_blank_instead_of_crashing(self):
        service = WeatherService("https://weather.test", 0, 0, session=offline())
        with self.assertLogs("pasada.services.external", level="WARNING"):
            result = service.rain_for(["2026-11-20"])
        self.assertEqual(result, {"2026-11-20": None})
        self.assertEqual(service.source, "fallback")

    def test_bad_format_counts_as_a_failure(self):
        service = WeatherService("https://weather.test", 0, 0, session=FakeSession(FakeResponse(200, {"daily": {"time": ["x"]}})))
        with self.assertLogs("pasada.services.external", level="WARNING"):
            service.rain_for(["2026-11-20"])
        self.assertEqual(service.source, "fallback")


class HolidayServiceTest(unittest.TestCase):
    def test_reads_holidays_from_nager_date(self):
        session = FakeSession(FakeResponse(200, [{"date": "2026-12-08", "localName": "Immaculate Conception", "name": "x"}]))
        service = HolidayService("https://holidays.test", session=session)
        self.assertTrue(service.is_holiday("2026-12-08"))
        self.assertFalse(service.is_holiday("2026-12-09"))
        self.assertEqual(session.calls[0]["url"], "https://holidays.test/2026/PH")
        self.assertEqual(len(session.calls), 1)  # second lookup used the cache

    def test_http_error_uses_the_built_in_list(self):
        service = HolidayService("https://holidays.test", session=FakeSession(FakeResponse(503, None)))
        with self.assertLogs("pasada.services.external", level="WARNING"):
            days = service.holiday_dates([2026])
        self.assertIn("2026-12-30", days)  # Rizal Day
        self.assertEqual(service.source, "fallback")

    def test_offline_uses_the_built_in_list(self):
        service = HolidayService("https://holidays.test", session=offline())
        with self.assertLogs("pasada.services.external", level="WARNING"):
            self.assertTrue(service.is_holiday("2026-11-30"))  # Bonifacio Day


if __name__ == "__main__":
    unittest.main()
