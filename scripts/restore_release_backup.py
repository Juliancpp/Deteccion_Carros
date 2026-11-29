"""Restore an isolated E6 backup without modifying its source."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3


DATABASES = {
    "events.db",
    "hotel.db",
    "pending_crossings/crossings.db",
    "clip_spool/frames.db",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    digest = hashlib.sha256()

    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)

    return digest.hexdigest()


def safe_relative(value):
    require(isinstance(value, str), "Invalid path type")
    require("\\" not in value, "Invalid path separator")

    path = Path(value)

    require(
        not path.is_absolute()
        and bool(path.parts)
        and ".." not in path.parts
        and path.as_posix() == value,
        f"Unsafe relative path: {value}",
    )

    return path


def safe_file(root, relative):
    relative = safe_relative(relative)
    target = root

    for part in relative.parts:
        target = target / part
        require(
            not target.is_symlink(),
            f"Symlink rejected: {target}",
        )

    require(
        target.resolve().is_relative_to(root),
        "Path outside backup",
    )

    require(target.is_file(), f"Missing file: {target}")

    return target


def validate_database(path, immutable=False):
    with closing(sqlite3.connect(
        path.resolve().as_uri() + "?mode=ro"
        + ("&immutable=1" if immutable else ""),
        uri=True,
    )) as db:

        require(
            db.execute("PRAGMA integrity_check").fetchall()
            == [("ok",)],
            f"SQLite integrity failure: {path}",
        )

        require(
            not db.execute("PRAGMA foreign_key_check").fetchall(),
            f"Foreign key failure: {path}",
        )


def inspect_backup(backup, manifest):
    require(manifest["status"] == "PASS", "Invalid backup status")

    entries = manifest["sha256"]

    require(isinstance(entries, dict), "Invalid manifest")
    require(
        len(entries) == manifest["verified_files"],
        "Manifest count mismatch",
    )

    databases = {
        name for name in entries
        if Path(name).suffix == ".db"
    }

    require(databases == DATABASES, "Unexpected database layout")
    require(manifest["databases"] == 4, "Invalid database count")
    require(
        len(entries) - 4 == manifest["media"],
        "Media count mismatch",
    )

    for name in entries:
        safe_relative(name)

    actual = set()

    for item in backup.rglob("*"):
        require(
            not item.is_symlink(),
            f"Symlink rejected: {item}",
        )

        if item.is_dir():
            continue

        require(
            item.is_file(),
            f"Unexpected filesystem entry: {item}",
        )

        actual.add(item.relative_to(backup).as_posix())

    missing = set(entries) - actual
    unexpected = actual - set(entries)

    require(
        not missing,
        f"Missing file: {sorted(missing)}",
    )

    require(
        not unexpected,
        f"Undeclared files: {sorted(unexpected)}",
    )

    for name, expected in entries.items():
        require(
            isinstance(expected, str)
            and re.fullmatch(r"[0-9a-f]{64}", expected),
            f"Invalid SHA256: {name}",
        )

        require(
            name in DATABASES
            or name.startswith(("captures/", "data/clips/"))
            or name in {
                "runtime/A1_latest.jpg",
                "runtime/A5_latest.jpg",
            },
            f"Unexpected backup entry: {name}",
        )

        path = safe_file(backup, name)

        require(
            sha256(path) == expected,
            f"SHA256 mismatch: {name}",
        )

        if name in DATABASES:
            validate_database(path, immutable=True)

    return entries


def relocate_path(value, source, destination, entries):
    if value is None or value == "":
        return value

    path = Path(value)

    require(
        path.is_absolute(),
        f"Expected absolute evidence path: {value}",
    )

    require(
        path.is_relative_to(source),
        f"Evidence outside source: {value}",
    )

    relative = path.relative_to(source).as_posix()
    safe_relative(relative)

    require(
        relative in entries,
        f"Evidence missing from manifest: {relative}",
    )

    require(
        relative not in DATABASES
        and Path(relative).suffix.lower()
        in {".jpg", ".jpeg", ".mp4"},
        f"Invalid evidence type: {relative}",
    )

    target = safe_file(destination, relative)

    return str(target)


def relocate_json(value, source, destination, entries):
    if isinstance(value, dict):
        return {
            key: (
                relocate_path(
                    item, source, destination, entries
                )
                if key == "evidence_path"
                else relocate_json(
                    item, source, destination, entries
                )
            )
            for key, item in value.items()
        }

    if isinstance(value, list):
        return [
            relocate_json(
                item, source, destination, entries
            )
            for item in value
        ]

    if isinstance(value, str):
        if value == str(source) or value.startswith(
            str(source) + "/"
        ):
            return relocate_path(
                value, source, destination, entries
            )

    return value


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def update_column(db, table, column, transform):
    table = quote(table)
    column = quote(column)

    rows = db.execute(
        f"SELECT rowid, {column} FROM {table} "
        f"WHERE {column} IS NOT NULL AND {column} != ''"
    ).fetchall()

    changed = 0

    for rowid, old in rows:
        new = transform(old)

        if old != new:
            db.execute(
                f"UPDATE {table} SET {column}=? WHERE rowid=?",
                (new, rowid),
            )
            changed += 1

    return changed


def relocate_databases(destination, source, entries):
    def relocate(value):
        return relocate_path(
            value, source, destination, entries
        )

    changes = {}

    specifications = {
        "events.db": [
            ("eventos", "imagen"),
        ],
        "hotel.db": [
            ("hotel_vehicle_events", "evidence_path"),
            ("hotel_vehicle_events", "clip_path"),
            ("hotel_clip_results", "path"),
            ("visit_rooms", "evidence_path"),
        ],
    }

    for name, columns in specifications.items():
        with closing(sqlite3.connect(
            destination / name
        )) as db:

            db.execute("PRAGMA foreign_keys=ON")

            with db:
                for table, column in columns:
                    changes[f"{table}.{column}"] = update_column(
                        db, table, column, relocate
                    )

                if name == "hotel.db":
                    def transform_json(value):
                        original = json.loads(value)

                        updated = relocate_json(
                            original,
                            source,
                            destination,
                            entries,
                        )

                        if original == updated:
                            return value

                        return json.dumps(
                            updated, ensure_ascii=False
                        )

                    changes[
                        "hotel_vehicle_events.ocr_diagnostics_json"
                    ] = update_column(
                        db,
                        "hotel_vehicle_events",
                        "ocr_diagnostics_json",
                        transform_json,
                    )

    return changes


def verify_no_source_references(destination, source):
    for name in DATABASES:
        path = destination / name

        validate_database(path)

        with closing(sqlite3.connect(
            path.as_uri() + "?mode=ro",
            uri=True,
        )) as db:

            tables = db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            ).fetchall()

            for (table,) in tables:
                columns = db.execute(
                    f"PRAGMA table_info({quote(table)})"
                ).fetchall()

                for column in columns:
                    col = quote(column[1])

                    count = db.execute(
                        f"SELECT count(*) FROM {quote(table)} "
                        f"WHERE typeof({col})='text' "
                        f"AND instr({col}, ?) > 0",
                        (str(source),),
                    ).fetchone()[0]

                    require(
                        count == 0,
                        f"Old reference: {table}.{column[1]}",
                    )


def restore(backup, manifest_path, destination, apply=False):
    require(not backup.is_symlink(), "Backup symlink rejected")
    require(not destination.is_symlink(), "Destination symlink")

    backup = backup.resolve()
    destination = destination.resolve()

    require(backup.is_dir(), "Backup directory missing")

    require(
        not destination.exists(),
        "Destination already exists",
    )

    require(
        not destination.is_relative_to(backup),
        "Destination inside backup",
    )

    manifest = json.loads(manifest_path.read_text())
    source = Path(manifest["source"])

    require(source.is_absolute(), "Source must be absolute")

    require(
        not destination.is_relative_to(source),
        "Destination inside original source",
    )

    entries = inspect_backup(backup, manifest)

    report = {
        "status": "DRY_RUN_PASS",
        "files": len(entries),
        "databases": len(DATABASES),
        "media": len(entries) - len(DATABASES),
    }

    if not apply:
        return report

    old_umask = os.umask(0o077)

    try:
        destination.mkdir(mode=0o700, parents=False)

        marker = destination / "RESTORE_IN_PROGRESS"
        marker.touch(exist_ok=False)

        try:
            for name, expected in entries.items():
                source_file = safe_file(backup, name)
                target = destination / safe_relative(name)

                target.parent.mkdir(
                    mode=0o700,
                    parents=True,
                    exist_ok=True,
                )

                shutil.copyfile(source_file, target)
                target.chmod(0o600)

                require(
                    sha256(target) == expected,
                    f"Copied file mismatch: {name}",
                )

            changes = relocate_databases(
                destination, source, entries
            )

            verify_no_source_references(
                destination, source
            )

            for name, expected in entries.items():
                if name not in DATABASES:
                    require(
                        sha256(destination / name) == expected,
                        f"Media changed: {name}",
                    )

            report.update(
                status="PASS",
                relocated_columns=changes,
                relocated_rows=sum(changes.values()),
            )

            (destination / "restore-report.json").write_text(
                json.dumps(report, indent=2) + "\n"
            )

            marker.unlink()

        except BaseException:
            (destination / "RESTORE_FAILED").touch()
            raise

    finally:
        os.umask(old_umask)

    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("backup", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("destination", type=Path)

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Create a new isolated restored directory",
    )

    args = parser.parse_args()

    try:
        report = restore(
            args.backup,
            args.manifest,
            args.destination,
            apply=args.apply,
        )

    except Exception as exc:
        parser.exit(1, f"RESTORE FAILED: {exc}\n")

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
