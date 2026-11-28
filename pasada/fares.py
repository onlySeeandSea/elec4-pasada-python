"""Fare rules for traditional jeepneys.

SAMPLE RULE for the class project (not an official LTFRB matrix):
- P13.00 for the first 4 km
- P1.80 for every succeeding kilometer or part of it
- 20% discount for students, senior citizens and persons with disability
- fares are rounded to the nearest 25 centavos
"""
from __future__ import annotations

import math

BASE_FARE = 13.00
BASE_KM = 4
PER_KM = 1.80
DISCOUNT = 0.20


def round_quarter(amount: float) -> float:
    """Round to the nearest 0.25 (coins in use: 25 centavos and up)."""
    return round(round(amount * 4) / 4, 2)


def regular_fare(distance_km: float) -> float:
    if distance_km <= 0:
        raise ValueError("Distance must be greater than 0 km")
    extra_km = max(0, math.ceil(distance_km - BASE_KM))
    return round_quarter(BASE_FARE + extra_km * PER_KM)


def discounted_fare(distance_km: float) -> float:
    return round_quarter(regular_fare(distance_km) * (1 - DISCOUNT))


def expected_collection(distance_km: float, regular_pax: int, discounted_pax: int) -> float:
    """What the driver should have collected for one full trip."""
    if regular_pax < 0 or discounted_pax < 0:
        raise ValueError("Passenger counts cannot be negative")
    total = regular_pax * regular_fare(distance_km) + discounted_pax * discounted_fare(distance_km)
    return round(total, 2)


def fare_matrix(max_km: int = 40, step: int = 1) -> list[tuple[int, float, float]]:
    """(km, regular, discounted) rows for the printed fare table."""
    return [(km, regular_fare(km), discounted_fare(km)) for km in range(step, max_km + 1, step)]
