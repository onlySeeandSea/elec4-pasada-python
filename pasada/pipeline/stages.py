"""The seven stages of the trip-log pipeline.

Drivers' trip logs arrive as CSV files under data/raw/ (one folder per month,
sub-folders per week). The pipeline turns them into clean rows in `trips`.

    Acquire -> Clean -> Validate -> Deduplicate -> Enrich -> Store -> Report
"""
from __future__ import annotations

import csv
import os
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from .. import fares
from ..validation import normalize_plate, parse_date, parse_int, parse_money, parse_time
from .base import PipelineContext, PipelineStage, Row, RowRejected, StageFailed

REQUIRED_COLUMNS = {"date", "time", "plate", "route", "driver_email", "regular", "discounted", "collected"}


def find_csv_files(folder: str | Path) -> list[Path]:
    """Recursively list every .csv file under `folder`, sorted by path.

    Written as a recursive function on purpose (instead of os.walk) so the
    recursion is easy to see: a folder's files = its own .csv files + the
    files of each sub-folder.
    """
    folder = Path(folder)
    found: list[Path] = []
    with os.scandir(folder) as entries:
        for entry in sorted(entries, key=lambda e: e.name):
            if entry.is_dir():
                found.extend(find_csv_files(entry.path))      # recursive call
            elif entry.is_file() and entry.name.lower().endswith(".csv"):
                found.append(Path(entry.path))
    return found


def read_rows(path: Path, root: Path):
    """Generator: yields one Row per CSV line, without loading the whole file first."""
    relative = path.relative_to(root).as_posix()
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise RowRejected(f"{relative} is missing columns: {', '.join(sorted(missing))}")
        for line_no, record in enumerate(reader, start=2):  # line 1 is the header
            yield Row(data=dict(record), source_file=relative, line_no=line_no)


class AcquireStage(PipelineStage):
    name = "Acquire"
    description = "Find every CSV under data/raw (recursively) and read its rows"

    def __init__(self, raw_dir: str | Path):
        self.raw_dir = Path(raw_dir)

    def process(self, ctx: PipelineContext) -> None:
        if not self.raw_dir.is_dir():
            raise StageFailed(self.name, f"folder not found: {self.raw_dir}")
        ctx.files = find_csv_files(self.raw_dir)
        for path in ctx.files:
            try:
                ctx.rows.extend(read_rows(path, self.raw_dir))
            except RowRejected as exc:
                ctx.reject(Row({}, path.relative_to(self.raw_dir).as_posix(), 1), exc.reason)
        ctx.stats["files"] = len(ctx.files)
        ctx.stats["rows_read"] = len(ctx.rows)


class CleanStage(PipelineStage):
    name = "Clean"
    description = "Trim spaces, fix letter case, plate and time formats"

    def process(self, ctx: PipelineContext) -> None:
        for row in ctx.rows:
            d = {k.strip().lower(): (v or "").strip() for k, v in row.data.items() if k}
            d["plate"] = normalize_plate(d.get("plate"))
            d["route"] = d.get("route", "").upper().replace(" ", "")
            d["driver_email"] = d.get("driver_email", "").lower()
            row.data = d
        # blank lines in a CSV become empty rows: drop them quietly
        ctx.rows = [r for r in ctx.rows if any(r.data.values())]


class ValidateStage(PipelineStage):
    name = "Validate"
    description = "Check each value and look up the jeepney, route and driver"

    def __init__(self, conn, today: str | None = None):
        self.conn = conn
        self.today = today or date.today().isoformat()

    def process(self, ctx: PipelineContext) -> None:
        jeepneys = {r["plate_no"]: dict(r) for r in self.conn.execute(
            "SELECT j.id, j.plate_no, j.route_id, j.driver_id, u.email AS driver_email "
            "FROM jeepneys j LEFT JOIN users u ON u.id = j.driver_id")}
        routes = {r["code"]: dict(r) for r in self.conn.execute("SELECT id, code, distance_km FROM routes")}
        valid = []
        for row in ctx.rows:
            try:
                valid.append(self.check(row, jeepneys, routes))
            except RowRejected as exc:
                ctx.reject(row, exc.reason)
        ctx.rows = valid
        ctx.stats["rows_valid"] = len(valid)

    def check(self, row: Row, jeepneys: dict, routes: dict) -> Row:
        d = row.data
        errors: dict[str, str] = {}
        trip = {
            "trip_date": parse_date(d.get("date"), "date", errors),
            "departure_time": parse_time(d.get("time"), "time", errors),
            "regular_pax": parse_int(d.get("regular"), "regular", errors, 0, 60),
            "discounted_pax": parse_int(d.get("discounted") or 0, "discounted", errors, 0, 60),
            "fare_collected": parse_money(d.get("collected"), "collected", errors, 10_000),
        }
        if errors:
            raise RowRejected("; ".join(f"{k} {v}" for k, v in errors.items()))
        if trip["trip_date"] > self.today:
            raise RowRejected("date is in the future")
        jeep = jeepneys.get(d["plate"])
        if jeep is None:
            raise RowRejected(f"unknown plate {d['plate'] or '(blank)'}")
        route = routes.get(d["route"])
        if route is None:
            raise RowRejected(f"unknown route {d['route'] or '(blank)'}")
        if route["id"] != jeep["route_id"]:
            raise RowRejected(f"{d['plate']} is not franchised for route {d['route']}")
        if jeep["driver_email"] != d["driver_email"]:
            raise RowRejected(f"{d['driver_email'] or '(blank)'} is not the assigned driver of {d['plate']}")
        if trip["regular_pax"] + trip["discounted_pax"] == 0:
            raise RowRejected("no passengers recorded")
        trip.update(jeepney_id=jeep["id"], driver_id=jeep["driver_id"], route_id=route["id"], distance_km=route["distance_km"])
        row.data = trip
        return row


class DeduplicateStage(PipelineStage):
    name = "Deduplicate"
    description = "Drop repeated trips (same jeepney, date and time) using a set"

    def process(self, ctx: PipelineContext) -> None:
        seen: set[tuple] = set()
        unique = []
        for row in ctx.rows:
            key = (row.data["jeepney_id"], row.data["trip_date"], row.data["departure_time"])
            if key in seen:
                ctx.reject(row, "duplicate of an earlier line")
                continue
            seen.add(key)
            unique.append(row)
        ctx.stats["in_file_duplicates"] = len(ctx.rows) - len(unique)
        ctx.rows = unique


class EnrichStage(PipelineStage):
    name = "Enrich"
    description = "Add the expected fare, rainfall (Open-Meteo) and holidays (Nager.Date)"

    def __init__(self, weather, holidays):
        self.weather = weather
        self.holidays = holidays

    def process(self, ctx: PipelineContext) -> None:
        dates = sorted({r.data["trip_date"] for r in ctx.rows})
        rain = self.weather.rain_for(dates) if dates else {}
        holiday_dates = self.holidays.holiday_dates(int(d[:4]) for d in dates) if dates else set()
        for row in ctx.rows:
            t = row.data
            t["expected_fare"] = fares.expected_collection(t["distance_km"], t["regular_pax"], t["discounted_pax"])
            t["rain_mm"] = rain.get(t["trip_date"])
            t["is_holiday"] = int(t["trip_date"] in holiday_dates)
        ctx.stats["weather_source"] = self.weather.source
        ctx.stats["holiday_source"] = self.holidays.source


class StoreStage(PipelineStage):
    name = "Store"
    description = "Insert new trips; trips already in the database are skipped"

    def __init__(self, conn):
        self.conn = conn

    def process(self, ctx: PipelineContext) -> None:
        stored = 0
        with self.conn:  # one transaction: all rows or none
            for row in ctx.rows:
                t = row.data
                cursor = self.conn.execute(
                    "INSERT OR IGNORE INTO trips (trip_date, departure_time, jeepney_id, driver_id, route_id, "
                    "regular_pax, discounted_pax, fare_collected, expected_fare, rain_mm, is_holiday, source, source_file) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pipeline', ?)",
                    (t["trip_date"], t["departure_time"], t["jeepney_id"], t["driver_id"], t["route_id"],
                     t["regular_pax"], t["discounted_pax"], t["fare_collected"], t["expected_fare"],
                     t["rain_mm"], t["is_holiday"], row.source_file),
                )
                stored += cursor.rowcount
        ctx.stats["rows_stored"] = stored
        ctx.stats["already_in_db"] = len(ctx.rows) - stored


class ReportStage(PipelineStage):
    name = "Report"
    description = "Summarize by route and flag trips that collected under 90% of the expected fare"

    SHORT_THRESHOLD = 0.9

    def process(self, ctx: PipelineContext) -> None:
        by_route = defaultdict(lambda: {"trips": 0, "passengers": 0, "collected": 0.0, "expected": 0.0})
        short = []
        for row in ctx.rows:
            t = row.data
            summary = by_route[t["route_id"]]
            summary["trips"] += 1
            summary["passengers"] += t["regular_pax"] + t["discounted_pax"]
            summary["collected"] = round(summary["collected"] + t["fare_collected"], 2)
            summary["expected"] = round(summary["expected"] + t["expected_fare"], 2)
            if t["expected_fare"] and t["fare_collected"] < t["expected_fare"] * self.SHORT_THRESHOLD:
                short.append({"file": row.source_file, "line": row.line_no, "date": t["trip_date"],
                              "time": t["departure_time"], "collected": t["fare_collected"], "expected": t["expected_fare"]})
        reasons = Counter(reason for _, reason in ctx.rejects)
        ctx.report = {
            "by_route": dict(by_route),
            "short_collections": short,
            "reject_reasons": dict(reasons.most_common()),
        }
