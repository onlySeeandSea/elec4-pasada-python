"""SQLite connection handling and the database schema."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from flask import current_app, g

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone         TEXT,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'operator', 'driver', 'passenger')),
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS routes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL UNIQUE,
    origin      TEXT NOT NULL,
    destination TEXT NOT NULL,
    distance_km REAL NOT NULL CHECK (distance_km > 0),
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS jeepneys (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    plate_no    TEXT NOT NULL UNIQUE,
    body_name   TEXT,
    capacity    INTEGER NOT NULL CHECK (capacity BETWEEN 8 AND 40),
    operator_id INTEGER NOT NULL REFERENCES users(id),
    driver_id   INTEGER UNIQUE REFERENCES users(id),
    route_id    INTEGER NOT NULL REFERENCES routes(id),
    boundary_rate REAL NOT NULL DEFAULT 1000 CHECK (boundary_rate > 0)  -- what the driver pays the operator per working day
);

CREATE TABLE IF NOT EXISTS trips (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_date       TEXT NOT NULL,
    departure_time  TEXT NOT NULL,
    jeepney_id      INTEGER NOT NULL REFERENCES jeepneys(id),
    driver_id       INTEGER NOT NULL REFERENCES users(id),
    route_id        INTEGER NOT NULL REFERENCES routes(id),
    regular_pax     INTEGER NOT NULL CHECK (regular_pax >= 0),
    discounted_pax  INTEGER NOT NULL CHECK (discounted_pax >= 0),
    fare_collected  REAL NOT NULL CHECK (fare_collected >= 0),
    expected_fare   REAL NOT NULL,
    rain_mm         REAL,
    is_holiday      INTEGER NOT NULL DEFAULT 0,
    source          TEXT NOT NULL DEFAULT 'app' CHECK (source IN ('app', 'pipeline', 'seed')),
    source_file     TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (jeepney_id, trip_date, departure_time)
);

-- One boundary per jeepney per day it ran: what the driver owes the operator for that day.
CREATE TABLE IF NOT EXISTS boundaries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    jeepney_id  INTEGER NOT NULL REFERENCES jeepneys(id),
    driver_id   INTEGER NOT NULL REFERENCES users(id),
    operator_id INTEGER NOT NULL REFERENCES users(id),
    work_date   TEXT NOT NULL,
    amount      REAL NOT NULL CHECK (amount > 0),
    status      TEXT NOT NULL DEFAULT 'unpaid' CHECK (status IN ('unpaid', 'paid')),
    method      TEXT CHECK (method IN ('cash', 'xendit')),
    receipt_no  TEXT UNIQUE,
    reference   TEXT,                 -- Xendit invoice ID for online payments
    paid_at     TEXT,
    UNIQUE (jeepney_id, work_date)
);

-- One row per Xendit checkout a driver starts (TEST MODE ONLY).
CREATE TABLE IF NOT EXISTS online_payments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    boundary_id  INTEGER NOT NULL REFERENCES boundaries(id),
    driver_id    INTEGER NOT NULL REFERENCES users(id),
    external_id  TEXT NOT NULL UNIQUE,
    invoice_id   TEXT UNIQUE,
    amount       REAL NOT NULL CHECK (amount > 0),
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'expired', 'review')),
    checkout_url TEXT,
    channel      TEXT,
    note         TEXT,
    expires_at   TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Every unit that can take a booked ride: jeepneys (special trips), tricycles, motorcycle taxis, cars.
CREATE TABLE IF NOT EXISTS vehicles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_type    TEXT NOT NULL CHECK (vehicle_type IN ('jeepney', 'tricycle', 'motorcycle', 'car')),
    plate_no        TEXT NOT NULL UNIQUE,
    label           TEXT,
    seats           INTEGER NOT NULL CHECK (seats BETWEEN 1 AND 40),
    driver_id       INTEGER UNIQUE REFERENCES users(id),
    operator_id     INTEGER REFERENCES users(id),
    jeepney_id      INTEGER UNIQUE REFERENCES jeepneys(id),
    status          TEXT NOT NULL DEFAULT 'offline' CHECK (status IN ('offline', 'available', 'busy')),
    lat             REAL,
    lng             REAL,
    heading         REAL,
    location_at     TEXT,
    location_source TEXT CHECK (location_source IN ('seed', 'gps', 'simulated'))
);

-- A ride a passenger books. Paths are JSON lists of [lng, lat] from the routing service.
CREATE TABLE IF NOT EXISTS bookings (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    passenger_id     INTEGER NOT NULL REFERENCES users(id),
    vehicle_type     TEXT NOT NULL CHECK (vehicle_type IN ('jeepney', 'tricycle', 'motorcycle', 'car')),
    passengers       INTEGER NOT NULL DEFAULT 1 CHECK (passengers BETWEEN 1 AND 40),
    vehicle_id       INTEGER REFERENCES vehicles(id),
    driver_id        INTEGER REFERENCES users(id),
    pickup_name      TEXT NOT NULL,
    pickup_lat       REAL NOT NULL,
    pickup_lng       REAL NOT NULL,
    dropoff_name     TEXT NOT NULL,
    dropoff_lat      REAL NOT NULL,
    dropoff_lng      REAL NOT NULL,
    distance_km      REAL NOT NULL CHECK (distance_km >= 0),
    duration_min     REAL NOT NULL,
    fare             REAL NOT NULL CHECK (fare >= 0),
    route_path       TEXT NOT NULL,
    route_source     TEXT NOT NULL,
    approach_path    TEXT,
    status           TEXT NOT NULL DEFAULT 'requested'
                     CHECK (status IN ('requested', 'accepted', 'on_trip', 'completed', 'cancelled')),
    tracking         TEXT NOT NULL DEFAULT 'none' CHECK (tracking IN ('none', 'gps', 'simulated')),
    sim_started_at   TEXT,
    cancel_reason    TEXT,
    requested_at     TEXT NOT NULL,
    accepted_at      TEXT,
    picked_up_at     TEXT,
    completed_at     TEXT,
    cancelled_at     TEXT
);

-- GPS points a driver's phone sent during a booking (the trail drawn behind the vehicle).
CREATE TABLE IF NOT EXISTS trail_points (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id  INTEGER NOT NULL REFERENCES bookings(id),
    lat         REAL NOT NULL,
    lng         REAL NOT NULL,
    heading     REAL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL,
    files       INTEGER NOT NULL DEFAULT 0,
    rows_read   INTEGER NOT NULL DEFAULT 0,
    rows_valid  INTEGER NOT NULL DEFAULT 0,
    rows_stored INTEGER NOT NULL DEFAULT 0,
    duplicates  INTEGER NOT NULL DEFAULT 0,  -- rows already in the database from an earlier run
    rejected    INTEGER NOT NULL DEFAULT 0,
    stage_log   TEXT,
    run_by      INTEGER REFERENCES users(id)
);
"""


def connect(path: str) -> sqlite3.Connection:
    """Open a connection with rows that behave like dicts."""
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, detect_types=0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _upgrade(conn)
    return conn


def _upgrade(conn: sqlite3.Connection) -> None:
    """Bring older local databases up to date (CREATE TABLE IF NOT EXISTS skips existing tables)."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(jeepneys)")}
    if "boundary_rate" not in columns:
        conn.execute("ALTER TABLE jeepneys ADD COLUMN boundary_rate REAL NOT NULL DEFAULT 1000")
        conn.commit()
    users_sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()[0]
    if "'passenger'" not in users_sql:
        # SQLite cannot change a CHECK constraint, so copy the table into one that allows passengers.
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript('''
            BEGIN;
            CREATE TABLE users_new (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name     TEXT NOT NULL,
                email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
                phone         TEXT,
                role          TEXT NOT NULL CHECK (role IN ('admin', 'operator', 'driver', 'passenger')),
                password_hash TEXT NOT NULL,
                created_at    TEXT NOT NULL DEFAULT (datetime('now'))
            );
            INSERT INTO users_new SELECT id, full_name, email, phone, role, password_hash, created_at FROM users;
            DROP TABLE users;
            ALTER TABLE users_new RENAME TO users;
            COMMIT;
        ''')
        conn.execute("PRAGMA foreign_keys = ON")


def get_db() -> sqlite3.Connection:
    """One connection per request, stored on flask.g.

    Tests can pass an existing connection through app.config["DB_CONNECTION"]
    so an in-memory database survives between requests.
    """
    if "db" not in g:
        shared = current_app.config.get("DB_CONNECTION")
        g.db = shared if shared is not None else connect(current_app.config["DATABASE"])
        g.db_shared = shared is not None
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None and not g.pop("db_shared", False):
        db.close()


def rows(cursor) -> list[dict]:
    return [dict(r) for r in cursor.fetchall()]
