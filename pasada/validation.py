"""Input validation shared by the web forms, the REST API and the pipeline."""
from __future__ import annotations

import re
from datetime import date, datetime

ROLES = ("admin", "operator", "driver", "passenger")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
PHONE_RE = re.compile(r"^(09|\+639)\d{9}$")
PLATE_RE = re.compile(r"^[A-Z]{3} ?\d{3,4}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ValidationError(Exception):
    """Raised when input is wrong. `errors` maps each field to a message."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


def clean_text(value) -> str:
    return " ".join(str(value or "").split())


def normalize_plate(value) -> str:
    """'abc1234', 'ABC-1234', ' abc 1234 ' -> 'ABC 1234'."""
    raw = re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()
    match = re.match(r"^([A-Z]{3})(\d{3,4})$", raw)
    return f"{match.group(1)} {match.group(2)}" if match else raw


def normalize_phone(value) -> str | None:
    digits = re.sub(r"[\s-]", "", str(value or ""))
    if not digits:
        return None
    return "0" + digits[3:] if digits.startswith("+63") else digits


def parse_int(value, field: str, errors: dict, minimum: int = 0, maximum: int = 10_000) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        errors[field] = "must be a whole number"
        return None
    if not minimum <= number <= maximum:
        errors[field] = f"must be between {minimum} and {maximum}"
        return None
    return number


def parse_money(value, field: str, errors: dict, maximum: float = 100_000) -> float | None:
    try:
        number = round(float(str(value).replace(",", "").replace("₱", "").strip()), 2)
    except (TypeError, ValueError):
        errors[field] = "must be an amount like 250.00"
        return None
    if number < 0 or number > maximum:
        errors[field] = f"must be between 0 and {maximum:,.0f}"
        return None
    return number


def parse_date(value, field: str, errors: dict) -> str | None:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    errors[field] = "must be a date like 2026-12-01"
    return None


def parse_time(value, field: str, errors: dict) -> str | None:
    text = str(value or "").strip()
    if len(text) == 4 and text[1] == ":":
        text = "0" + text  # 6:30 -> 06:30
    if not TIME_RE.match(text):
        errors[field] = "must be a time like 06:30"
        return None
    return text


def validate_user(data: dict, allow_roles=ROLES) -> dict:
    errors: dict[str, str] = {}
    full_name = clean_text(data.get("full_name"))
    email = clean_text(data.get("email")).lower()
    phone = normalize_phone(data.get("phone"))
    role = clean_text(data.get("role") or "driver")
    password = str(data.get("password") or "")

    if not 3 <= len(full_name) <= 80:
        errors["full_name"] = "Full name must be 3 to 80 characters"
    if not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address"
    if phone and not PHONE_RE.match(phone):
        errors["phone"] = "Use a PH mobile number such as 09171234567"
    if role not in allow_roles:
        errors["role"] = f"Role must be one of: {', '.join(allow_roles)}"
    if len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        errors["password"] = "Password needs at least 8 characters with letters and numbers"
    if errors:
        raise ValidationError(errors)
    return {"full_name": full_name, "email": email, "phone": phone, "role": role, "password": password}


def validate_trip(data: dict) -> dict:
    """Checks a trip log entered in the app (the pipeline has its own stage)."""
    errors: dict[str, str] = {}
    trip = {
        "trip_date": parse_date(data.get("trip_date"), "trip_date", errors),
        "departure_time": parse_time(data.get("departure_time"), "departure_time", errors),
        "regular_pax": parse_int(data.get("regular_pax"), "regular_pax", errors, 0, 60),
        "discounted_pax": parse_int(data.get("discounted_pax", 0), "discounted_pax", errors, 0, 60),
        "fare_collected": parse_money(data.get("fare_collected"), "fare_collected", errors, 10_000),
    }
    if trip["trip_date"] and trip["trip_date"] > date.today().isoformat():
        errors["trip_date"] = "cannot be in the future"
    if errors:
        raise ValidationError(errors)
    return trip


def validate_route(data: dict) -> dict:
    errors: dict[str, str] = {}
    code = clean_text(data.get("code")).upper()
    origin = clean_text(data.get("origin"))
    destination = clean_text(data.get("destination"))
    if not re.match(r"^[A-Z]{3}-[A-Z]{3}$", code):
        errors["code"] = "Use a code like DGP-LNG"
    if len(origin) < 3:
        errors["origin"] = "Origin is required"
    if len(destination) < 3:
        errors["destination"] = "Destination is required"
    try:
        distance = round(float(data.get("distance_km")), 1)
        if not 1 <= distance <= 200:
            errors["distance_km"] = "Distance must be between 1 and 200 km"
    except (TypeError, ValueError):
        distance = None
        errors["distance_km"] = "Distance must be a number"
    if errors:
        raise ValidationError(errors)
    return {"code": code, "origin": origin, "destination": destination, "distance_km": distance}
