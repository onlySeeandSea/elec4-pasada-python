"""Builds the pipeline, runs it, and records the run in `pipeline_runs`."""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from .base import Pipeline, PipelineContext, PipelineError
from .stages import (AcquireStage, CleanStage, DeduplicateStage, EnrichStage, ReportStage, StoreStage,
                     ValidateStage)


def build_pipeline(conn, raw_dir, weather, holidays, today: str | None = None) -> Pipeline:
    return Pipeline([
        AcquireStage(raw_dir),
        CleanStage(),
        ValidateStage(conn, today=today),
        DeduplicateStage(),
        EnrichStage(weather, holidays),
        StoreStage(conn),
        ReportStage(),
    ])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_rejects(path: Path, rejects) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["file", "line", "reason", "original"])
        for row, reason in rejects:
            writer.writerow([row.source_file, row.line_no, reason, json.dumps(row.data, default=str)])


def run_pipeline(conn, raw_dir, rejects_dir, weather, holidays, run_by: int | None = None, today: str | None = None) -> dict:
    """Run every stage once. Returns a summary dict (also saved in pipeline_runs)."""
    started = _now()
    cursor = conn.execute("INSERT INTO pipeline_runs (started_at, status, run_by) VALUES (?, 'running', ?)", (started, run_by))
    run_id = cursor.lastrowid
    conn.commit()

    ctx = PipelineContext()
    status, error = "success", None
    try:
        build_pipeline(conn, raw_dir, weather, holidays, today).run(ctx)
    except PipelineError as exc:
        status, error = "failed", str(exc)

    rejects_file = None
    if ctx.rejects:
        rejects_file = Path(rejects_dir) / f"run-{run_id}-rejects.csv"
        write_rejects(rejects_file, ctx.rejects)

    stats = ctx.stats
    already_imported = stats.get("already_in_db", 0)
    conn.execute(
        "UPDATE pipeline_runs SET finished_at = ?, status = ?, files = ?, rows_read = ?, rows_valid = ?, "
        "rows_stored = ?, duplicates = ?, rejected = ?, stage_log = ? WHERE id = ?",
        (_now(), status, stats.get("files", 0), stats.get("rows_read", 0), stats.get("rows_valid", 0),
         stats.get("rows_stored", 0), already_imported, len(ctx.rejects),
         json.dumps({"stages": ctx.log, "error": error, "report": ctx.report,
                     "weather_source": stats.get("weather_source"), "holiday_source": stats.get("holiday_source"),
                     "rejects_file": rejects_file.name if rejects_file else None}),
         run_id),
    )
    conn.commit()
    return {
        "run_id": run_id, "status": status, "error": error, "stats": stats, "stages": ctx.log,
        "report": ctx.report, "rejected": [{"file": r.source_file, "line": r.line_no, "reason": why} for r, why in ctx.rejects],
    }
