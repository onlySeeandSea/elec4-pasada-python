# AI slop: before and after

These files show an unreviewed AI first draft. They are **not** part of the app: Flask never serves this folder, and it must never be deployed. The comparison page in the running app is `/compare`.

## slop_dashboard.html vs the real dashboard

| Problem in the draft | What Pasada does |
|---|---|
| Neon gradient text on near-black, glow shadows: looks like every "AI dashboard" template | A look from the subject: route names lettered like jeepney signboards, asphalt gray, plain white panels |
| "Revolutionizing Transport 🚀", "unlock synergy" | Says what the page is: "Cooperative dashboard, Nov 15 to Nov 28" |
| Invented numbers: "AI Confidence 99%", "Carbon Saved 1.2T", "Happiness 4.9★" | Only figures the database can back up: trips, passengers, fares, collected vs expected, short trips |
| `430240.0` | `₱430,240.00` |
| "AI Insight" that says nothing | A short-collection count you can click through to the trips |
| Uppercase, letter-spaced 12 px labels in cyan | Sentence-case labels in readable gray |
| Fixed 3-column grid with 60 px side padding | Layout tested at 390 px wide; tables scroll sideways |
| Emoji as the only icons (🔔 ⚙️ 👤 do nothing) | Every control is a labeled button or link that works |

## slop_pipeline.py vs pasada/pipeline/

| Problem | Fix in the real code |
|---|---|
| One function does everything | Seven `PipelineStage` subclasses, each testable on its own |
| SQL built with `+` from CSV values (SQL injection) | `?` placeholders in `StoreStage` |
| Bare `except: pass` hides every error | `RowRejected` for bad rows (saved with a reason), `StageFailed` stops the run with a message |
| Mutable default argument `rows=[]` and a global `results` list | A fresh `PipelineContext` for every run |
| File opened and never closed | `with path.open(...)` |
| No validation: unknown plates, negative passengers and future dates go in | `ValidateStage` checks each value and looks up the jeepney, route and driver |
| Running it twice doubles every trip | `UNIQUE (jeepney_id, trip_date, departure_time)` plus `DeduplicateStage` |
| Fare rule copied inline (`* 10.4`) with no rounding | One `fares.py` module used by the app, the API and the pipeline |
| Runs on import, prints "Done!!! 🎉" | Called from the Pipeline page or `POST /api/pipeline/run`; results saved in `pipeline_runs` |
| No tests | `tests/test_pipeline.py` |
