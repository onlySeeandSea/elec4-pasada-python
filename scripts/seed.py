"""Wipe the database and load fresh sample data.

    python scripts/seed.py            # database + raw CSV logs (if data/raw is empty)
    python scripts/seed.py --new-raw  # also delete and rewrite the raw CSV logs
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pasada.config import Config  # noqa: E402
from pasada.db import connect  # noqa: E402
from pasada.seed import DEMO_PASSWORD, seed, wipe  # noqa: E402


def main() -> None:
    raw_dir = Path(Config.RAW_DIR)
    if "--new-raw" in sys.argv and raw_dir.exists():
        shutil.rmtree(raw_dir)
    conn = connect(Config.DATABASE)
    wipe(conn)
    result = seed(conn, raw_dir)
    conn.close()
    print("Sample data loaded:")
    for key, value in result.items():
        print(f"  {key:<10} {value}")
    print(f"Log in as admin01@pasada.test, operator01@pasada.test or driver01@pasada.test. Password: {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
