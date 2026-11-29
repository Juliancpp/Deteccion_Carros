"""Rehearse migration and backup restoration in a new private directory."""

import argparse
from contextlib import closing
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3

from openpyxl import load_workbook
from reconcile_visits import run
from app import visit_dashboard
from app.hotel import visits


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def inventory(db):
    return {
        r[0]: [f["name"] for f in db.execute(f"pragma table_info({quote(r[0])})")]
        for r in db.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
        )
    }


def fingerprints(db, tables):
    signatures = {}
    for name, columns in tables.items():
        selection = ",".join(map(quote, columns))
        rows = db.execute(f"select {selection} from {quote(name)} order by {selection}")
        digest = hashlib.sha256()
        n = 0
        for row in rows:
            digest.update(repr(tuple(row)).encode())
            digest.update(b"\n")
            n += 1
        signatures[name] = (n, digest.digest())
    return signatures


def validate(source, output):
    output.mkdir(mode=0o700, exist_ok=False)
    backup = output / "backup.db"
    backup.touch(mode=0o600)
    with closing(connect(source)) as src, closing(sqlite3.connect(backup)) as dst:
        src.backup(dst)
        legacy = inventory(src)
        baseline = fingerprints(src, legacy)
    dry = run(backup)
    migrated = output / "candidate.db"
    applied = run(backup, migrated)
    assert dry == applied
    repeat = output / "repeat.db"
    repeated = run(migrated, repeat)
    with closing(connect(migrated)) as db, closing(connect(repeat)) as second:
        assert fingerprints(db, legacy) == baseline
        all_tables = inventory(db)
        assert fingerprints(second, all_tables) == fingerprints(db, all_tables)
        indicators = visits.indicators(db)
        for category, value in indicators.items():
            filters = visit_dashboard.Filters(category=category)
            ids = [r["id"] for r in visit_dashboard.rows(db, filters)]
            payload, count = visit_dashboard.excel(db, filters)
            wb = load_workbook(BytesIO(payload), read_only=True)
            try:
                excel = [row[0] for row in list(wb.active.values)[1:]]
            finally:
                wb.close()
            assert excel == ids and value == count == len(set(ids))
        assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert not db.execute("pragma foreign_key_check").fetchall()
    restored = output / "restored.db"
    restored.touch(mode=0o600)
    with closing(connect(backup)) as src, closing(sqlite3.connect(restored)) as dst:
        src.backup(dst)
    with closing(connect(restored)) as db, closing(connect(backup)) as src:
        assert inventory(db) == legacy and fingerprints(db, legacy) == baseline
        assert list(db.iterdump()) == list(src.iterdump())
    result = dict(
        dry_run=dry,
        second_run=repeated,
        unchanged_legacy_tables=len(legacy),
        compared_tables=len(all_tables),
        rollback="verified",
        category_exports="verified",
    )
    (output / "result.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source_copy", type=Path)
    p.add_argument("new_output_directory", type=Path)
    args = p.parse_args()
    validate(args.source_copy, args.new_output_directory)
