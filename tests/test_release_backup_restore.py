"""Safety and regression tests for the isolated backup restorer."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from scripts.restore_release_backup import (
    restore,
    DATABASES,
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_manifest(path, manifest):
    path.write_text(json.dumps(manifest))


@pytest.fixture
def sample_backup(tmp_path):
    backup = tmp_path / "backup"
    backup.mkdir()

    source = tmp_path / "original"

    photo = "captures/A1/2026-11-28/test.jpg"
    clip = "data/clips/A1/2026-11-28/test.mp4"

    media = {
        photo: b"synthetic-photo",
        clip: b"synthetic-video",
        "runtime/A1_latest.jpg": b"snapshot-a1",
        "runtime/A5_latest.jpg": b"snapshot-a5",
    }

    for name, content in media.items():
        path = backup / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    for name in DATABASES:
        path = backup / name
        path.parent.mkdir(parents=True, exist_ok=True)

        with closing(sqlite3.connect(path)) as db:
            with db:
                db.execute(
                    "CREATE TABLE metadata (value TEXT)"
                )

                if name == "events.db":
                    db.execute(
                        "CREATE TABLE eventos (imagen TEXT)"
                    )
                    db.execute(
                        "INSERT INTO eventos VALUES (?)",
                        (str(source / photo),),
                    )

                elif name == "hotel.db":
                    db.execute("""
                        CREATE TABLE hotel_vehicle_events (
                            evidence_path TEXT,
                            clip_path TEXT,
                            ocr_diagnostics_json TEXT
                        )
                    """)

                    db.execute("""
                        CREATE TABLE hotel_clip_results (
                            path TEXT
                        )
                    """)

                    db.execute("""
                        CREATE TABLE visit_rooms (
                            evidence_path TEXT
                        )
                    """)

                    diagnostics = json.dumps({
                        "frames": [{
                            "evidence_path": str(source / photo)
                        }]
                    })

                    db.execute(
                        "INSERT INTO hotel_vehicle_events "
                        "VALUES (?, ?, ?)",
                        (
                            str(source / photo),
                            str(source / clip),
                            diagnostics,
                        ),
                    )

                    db.execute(
                        "INSERT INTO hotel_clip_results VALUES (?)",
                        (str(source / clip),),
                    )

                    db.execute(
                        "INSERT INTO visit_rooms VALUES (?)",
                        (str(source / photo),),
                    )

    entries = {
        path.relative_to(backup).as_posix(): digest(path)
        for path in backup.rglob("*")
        if path.is_file()
    }

    manifest = {
        "status": "PASS",
        "source": str(source),
        "databases": 4,
        "media": len(media),
        "verified_files": len(entries),
        "sha256": entries,
    }

    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest_path, manifest)

    return (
        backup,
        manifest_path,
        tmp_path / "restored",
        manifest,
    )


def test_dry_run_creates_no_destination(sample_backup):
    backup, manifest, destination, _ = sample_backup

    report = restore(backup, manifest, destination)

    assert report["status"] == "DRY_RUN_PASS"
    assert report["files"] == 8
    assert not destination.exists()


def test_valid_restore_preserves_source(sample_backup):
    backup, manifest, destination, original = sample_backup

    report = restore(
        backup, manifest, destination, apply=True
    )

    assert report["status"] == "PASS"
    assert report["relocated_rows"] == 6
    assert not (destination / "RESTORE_FAILED").exists()

    for name, expected in original["sha256"].items():
        assert digest(backup / name) == expected

        if name not in DATABASES:
            assert digest(destination / name) == expected

    with closing(sqlite3.connect(
        destination / "hotel.db"
    )) as db:
        photo, clip, diagnostics = db.execute(
            "SELECT * FROM hotel_vehicle_events"
        ).fetchone()

        assert Path(photo).is_relative_to(destination)
        assert Path(clip).is_relative_to(destination)
        assert Path(photo).is_file()
        assert Path(clip).is_file()

        frame = json.loads(diagnostics)["frames"][0]
        assert frame["evidence_path"] == photo


def test_corrupt_file_rejected(sample_backup):
    backup, manifest, destination, _ = sample_backup

    (backup / "runtime/A1_latest.jpg").write_bytes(
        b"corrupted"
    )

    with pytest.raises(ValueError, match="SHA256 mismatch"):
        restore(backup, manifest, destination, apply=True)

    assert not destination.exists()


def test_missing_file_rejected(sample_backup):
    backup, manifest, destination, _ = sample_backup

    (backup / "runtime/A1_latest.jpg").unlink()

    with pytest.raises(ValueError, match="Missing file"):
        restore(backup, manifest, destination, apply=True)

    assert not destination.exists()


def test_path_traversal_rejected(sample_backup):
    backup, manifest, destination, data = sample_backup

    data["sha256"]["captures/../../escape.jpg"] = "0" * 64
    data["verified_files"] += 1
    data["media"] += 1
    save_manifest(manifest, data)

    with pytest.raises(ValueError, match="Unsafe relative"):
        restore(backup, manifest, destination, apply=True)

    assert not destination.exists()


def test_symlink_rejected(sample_backup):
    backup, manifest, destination, _ = sample_backup

    target = backup / "runtime/A1_latest.jpg"
    target.unlink()
    target.symlink_to(backup / "runtime/A5_latest.jpg")

    with pytest.raises(ValueError, match="Symlink rejected"):
        restore(backup, manifest, destination, apply=True)

    assert not destination.exists()


def test_existing_destination_preserved(sample_backup):
    backup, manifest, destination, _ = sample_backup

    destination.mkdir()
    sentinel = destination / "important.txt"
    sentinel.write_text("preserve")

    with pytest.raises(ValueError, match="already exists"):
        restore(backup, manifest, destination, apply=True)

    assert sentinel.read_text() == "preserve"


def test_corrupt_sqlite_rejected_even_with_valid_hash(
    sample_backup,
):
    backup, manifest, destination, data = sample_backup

    path = backup / "hotel.db"
    path.write_bytes(b"not a SQLite database")

    data["sha256"]["hotel.db"] = digest(path)
    save_manifest(manifest, data)

    with pytest.raises(sqlite3.DatabaseError):
        restore(backup, manifest, destination, apply=True)

    assert not destination.exists()


def test_external_evidence_rejected(sample_backup):
    backup, manifest, destination, data = sample_backup

    path = backup / "hotel.db"

    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute(
                "UPDATE hotel_vehicle_events "
                "SET evidence_path='/outside/private.jpg'"
            )

    data["sha256"]["hotel.db"] = digest(path)
    save_manifest(manifest, data)

    with pytest.raises(ValueError, match="outside source"):
        restore(backup, manifest, destination, apply=True)

    assert (destination / "RESTORE_FAILED").is_file()
    assert not (destination / "restore-report.json").exists()


def test_unknown_old_reference_rejected(sample_backup):
    backup, manifest, destination, data = sample_backup

    path = backup / "hotel.db"

    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute(
                "INSERT INTO metadata VALUES (?)",
                (data["source"] + "/unknown.jpg",),
            )

    data["sha256"]["hotel.db"] = digest(path)
    save_manifest(manifest, data)

    with pytest.raises(ValueError, match="Old reference"):
        restore(backup, manifest, destination, apply=True)

    assert (destination / "RESTORE_FAILED").is_file()


def test_destination_inside_backup_rejected(sample_backup):
    backup, manifest, _, _ = sample_backup

    destination = backup / "nested"

    with pytest.raises(ValueError, match="inside backup"):
        restore(backup, manifest, destination, apply=True)

    assert not destination.exists()


def test_unexpected_runtime_file_rejected(sample_backup):
    backup, manifest, destination, data = sample_backup

    name = "runtime/unexpected.json"
    path = backup / name
    path.write_text("{}")

    data["sha256"][name] = digest(path)
    data["verified_files"] += 1
    data["media"] += 1
    save_manifest(manifest, data)

    with pytest.raises(ValueError, match="Unexpected backup"):
        restore(backup, manifest, destination, apply=True)

    assert not destination.exists()


@pytest.mark.parametrize(
    "filename",
    [
        "hotel.db-wal",
        "hotel.db-shm",
        "hotel.db-journal",
        "unexpected.txt",
    ],
)
def test_undeclared_files_rejected(sample_backup, filename):
    backup, manifest, destination, original = sample_backup

    extra = backup / filename
    extra.write_bytes(b"unexpected-content")

    with pytest.raises(ValueError):
        restore(backup, manifest, destination)

    assert not destination.exists()
    assert extra.read_bytes() == b"unexpected-content"

    for name, expected in original["sha256"].items():
        assert digest(backup / name) == expected


def test_undeclared_symlink_rejected(sample_backup):
    backup, manifest, destination, _ = sample_backup

    (backup / "unexpected-link").symlink_to(manifest)

    with pytest.raises(ValueError):
        restore(backup, manifest, destination)

    assert not destination.exists()


def test_external_ocr_evidence_rejected(sample_backup):
    backup, manifest, destination, original = sample_backup

    database = backup / "hotel.db"

    with closing(sqlite3.connect(database)) as db:
        with db:
            db.execute(
                "UPDATE hotel_vehicle_events "
                "SET ocr_diagnostics_json=?",
                (json.dumps({
                    "frames": [{
                        "evidence_path": "/outside/private.jpg"
                    }]
                }),),
            )

    original["sha256"]["hotel.db"] = digest(database)
    save_manifest(manifest, original)

    with pytest.raises(ValueError):
        restore(
            backup, manifest, destination, apply=True
        )

    assert (destination / "RESTORE_FAILED").exists()
    assert (destination / "RESTORE_IN_PROGRESS").exists()
    assert not (destination / "restore-report.json").exists()


def test_database_cannot_be_evidence(sample_backup):
    backup, manifest, destination, original = sample_backup

    database = backup / "events.db"

    with closing(sqlite3.connect(database)) as db:
        with db:
            db.execute(
                "UPDATE eventos SET imagen=?",
                (str(Path(original["source"]) / "hotel.db"),),
            )

    original["sha256"]["events.db"] = digest(database)
    save_manifest(manifest, original)

    with pytest.raises(ValueError):
        restore(
            backup, manifest, destination, apply=True
        )

    assert (destination / "RESTORE_FAILED").exists()
    assert not (destination / "restore-report.json").exists()


def test_success_removes_progress_marker(sample_backup):
    backup, manifest, destination, _ = sample_backup

    report = restore(
        backup, manifest, destination, apply=True
    )

    assert report["status"] == "PASS"
    assert not (destination / "RESTORE_IN_PROGRESS").exists()
    assert not (destination / "RESTORE_FAILED").exists()
    assert (destination / "restore-report.json").is_file()
