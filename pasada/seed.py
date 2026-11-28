"""Sample data for Pasada. Every person, plate and jeepney name is made up.

Creates (see README "Sample data"):
    20 admins, 20 operators, 40 drivers   (password: DEMO_PASSWORD)
    22 routes from Dagupan City, 40 jeepneys, trips for the last 12 days
    raw CSV trip logs in data/raw/ for the pipeline to import (with a few bad rows on purpose)
"""
from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

from . import fares

DEMO_PASSWORD = "Pasada@2026"

FIRST = ["Jomar", "Rhea", "Arnel", "Mylene", "Dindo", "Lorna", "Efren", "Jocelyn", "Reynaldo", "Mercy",
         "Boyet", "Gina", "Rolando", "Analiza", "Nonoy", "Perla", "Ronaldo", "Shiela", "Victor", "Edna",
         "Jaypee", "Marivic", "Florante", "Rosario", "Alvin", "Cecilia", "Benjie", "Tessa", "Manuel", "Precy"]
LAST = ["Abalos", "De Guzman", "Fernandez", "Ferrer", "Rosario", "Caguioa", "Datuin", "Estrada", "Muñoz", "Tamayo",
        "Quinto", "Sison", "Vinluan", "Aquino", "Bautista", "Cayabyab", "Manzano", "Navarro", "Pangilinan", "Ramos",
        "Soriano", "Tabios", "Ulanday", "Velasco", "Zarate", "Bravo", "Castro", "Dalisay", "Garcia", "Lopez"]

# (code, origin, destination, km). Distances are approximate road distances.
ROUTES = [
    ("DGP-TAP", "Dagupan City", "Tapuac", 3.5), ("DGP-BON", "Dagupan City", "Bonuan Binloc", 6.0),
    ("DGP-CAL", "Dagupan City", "Calasiao", 6.5), ("DGP-MNG", "Dagupan City", "Mangaldan", 8.0),
    ("DGP-BIN", "Dagupan City", "Binmaley", 9.0), ("DGP-SBR", "Dagupan City", "Santa Barbara", 11.0),
    ("DGP-MPD", "Dagupan City", "Mapandan", 15.0), ("DGP-SFB", "Dagupan City", "San Fabian", 15.0),
    ("DGP-MAN", "Dagupan City", "Manaoag", 16.0), ("DGP-SCA", "Dagupan City", "San Carlos City", 17.0),
    ("DGP-LNG", "Dagupan City", "Lingayen", 18.0), ("DGP-MLS", "Dagupan City", "Malasiqui", 23.0),
    ("DGP-LAB", "Dagupan City", "Labrador", 27.0), ("DGP-BAS", "Dagupan City", "Basista", 28.0),
    ("DGP-URD", "Dagupan City", "Urdaneta City", 29.0), ("DGP-POZ", "Dagupan City", "Pozorrubio", 30.0),
    ("DGP-BUG", "Dagupan City", "Bugallon", 33.0), ("DGP-BYB", "Dagupan City", "Bayambang", 37.0),
    ("DGP-VIL", "Dagupan City", "Villasis", 38.0), ("DGP-SUL", "Dagupan City", "Sual", 43.0),
    ("DGP-ALA", "Dagupan City", "Alaminos City", 70.0), ("LNG-BUG", "Lingayen", "Bugallon", 15.0),
]

BODY_NAMES = ["Hataw Express", "Bangus Queen", "Lakbay Bayan", "Tatay Pepe", "Biyaheng Langit", "Kuya Boy",
              "Pag-asa", "Sinag", "Ligaya", "Dalawang Puso", "Sampaguita", "Agos", "Bagong Umaga", "Masipag",
              "Hari ng Daan", "Tala", "Biyaya", "Bituin", "Ilaw", "Sikat"]

LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"


def sample_users() -> list[dict]:
    users, n = [], 0
    for role, count in (("admin", 20), ("operator", 20), ("driver", 40)):
        for i in range(1, count + 1):
            first = FIRST[(n * 7) % len(FIRST)]
            last = LAST[(n * 11 + 5 + 13 * (n // 30)) % len(LAST)]
            users.append({"full_name": f"{first} {last}", "email": f"{role}{i:02d}@pasada.test",
                          "phone": f"0918{(2000000 + n * 7919) % 10_000_000:07d}", "role": role})
            n += 1
    return users


def _plate(rng: random.Random, used: set) -> str:
    while True:
        plate = "".join(rng.choice(LETTERS) for _ in range(3)) + f" {rng.randint(100, 999)}"
        if plate not in used:
            used.add(plate)
            return plate


def _trip_numbers(rng: random.Random, capacity: int, km: float, rainy: bool):
    """Passengers and money for one trip. Rain fills the jeepney; some drivers come up short."""
    load = rng.uniform(0.55, 1.0) if rainy else rng.uniform(0.35, 0.95)
    total = max(1, int(capacity * load))
    discounted = int(total * rng.uniform(0.1, 0.35))
    regular = total - discounted
    expected = fares.expected_collection(km, regular, discounted)
    factor = rng.uniform(0.78, 0.9) if rng.random() < 0.08 else rng.uniform(0.95, 1.01)
    return regular, discounted, expected, round(expected * factor)


def seed(conn, raw_dir: str | Path | None = None, today: date | None = None, password: str = DEMO_PASSWORD) -> dict:
    rng = random.Random(2026)
    today = today or date.today()

    ids: dict[str, list[int]] = {"admin": [], "operator": [], "driver": []}
    emails: dict[int, str] = {}
    with conn:
        for u in sample_users():
            cur = conn.execute("INSERT INTO users (full_name, email, phone, role, password_hash) VALUES (?, ?, ?, ?, ?)",
                               (u["full_name"], u["email"], u["phone"], u["role"], generate_password_hash(password)))
            ids[u["role"]].append(cur.lastrowid)
            emails[cur.lastrowid] = u["email"]

        route_ids = []
        for code, origin, dest, km in ROUTES:
            route_ids.append(conn.execute("INSERT INTO routes (code, origin, destination, distance_km) VALUES (?, ?, ?, ?)",
                                          (code, origin, dest, km)).lastrowid)
        conn.execute("UPDATE routes SET active = 0 WHERE code = 'LNG-BUG'")  # no units yet, suspended

        # 40 jeepneys: 2 per operator, on the 21 active routes. Drivers 1-36 are assigned; 37-40 wait for a unit.
        plates: set = set()
        jeepneys = []
        for i in range(40):
            route_index = i % 21
            driver = ids["driver"][i] if i < 36 else None
            capacity = rng.choice([16, 18, 20, 22, 24])
            boundary_rate = capacity * 50 + 100  # 16 seats: P900 a day ... 24 seats: P1,300 a day
            cur = conn.execute(
                "INSERT INTO jeepneys (plate_no, body_name, capacity, operator_id, driver_id, route_id, boundary_rate) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (_plate(rng, plates), BODY_NAMES[i % len(BODY_NAMES)], capacity, ids["operator"][i // 2], driver, route_ids[route_index], boundary_rate))
            jeepneys.append({"id": cur.lastrowid, "plate": conn.execute("SELECT plate_no FROM jeepneys WHERE id = ?", (cur.lastrowid,)).fetchone()[0], "driver": driver, "route_id": route_ids[route_index],
                             "km": ROUTES[route_index][3], "code": ROUTES[route_index][0], "capacity": capacity})

        # Trips logged in the app for days -14 .. -3 (12 days).
        rainy_days = {today - timedelta(days=d) for d in (4, 5, 9)}
        trips = 0
        for back in range(14, 2, -1):
            day = today - timedelta(days=back)
            for jeep in jeepneys:
                if jeep["driver"] is None or rng.random() < 0.12:  # day off
                    continue
                for slot in rng.sample(["05:30", "06:15", "07:00", "09:30", "12:00", "15:30", "17:15"], rng.randint(2, 3)):
                    reg, disc, expected, collected = _trip_numbers(rng, jeep["capacity"], jeep["km"], day in rainy_days)
                    conn.execute(
                        "INSERT INTO trips (trip_date, departure_time, jeepney_id, driver_id, route_id, regular_pax, "
                        "discounted_pax, fare_collected, expected_fare, rain_mm, is_holiday, source) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'seed')",
                        (day.isoformat(), slot, jeep["id"], jeep["driver"], jeep["route_id"], reg, disc, collected,
                         expected, round(rng.uniform(12, 40), 1) if day in rainy_days else round(rng.uniform(0, 2), 1)))
                    trips += 1

        # Boundaries: one per jeepney per working day. Days up to a week ago were paid in cash at the
        # terminal; the last few days are still unpaid, so drivers have something to pay online.
        from .repository import sync_boundaries
        sync_boundaries(conn)
        cutoff = (today - timedelta(days=6)).isoformat()
        for row in conn.execute("SELECT id, work_date FROM boundaries WHERE work_date <= ?", (cutoff,)).fetchall():
            conn.execute("UPDATE boundaries SET status = 'paid', method = 'cash', receipt_no = ?, paid_at = ? WHERE id = ?",
                         (f"BR-{row['work_date'].replace('-', '')}-S{row['id']:05d}", f"{row['work_date']}T19:30:00", row["id"]))
        boundaries = conn.execute("SELECT COUNT(*) FROM boundaries").fetchone()[0]

    raw_files = write_raw_logs(Path(raw_dir), jeepneys, emails, rng, today) if raw_dir else 0
    return {"admins": 20, "operators": 20, "drivers": 40, "routes": len(ROUTES), "jeepneys": len(jeepneys),
            "trips": trips, "boundaries": boundaries, "raw_files": raw_files}


def _messy_plate(plate: str, rng: random.Random) -> str:
    style = rng.random()
    if style < 0.15:
        return plate.lower()
    if style < 0.3:
        return plate.replace(" ", "-")
    return plate


def write_raw_logs(raw_dir: Path, jeepneys: list, emails: dict, rng: random.Random, today: date) -> int:
    """CSV trip logs for the last 2 days, as the drivers' phones upload them.

    Most values are messy but fixable (lowercase plates, 5:45 times, extra spaces).
    The last file also has rows the pipeline must reject or skip.
    """
    if raw_dir.exists() and any(raw_dir.rglob("*.csv")):
        return 0
    header = ["date", "time", "plate", "route", "driver_email", "regular", "discounted", "collected"]
    written = 0
    for back in (2, 1):
        day = today - timedelta(days=back)
        folder = raw_dir / day.strftime("%Y-%m") / f"week-{(day.day - 1) // 7 + 1}"
        folder.mkdir(parents=True, exist_ok=True)
        for group in range(3):  # three uploads per day, 12 jeepneys each
            lines = []
            for jeep in jeepneys[group * 12:(group + 1) * 12]:
                if jeep["driver"] is None:
                    continue
                email = emails[jeep["driver"]]
                for slot in ("5:45", "08:30", "13:15"):
                    reg, disc, _expected, collected = _trip_numbers(rng, jeep["capacity"], jeep["km"], False)
                    lines.append([day.isoformat(), slot, _messy_plate(jeep["plate"], rng),
                                  jeep["code"].lower() if rng.random() < 0.15 else jeep["code"],
                                  f" {email.upper() if rng.random() < 0.1 else email} ", reg, disc, collected])
            if back == 1 and group == 2:
                good = jeepneys[0]
                lines += [
                    lines[0],                                                           # exact duplicate line
                    [day.isoformat(), "06:00", "ZZZ 999", good["code"], emails[good["driver"]], 10, 2, 300],  # unknown plate
                    [day.isoformat(), "25:10", good["plate"], good["code"], emails[good["driver"]], 10, 2, 300],  # bad time
                    [day.isoformat(), "07:40", good["plate"], good["code"], emails[good["driver"]], -4, 0, 120],  # negative
                    [day.isoformat(), "10:05", good["plate"], good["code"], "someone@else.test", 9, 1, 250],   # wrong driver
                    [(today + timedelta(days=3)).isoformat(), "06:00", good["plate"], good["code"], emails[good["driver"]], 8, 2, 200],  # future
                    [day.isoformat(), "16:20", good["plate"], good["code"], emails[good["driver"]], 12, 3, ""],  # no amount
                ]
            path = folder / f"upload-{day.strftime('%Y%m%d')}-{group + 1}.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(header)
                writer.writerows(lines)
            written += 1
    return written


def seed_if_empty(conn, raw_dir=None) -> dict | None:
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return None
    return seed(conn, raw_dir)


def wipe(conn) -> None:
    with conn:
        for table in ("online_payments", "boundaries", "pipeline_runs", "trips", "jeepneys", "routes", "users"):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM sqlite_sequence")
