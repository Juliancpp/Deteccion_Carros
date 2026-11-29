import sqlite3

from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from app.media.clip_maintenance import ClipMaintenance


def build_spool(tmp_path):
    path = tmp_path / "frames.db"

    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE frames (
                camera TEXT,
                session TEXT,
                captured REAL
            );

            CREATE TABLE reservations (
                camera TEXT,
                session TEXT,
                state TEXT,
                start REAL,
                end REAL
            );
        """)

        for camera in ("A1", "A5"):
            conn.executemany(
                "INSERT INTO frames VALUES (?, ?, ?)",
                [(camera, "s1", i) for i in range(80)],
            )

            conn.execute(
                "INSERT INTO frames VALUES (?, ?, ?)",
                (camera, "s1", 300),
            )

        conn.execute("""
            INSERT INTO reservations
            VALUES ('A1', 's1', 'ACTIVE', 24, 35)
        """)

    spool = Mock()
    spool.directory = tmp_path
    transactions = []

    @contextmanager
    def connection():
        conn = sqlite3.connect(path)

        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @contextmanager
    def write_connection():
        transactions.append(1)

        with connection() as conn:
            yield conn

    spool.connection = connection
    spool.write_connection = write_connection

    return spool, transactions


def test_clip_maintenance_groups_cameras(tmp_path):
    spool, transactions = build_spool(tmp_path)
    maintenance = ClipMaintenance(spool)

    assert maintenance.run_once() == 148
    assert maintenance.deleted_frames == 148

    # Cinco rondas con eliminaciones y una vacía.
    assert len(transactions) == 6

    with spool.connection() as conn:
        remaining = conn.execute("""
            SELECT camera, captured
            FROM frames
            ORDER BY camera, captured
        """).fetchall()

        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

    expected = [
        ("A1", i) for i in range(24, 36)
    ] + [
        ("A1", 300),
        ("A5", 300),
    ]

    assert remaining == expected

    assert maintenance.run_once() == 0
    assert maintenance.deleted_frames == 148


def test_clip_maintenance_rollback(tmp_path):
    spool, _ = build_spool(tmp_path)

    with spool.connection() as conn:
        conn.executescript("""
            CREATE TRIGGER fail_a5
            BEFORE DELETE ON frames
            WHEN OLD.camera = 'A5'
            BEGIN
                SELECT RAISE(ABORT, 'forced failure');
            END;
        """)

    maintenance = ClipMaintenance(spool)

    with pytest.raises(sqlite3.IntegrityError):
        maintenance.run_once()

    assert maintenance.deleted_frames == 0

    with spool.connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM frames"
        ).fetchone()[0] == 162
