"""Sample data for Pasada. Every person, plate and jeepney name is made up.

Creates (see README "Sample data"):
    20 admins, 20 operators, 70 drivers, 20 passengers   (password: DEMO_PASSWORD)
    22 routes from Dagupan City, 40 jeepneys, trips for the last 12 days
    70 bookable vehicles (the 40 jeepneys for special trips, 10 tricycles, 10 motorcycle taxis, 10 cars), 30 past bookings
    raw CSV trip logs in data/raw/ for the pipeline to import (with a few bad rows on purpose)
"""
from __future__ import annotations

import csv
import json
import random
from datetime import date, datetime, timedelta, timezone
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


# Drivers 41-70 drive the ride-booking units: 41-50 tricycles, 51-60 motorcycle taxis, 61-70 cars.
RIDE_UNITS = [("tricycle", 41, 10), ("motorcycle", 51, 10), ("car", 61, 10)]
TODA = ["Pantal TODA", "Tapuac TODA", "Bonuan TODA", "Lucao TODA", "Calasiao TODA"]


def sample_users() -> list[dict]:
    users, n = [], 0
    for role, count, first_no in (("admin", 20, 1), ("operator", 20, 1), ("driver", 40, 1), ("driver", 30, 41), ("passenger", 20, 1)):
        for i in range(first_no, first_no + count):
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

    ids: dict[str, list[int]] = {"admin": [], "operator": [], "driver": [], "passenger": []}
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
        vehicles, bookings = seed_rides(conn, rng, ids, plates)

    raw_files = write_raw_logs(Path(raw_dir), jeepneys, emails, rng, today) if raw_dir else 0
    return {"admins": 20, "operators": 20, "drivers": 70, "passengers": 20, "routes": len(ROUTES), "jeepneys": len(jeepneys),
            "trips": trips, "boundaries": boundaries, "vehicles": vehicles, "bookings": bookings, "raw_files": raw_files}


def _near(rng: random.Random, place: dict, km: float) -> tuple[float, float]:
    """A random point within about `km` of a landmark."""
    return (round(place["lat"] + rng.uniform(-km, km) / 111, 6), round(place["lng"] + rng.uniform(-km, km) / 107, 6))


def seed_rides(conn, rng: random.Random, ids: dict, plates: set) -> tuple[int, int]:
    """Vehicles that take bookings, their parked positions, and past bookings for the passengers."""
    from .bookings import sync_jeepney_vehicles
    from .rides import fare, eta_minutes
    from .services.routing import LANDMARKS, RoutingService
    from . import geo

    sync_jeepney_vehicles(conn)
    by_name = {p["name"]: p for p in LANDMARKS}
    # Units wait close to town centers (within about 300 m) so they sit on streets, not in the fishponds.
    terminals = [by_name[n] for n in ("Dagupan City Plaza", "Tapuac, Dagupan", "Calasiao town proper", "Mangaldan town proper",
                                      "Binmaley town proper", "Lingayen town proper", "San Carlos City proper", "Manaoag town proper")]
    # A few jeepneys are free for special trips today; the rest are on their routes.
    for n, row in enumerate(conn.execute("SELECT id FROM vehicles WHERE vehicle_type = 'jeepney' AND driver_id IS NOT NULL ORDER BY id").fetchall()):
        lat, lng = _near(rng, terminals[n % len(terminals)], 0.3)
        conn.execute("UPDATE vehicles SET status = ?, lat = ?, lng = ?, heading = ?, location_source = 'seed' WHERE id = ?",
                     ("available" if n % 4 == 0 else "offline", lat, lng, rng.randint(0, 359), row["id"]))
    spots = {"tricycle": ["Pantal, Dagupan", "Tapuac, Dagupan", "Bonuan Binloc, Dagupan", "Dagupan City Plaza", "Calasiao town proper"],
             "motorcycle": ["Dagupan City Plaza", "Mangaldan town proper", "Calasiao town proper", "Binmaley town proper"],
             "car": ["Dagupan City Plaza", "Lingayen town proper", "San Carlos City proper", "Mangaldan town proper"]}
    seats = {"tricycle": 3, "motorcycle": 1, "car": 4}
    for vehicle_type, first, count in RIDE_UNITS:
        for k in range(count):
            driver_id = ids["driver"][first - 1 + k]
            spot = by_name[spots[vehicle_type][k % len(spots[vehicle_type])]]
            lat, lng = _near(rng, spot, 0.35)
            if vehicle_type == "car":
                plate, label = _plate(rng, plates), rng.choice(["Sedan", "Hatchback", "MPV"])
            else:
                plate = f"{'TR' if vehicle_type == 'tricycle' else 'MC'}-{rng.randint(1000, 9999)}"
                while plate in plates:
                    plate = f"{plate[:3]}{rng.randint(1000, 9999)}"
                plates.add(plate)
                label = f"{TODA[k % len(TODA)]} #{k + 1:02d}" if vehicle_type == "tricycle" else "Motor taxi"
            conn.execute("""INSERT INTO vehicles (vehicle_type, plate_no, label, seats, driver_id, status, lat, lng, heading, location_source)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'seed')""",
                         (vehicle_type, plate, label, seats[vehicle_type], driver_id,
                          "offline" if k == count - 1 else "available", lat, lng, rng.randint(0, 359)))

    # Past bookings (paths are straight-line estimates; new bookings use real road routes).
    pairs = [("Dagupan City Plaza", "Tapuac, Dagupan", "tricycle"), ("Pantal, Dagupan", "Bonuan Binloc, Dagupan", "tricycle"),
             ("Dagupan City Plaza", "Calasiao town proper", "motorcycle"), ("Mangaldan town proper", "Dagupan City Plaza", "motorcycle"),
             ("Dagupan City Plaza", "Lingayen town proper", "car"), ("San Carlos City proper", "Dagupan City Plaza", "car"),
             ("Dagupan City Plaza", "Manaoag town proper", "jeepney"), ("Binmaley town proper", "Dagupan City Plaza", "car")]
    vehicles_by_type: dict[str, list] = {}
    for v in conn.execute("SELECT id, vehicle_type, driver_id FROM vehicles WHERE driver_id IS NOT NULL ORDER BY id").fetchall():
        vehicles_by_type.setdefault(v["vehicle_type"], []).append(v)
    now = datetime.now(timezone.utc)
    count = 0
    for n, passenger in enumerate(ids["passenger"]):
        for j in range(2 if n < 10 else 1):
            a, b, vehicle_type = pairs[(n + j * 3) % len(pairs)]
            start, end = by_name[a], by_name[b]
            route = RoutingService.estimate([start["lng"], start["lat"]], [end["lng"], end["lat"]])
            minutes = eta_minutes(vehicle_type, route["duration_min"])
            vehicle = vehicles_by_type[vehicle_type][(n + j) % len(vehicles_by_type[vehicle_type])]
            when = now - timedelta(days=1 + (n * 3 + j * 5) % 12, hours=rng.randint(0, 10))
            cancelled = (n + j) % 9 == 4
            stamp = lambda minutes_after: (when + timedelta(minutes=minutes_after)).isoformat(timespec="seconds")
            conn.execute("""
                INSERT INTO bookings (passenger_id, vehicle_type, passengers, vehicle_id, driver_id, pickup_name, pickup_lat,
                    pickup_lng, dropoff_name, dropoff_lat, dropoff_lng, distance_km, duration_min, fare, route_path, route_source,
                    status, tracking, cancel_reason, requested_at, accepted_at, picked_up_at, completed_at, cancelled_at)
                VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'estimate', ?, 'none', ?, ?, ?, ?, ?, ?)""",
                (passenger, vehicle_type, vehicle["id"], vehicle["driver_id"], a, start["lat"], start["lng"], b, end["lat"],
                 end["lng"], route["distance_km"], minutes, fare(vehicle_type, route["distance_km"], minutes),
                 json.dumps(geo.thin(route["path"])), "cancelled" if cancelled else "completed",
                 "Cancelled by the passenger" if cancelled else None, stamp(0), stamp(1),
                 None if cancelled else stamp(6), None if cancelled else stamp(6 + minutes), stamp(3) if cancelled else None))
            count += 1
    vehicles = conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0]
    return vehicles, count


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
        for table in ("trail_points", "bookings", "vehicles", "online_payments", "boundaries", "pipeline_runs", "trips",
                      "jeepneys", "routes", "users"):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM sqlite_sequence")
