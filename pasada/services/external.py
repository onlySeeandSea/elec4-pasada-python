"""External APIs: Open-Meteo (rainfall) and Nager.Date (PH holidays).

Both classes take a `session` argument (anything with a .get() like the
requests module) so unit tests can pass a fake and never touch the network.
If an API fails, each service falls back to safe data and says so in `source`.
"""
from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import requests

log = logging.getLogger(__name__)
FALLBACK_HOLIDAYS = Path(__file__).with_name("ph_holidays_fallback.json")


class ExternalServiceError(Exception):
    """The external API answered with an error or unexpected data."""


class WeatherService:
    """Daily rainfall for one place from Open-Meteo (free, no API key)."""

    def __init__(self, base_url: str, latitude: float, longitude: float, session=requests, timeout: float = 5):
        self.base_url = base_url
        self.latitude = latitude
        self.longitude = longitude
        self.session = session
        self.timeout = timeout
        self.source = "none"
        self._cache: dict[str, float | None] = {}

    def fetch_rain(self, start: str, end: str) -> dict[str, float | None]:
        params = {
            "latitude": self.latitude,
            "longitude": self.longitude,
            "daily": "precipitation_sum",
            "timezone": "Asia/Manila",
            "start_date": start,
            "end_date": end,
        }
        response = self.session.get(self.base_url, params=params, timeout=self.timeout)
        if response.status_code != 200:
            raise ExternalServiceError(f"Open-Meteo returned HTTP {response.status_code}")
        daily = response.json().get("daily") or {}
        days, rain = daily.get("time"), daily.get("precipitation_sum")
        if not isinstance(days, list) or not isinstance(rain, list) or len(days) != len(rain):
            raise ExternalServiceError("Open-Meteo returned an unexpected format")
        return dict(zip(days, rain))

    def rain_for(self, dates: list[str]) -> dict[str, float | None]:
        """Rain in mm for each date; None when the API is unavailable."""
        wanted = sorted(set(dates) - set(self._cache))
        if wanted:
            try:
                self._cache.update(self.fetch_rain(wanted[0], wanted[-1]))
                self.source = "api"
            except (requests.RequestException, ExternalServiceError, ValueError) as exc:
                log.warning("Weather API unavailable (%s); rainfall left blank", exc)
                self.source = "fallback"
                for day in wanted:
                    self._cache.setdefault(day, None)
        return {d: self._cache.get(d) for d in dates}


class HolidayService:
    """Philippine public holidays from Nager.Date, with a built-in fallback list."""

    def __init__(self, base_url: str, country: str = "PH", session=requests, timeout: float = 5):
        self.base_url = base_url
        self.country = country
        self.session = session
        self.timeout = timeout
        self.source = "none"
        self._cache: dict[int, list[dict]] = {}

    @staticmethod
    def fallback(year: int) -> list[dict]:
        data = json.loads(FALLBACK_HOLIDAYS.read_text(encoding="utf-8"))
        return [{"date": f"{year}-{h['monthDay']}", "name": h["name"]} for h in data["fixed"]]

    def holidays(self, year: int) -> list[dict]:
        if year in self._cache:
            return self._cache[year]
        try:
            response = self.session.get(f"{self.base_url}/{year}/{self.country}", timeout=self.timeout)
            if response.status_code != 200:
                raise ExternalServiceError(f"Nager.Date returned HTTP {response.status_code}")
            result = [{"date": h["date"], "name": h.get("localName") or h["name"]} for h in response.json()]
            self.source = "api"
        except (requests.RequestException, ExternalServiceError, ValueError, KeyError, TypeError) as exc:
            log.warning("Holiday API unavailable (%s); using the built-in list", exc)
            result = self.fallback(year)
            self.source = "fallback"
        self._cache[year] = result
        return result

    def holiday_dates(self, years) -> set[str]:
        return {h["date"] for year in set(years) for h in self.holidays(year)}

    def is_holiday(self, day: str | date) -> bool:
        text = day.isoformat() if isinstance(day, date) else day
        return text in self.holiday_dates([int(text[:4])])
