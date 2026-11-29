from datetime import datetime, timezone
import threading

import numpy as np

from app.media.clip_spool import ClipSpool


def test_wal_configuration(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    with spool.connection() as conn:
        assert conn.execute(
            "PRAGMA journal_mode"
        ).fetchone()[0] == "wal"

        assert conn.execute(
            "PRAGMA synchronous"
        ).fetchone()[0] == 2

        assert conn.execute(
            "PRAGMA secure_delete"
        ).fetchone()[0] == 1


def test_wal_reader_during_write(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    started = threading.Event()
    release = threading.Event()
    completed = threading.Event()
    errors = []

    def writer():
        try:
            with spool.connection() as conn:
                conn.execute("BEGIN IMMEDIATE")

                conn.execute("""
                    INSERT INTO frames
                    VALUES (?, ?, ?, ?, ?)
                """, ("A1", "session", 1, 1.0, b"test"))

                started.set()

                if not release.wait(10):
                    raise TimeoutError()

            completed.set()

        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=writer)
    thread.start()

    try:
        assert started.wait(5)

        # El lector no debe esperar al commit.
        assert spool.stats()["frames"] == 0

    finally:
        release.set()
        thread.join(10)

    assert not thread.is_alive()
    assert not errors
    assert completed.is_set()
    assert spool.stats()["frames"] == 1


def test_wal_persistence_after_reopen(tmp_path):
    directory = tmp_path / "spool"
    spool = ClipSpool(directory)

    assert spool.add_frame(
        "A1", "session", 1,
        datetime.now(timezone.utc),
        np.zeros((120, 160, 3), dtype=np.uint8),
    )

    reopened = ClipSpool(directory)

    assert reopened.stats()["frames"] == 1

    with reopened.connection() as conn:
        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"
