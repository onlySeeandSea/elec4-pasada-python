"""Run the trip-log pipeline from the terminal and write a static HTML report.

    python scripts/run_pipeline.py
    python -m http.server 8000 --directory docs      # then open http://localhost:8000/pipeline-report.html

http.server only serves files; it cannot run Flask code. That is why this
script writes a finished HTML file that http.server can show.
"""
from __future__ import annotations

import html
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pasada.config import Config  # noqa: E402
from pasada.db import connect  # noqa: E402
from pasada.pipeline import run_pipeline  # noqa: E402
from pasada.seed import seed_if_empty  # noqa: E402
from pasada.services.external import HolidayService, WeatherService  # noqa: E402

REPORT = ROOT / "docs" / "pipeline-report.html"


def mermaid(result: dict) -> str:
    counts = {s["stage"]: s["rows_out"] for s in result["stages"]}
    stats = result["stats"]
    return f"""flowchart LR
  raw[("data/raw<br/>{stats.get('files', 0)} CSV files")] --> A["1 Acquire<br/>{counts.get('Acquire', 0)} rows"]
  A --> C["2 Clean<br/>{counts.get('Clean', 0)}"] --> V["3 Validate<br/>{counts.get('Validate', 0)} valid"]
  V --> D["4 Deduplicate<br/>{counts.get('Deduplicate', 0)}"] --> E["5 Enrich"] --> S["6 Store<br/>{stats.get('rows_stored', 0)} new"] --> R["7 Report"]
  V -. rejected .-> X[["rejects CSV<br/>{len(result['rejected'])} rows"]]
  D -. repeats .-> X"""


def write_report(result: dict) -> None:
    rows = "".join(f"<tr><td>{html.escape(r['file'])}</td><td>{r['line']}</td><td>{html.escape(r['reason'])}</td></tr>"
                   for r in result["rejected"]) or "<tr><td colspan=3>None</td></tr>"
    stages = "".join(f"<tr><td>{s['stage']}</td><td>{s['rows_in']}</td><td>{s['rows_out']}</td><td>{s['ms']}</td></tr>"
                     for s in result["stages"])
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Pasada pipeline report</title>
<style>body{{font:16px/1.5 Segoe UI,system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1e2125}}
table{{border-collapse:collapse;width:100%;margin-bottom:2rem}}td,th{{border-bottom:1px solid #ddd;padding:.4rem;text-align:left}}</style></head>
<body><h1>Pipeline run {result['run_id']}: {result['status']}</h1>
<p>Written {datetime.now():%Y-%m-%d %H:%M}. {result['stats'].get('rows_stored', 0)} new trips stored,
{result['stats'].get('already_in_db', 0)} already imported, {len(result['rejected'])} rows set aside.</p>
<pre class="mermaid">{mermaid(result)}</pre>
<h2>Stages</h2><table><tr><th>Stage</th><th>Rows in</th><th>Rows out</th><th>ms</th></tr>{stages}</table>
<h2>Rows set aside</h2><table><tr><th>File</th><th>Line</th><th>Reason</th></tr>{rows}</table>
<script type="module">import m from 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs'; m.initialize({{startOnLoad:true}});</script>
</body></html>""", encoding="utf-8")


def main() -> None:
    conn = connect(Config.DATABASE)
    seed_if_empty(conn, Config.RAW_DIR)
    weather = WeatherService(Config.WEATHER_API_URL, Config.LATITUDE, Config.LONGITUDE, timeout=Config.HTTP_TIMEOUT)
    holidays = HolidayService(Config.HOLIDAY_API_URL, timeout=Config.HTTP_TIMEOUT)
    result = run_pipeline(conn, Config.RAW_DIR, Config.REJECTS_DIR, weather, holidays)
    conn.close()
    for stage in result["stages"]:
        print(f"  {stage['stage']:<12} {stage['rows_in']:>4} -> {stage['rows_out']:>4} rows  {stage['ms']:>7} ms")
    print(f"Run {result['run_id']} {result['status']}: {result['stats'].get('rows_stored', 0)} new trips, "
          f"{len(result['rejected'])} rows set aside.")
    if result["error"]:
        print("Error:", result["error"])
    write_report(result)
    print(f"Report: {REPORT.relative_to(ROOT)}  (view it with: python -m http.server 8000 --directory docs)")


if __name__ == "__main__":
    main()
