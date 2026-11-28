import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from pasada.db import connect
from pasada.pipeline import Pipeline, PipelineContext, PipelineStage, Row, StageFailed, build_pipeline, run_pipeline
from pasada.pipeline.stages import (AcquireStage, CleanStage, DeduplicateStage, ReportStage, StoreStage, ValidateStage,
                                    find_csv_files)
from pasada.services.external import HolidayService, WeatherService

from .fakes import FakeResponse, FakeSession, offline

HEADER = ["date", "time", "plate", "route", "driver_email", "regular", "discounted", "collected"]
TODAY = "2026-11-28"


def small_database():
    """One route, one operator, one driver, one jeepney."""
    conn = connect(":memory:")
    conn.execute("INSERT INTO users (id, full_name, email, role, password_hash) VALUES (1, 'Op One', 'op@test.ph', 'operator', 'x')")
    conn.execute("INSERT INTO users (id, full_name, email, role, password_hash) VALUES (2, 'Dri Ver', 'driver@test.ph', 'driver', 'x')")
    conn.execute("INSERT INTO routes (id, code, origin, destination, distance_km) VALUES (1, 'DGP-CAL', 'Dagupan City', 'Calasiao', 6.5)")
    conn.execute("INSERT INTO routes (id, code, origin, destination, distance_km) VALUES (2, 'DGP-LNG', 'Dagupan City', 'Lingayen', 18)")
    conn.execute("INSERT INTO jeepneys (id, plate_no, capacity, operator_id, driver_id, route_id) VALUES (1, 'ABC 123', 20, 1, 2, 1)")
    conn.commit()
    return conn


def write_csv(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerows(rows)


def services():
    weather = WeatherService("https://w.test", 0, 0, session=FakeSession(FakeResponse(200, {
        "daily": {"time": ["2026-11-26", "2026-11-27"], "precipitation_sum": [0.0, 18.5]}})))
    holidays = HolidayService("https://h.test", session=FakeSession(FakeResponse(200, [{"date": "2026-11-27", "localName": "Test Day"}])))
    return weather, holidays


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.raw = self.tmp / "raw"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class FindCsvFilesTest(TempDirTestCase):
    def test_finds_files_in_nested_folders(self):
        write_csv(self.raw / "a.csv", [])
        write_csv(self.raw / "2026-11" / "week-4" / "b.csv", [])
        write_csv(self.raw / "2026-11" / "week-4" / "deeper" / "c.CSV", [])
        (self.raw / "2026-11" / "notes.txt").write_text("not a csv")
        names = [p.name for p in find_csv_files(self.raw)]
        self.assertEqual(sorted(names), ["a.csv", "b.csv", "c.CSV"])

    def test_empty_folder_gives_empty_list(self):
        self.raw.mkdir()
        self.assertEqual(find_csv_files(self.raw), [])


class StageTest(TempDirTestCase):
    def test_every_stage_inherits_from_pipeline_stage(self):
        for cls in (AcquireStage, CleanStage, ValidateStage, DeduplicateStage, StoreStage, ReportStage):
            self.assertTrue(issubclass(cls, PipelineStage), cls)
            self.assertIsNot(cls.process, PipelineStage.process)

    def test_acquire_fails_clearly_when_the_folder_is_missing(self):
        with self.assertRaises(StageFailed) as ctx:
            AcquireStage(self.tmp / "nope").run(PipelineContext())
        self.assertEqual(ctx.exception.stage, "Acquire")

    def test_acquire_sets_aside_a_file_with_missing_columns(self):
        (self.raw).mkdir()
        (self.raw / "bad.csv").write_text("date,plate\n2026-11-27,ABC 123\n")
        ctx = AcquireStage(self.raw).run(PipelineContext())
        self.assertEqual(len(ctx.rows), 0)
        self.assertIn("missing columns", ctx.rejects[0][1])

    def test_clean_fixes_plates_routes_emails_and_drops_blank_lines(self):
        ctx = PipelineContext(rows=[
            Row({"plate": "abc-123", "route": " dgp-cal ", "driver_email": " DRIVER@test.ph ", "time": "6:00"}, "f.csv", 2),
            Row({"plate": "", "route": "", "driver_email": "", "time": ""}, "f.csv", 3),
        ])
        CleanStage().run(ctx)
        self.assertEqual(len(ctx.rows), 1)
        self.assertEqual((ctx.rows[0].data["plate"], ctx.rows[0].data["route"], ctx.rows[0].data["driver_email"]),
                         ("ABC 123", "DGP-CAL", "driver@test.ph"))

    def test_validate_explains_each_rejection(self):
        conn = small_database()
        base = {"date": "2026-11-27", "time": "06:00", "plate": "ABC 123", "route": "DGP-CAL",
                "driver_email": "driver@test.ph", "regular": "10", "discounted": "2", "collected": "200"}
        cases = {
            "unknown plate": {"plate": "ZZZ 999"},
            "unknown route": {"route": "XXX-YYY"},
            "not franchised": {"route": "DGP-LNG"},
            "not the assigned driver": {"driver_email": "other@test.ph"},
            "future": {"date": "2026-12-25"},
            "no passengers": {"regular": "0", "discounted": "0"},
            "time": {"time": "6pm"},
        }
        rows = [Row({**base, **change}, "f.csv", i) for i, change in enumerate(cases.values(), start=2)]
        rows.append(Row(dict(base), "f.csv", 99))
        ctx = ValidateStage(conn, today=TODAY).run(PipelineContext(rows=rows))
        self.assertEqual(len(ctx.rows), 1)
        self.assertEqual(ctx.rows[0].data["jeepney_id"], 1)
        for (expected, _), (_, reason) in zip(cases.items(), ctx.rejects):
            self.assertIn(expected, reason)

    def test_deduplicate_uses_jeepney_date_and_time(self):
        trip = {"jeepney_id": 1, "trip_date": "2026-11-27", "departure_time": "06:00"}
        ctx = DeduplicateStage().run(PipelineContext(rows=[Row(dict(trip), "a", 2), Row(dict(trip), "b", 5),
                                                          Row({**trip, "departure_time": "07:00"}, "a", 3)]))
        self.assertEqual(len(ctx.rows), 2)
        self.assertEqual(ctx.rejects[0][1], "duplicate of an earlier line")

    def test_pipeline_needs_stages_and_runs_them_in_order(self):
        with self.assertRaises(ValueError):
            Pipeline([])
        order = []

        class Mark(PipelineStage):
            def __init__(self, name):
                self.name = name

            def process(self, ctx):
                order.append(self.name)

        ctx = Pipeline([Mark("one"), Mark("two"), Mark("three")]).run()
        self.assertEqual(order, ["one", "two", "three"])
        self.assertEqual([s["stage"] for s in ctx.log], order)

    def test_unexpected_errors_become_stage_failed(self):
        class Broken(PipelineStage):
            name = "Broken"

            def process(self, ctx):
                raise KeyError("oops")

        with self.assertRaises(StageFailed):
            Broken().run(PipelineContext())


class FullRunTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.conn = small_database()
        good = [
            ["2026-11-26", "6:00", "abc-123", "dgp-cal", " driver@test.ph", "10", "2", "214"],
            ["2026-11-27", "06:30", "ABC 123", "DGP-CAL", "driver@test.ph", "12", "0", "100"],   # short collection
        ]
        write_csv(self.raw / "2026-11" / "week-4" / "upload-1.csv", good)
        write_csv(self.raw / "2026-11" / "week-4" / "late" / "upload-2.csv", [
            good[0],                                                                          # repeat of file 1
            ["2026-11-27", "07:00", "ZZZ 999", "DGP-CAL", "driver@test.ph", "5", "0", "70"],  # unknown plate
        ])

    def test_imports_good_rows_enriches_them_and_records_the_run(self):
        weather, holidays = services()
        result = run_pipeline(self.conn, self.raw, self.tmp / "rejects", weather, holidays, today=TODAY)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["stats"]["files"], 2)
        self.assertEqual(result["stats"]["rows_stored"], 2)
        self.assertEqual(len(result["rejected"]), 2)

        trips = [dict(r) for r in self.conn.execute("SELECT * FROM trips ORDER BY trip_date")]
        self.assertEqual(trips[0]["departure_time"], "06:00")
        self.assertEqual(trips[0]["expected_fare"], 10 * 18.50 + 2 * 14.75)   # 6.5 km: 13 + 3 x 1.80
        self.assertEqual(trips[1]["rain_mm"], 18.5)
        self.assertEqual(trips[1]["is_holiday"], 1)
        self.assertEqual(trips[1]["source"], "pipeline")
        self.assertEqual(len(result["report"]["short_collections"]), 1)

        run = dict(self.conn.execute("SELECT * FROM pipeline_runs").fetchone())
        self.assertEqual((run["status"], run["rows_stored"], run["rejected"]), ("success", 2, 2))
        self.assertEqual(len(json.loads(run["stage_log"])["stages"]), 7)
        self.assertTrue((self.tmp / "rejects" / f"run-{run['id']}-rejects.csv").exists())

    def test_running_twice_stores_nothing_new(self):
        weather, holidays = services()
        run_pipeline(self.conn, self.raw, self.tmp / "rejects", weather, holidays, today=TODAY)
        second = run_pipeline(self.conn, self.raw, self.tmp / "rejects", weather, holidays, today=TODAY)
        self.assertEqual(second["stats"]["rows_stored"], 0)
        self.assertEqual(second["stats"]["already_in_db"], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM trips").fetchone()[0], 2)

    def test_works_offline_with_fallbacks(self):
        weather = WeatherService("https://w.test", 0, 0, session=offline())
        holidays = HolidayService("https://h.test", session=offline())
        with self.assertLogs("pasada.services.external", level="WARNING"):
            result = run_pipeline(self.conn, self.raw, self.tmp / "rejects", weather, holidays, today=TODAY)
        self.assertEqual(result["stats"]["rows_stored"], 2)
        self.assertEqual(result["stats"]["weather_source"], "fallback")
        self.assertIsNone(self.conn.execute("SELECT rain_mm FROM trips LIMIT 1").fetchone()[0])

    def test_a_failed_stage_is_recorded_as_failed(self):
        weather, holidays = services()
        result = run_pipeline(self.conn, self.tmp / "missing", self.tmp / "rejects", weather, holidays, today=TODAY)
        self.assertEqual(result["status"], "failed")
        self.assertIn("Acquire failed", result["error"])
        self.assertEqual(self.conn.execute("SELECT status FROM pipeline_runs").fetchone()[0], "failed")

    def test_build_pipeline_has_seven_stages(self):
        weather, holidays = services()
        self.assertEqual(len(build_pipeline(self.conn, self.raw, weather, holidays)), 7)


if __name__ == "__main__":
    unittest.main()
