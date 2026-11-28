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
    role          TEXT NOT NULL CHECK (role IN ('admin', 'operator', 'driver')),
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
    route_id    INTEGER NOT NULL REFERENCES routes(id)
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
    return conn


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
