"""Settings, read from environment variables (and a .env file if present)."""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv is optional; the defaults below still work
    load_dotenv = None

ROOT = Path(__file__).resolve().parent.parent

if load_dotenv:
    load_dotenv(ROOT / ".env")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    DATABASE = os.environ.get("DATABASE", str(ROOT / "data" / "pasada.db"))
    RAW_DIR = os.environ.get("RAW_DIR", str(ROOT / "data" / "raw"))
    REJECTS_DIR = os.environ.get("REJECTS_DIR", str(ROOT / "data" / "rejects"))
    WEATHER_API_URL = os.environ.get("WEATHER_API_URL", "https://api.open-meteo.com/v1/forecast")
    HOLIDAY_API_URL = os.environ.get("HOLIDAY_API_URL", "https://date.nager.at/api/v3/PublicHolidays")
    # Dagupan City, Pangasinan
    LATITUDE = float(os.environ.get("LATITUDE", "16.043"))
    LONGITUDE = float(os.environ.get("LONGITUDE", "120.333"))
    TIME_ZONE = "Asia/Manila"
    HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "5"))
    # Online boundary payment through Xendit, TEST MODE ONLY. Blank key = feature off.
    XENDIT_SECRET_KEY = os.environ.get("XENDIT_SECRET_KEY", "").strip()
    XENDIT_WEBHOOK_TOKEN = os.environ.get("XENDIT_WEBHOOK_TOKEN", "").strip()   # optional
    XENDIT_API_URL = os.environ.get("XENDIT_API_URL", "https://api.xendit.co")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    TESTING = False
