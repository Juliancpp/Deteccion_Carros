"""Crash recovery of committed and uncommitted WAL transactions."""

import os
import signal
import subprocess
import sys

from app.media.clip_spool import ClipSpool


def test_wal_survives_sigkill(tmp_path):
    directory = tmp_path / "spool"

    child = r"""
import os
import signal
import sys

from app.media.clip_spool import ClipSpool

spool = ClipSpool(sys.argv[1])

with spool.connection() as conn:
    conn.execute("PRAGMA wal_autocheckpoint=0")

    conn.execute("BEGIN IMMEDIATE")

    for sequence in range(10):
        conn.execute(
            "INSERT INTO frames VALUES (?, ?, ?, ?, ?)",
            ("A1", "session", sequence,
             float(sequence), b"committed"),
        )

    conn.commit()

    conn.execute("BEGIN IMMEDIATE")

    for sequence in range(10, 20):
        conn.execute(
            "INSERT INTO frames VALUES (?, ?, ?, ?, ?)",
            ("A1", "session", sequence,
             float(sequence), b"uncommitted"),
        )

    print("READY_FOR_CRASH", flush=True)

    os.kill(os.getpid(), signal.SIGKILL)
"""

    result = subprocess.run(
        [sys.executable, "-c", child, str(directory)],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == -signal.SIGKILL, result.stderr
    assert "READY_FOR_CRASH" in result.stdout

    wal = directory / "frames.db-wal"

    assert wal.is_file()
    assert wal.stat().st_size > 0

    for _ in range(2):
        spool = ClipSpool(directory)

        with spool.connection() as conn:
            rows = conn.execute("""
                SELECT sequence, jpeg
                FROM frames
                ORDER BY sequence
            """).fetchall()

            assert rows == [
                (i, b"committed") for i in range(10)
            ]

            assert conn.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"

            accounting = conn.execute("""
                SELECT frame_count, used_bytes
                FROM spool_accounting
                WHERE id = 1
            """).fetchone()

            assert accounting == (
                10, 10 * len(b"committed")
            )

        assert spool.stats()["frames"] == 10
