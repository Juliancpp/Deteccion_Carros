"""Inspect an offline runner inbox and optionally retry its failed deliveries."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.multicamera.durable_queue import DurableEventQueue

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--retry", action="store_true")
    args = p.parse_args()
    if not (args.directory / "crossings.db").is_file():
        p.error("Se requiere una cola existente")
    if not args.retry:
        uri = (args.directory / "crossings.db").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            print(dict(conn.execute("SELECT state,count(*) FROM jobs GROUP BY state")))
        sys.exit(0)
    q = DurableEventQueue(args.directory, None)
    try:
        print("Programados", q.retry_failed())
        print(q.stats())
    finally:
        q.close()
