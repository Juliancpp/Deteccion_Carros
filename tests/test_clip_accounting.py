from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.media.clip_spool import ClipSpool, ClipSpoolFull
from app.media.clip_maintenance import ClipMaintenance


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
FRAME = np.zeros((48, 64, 3), dtype=np.uint8)


def make_spool(tmp_path):
    return ClipSpool(
        tmp_path / "spool",
        width=64,
        height=48,
    )


def add(spool, seq, seconds=0):
    return spool.add_frame(
        "A1", "session", seq,
        BASE + timedelta(seconds=seconds),
        FRAME,
    )


def accounting(spool):
    with spool.connection() as db:
        actual = db.execute("""
            SELECT COALESCE(SUM(length(jpeg)), 0), COUNT(*)
            FROM frames
        """).fetchone()

        recorded = db.execute("""
            SELECT used_bytes, frame_count
            FROM spool_accounting WHERE id=1
        """).fetchone()

        assert actual == recorded
        return recorded


def test_insert_and_duplicate(tmp_path):
    spool = make_spool(tmp_path)

    assert add(spool, 1)
    before = accounting(spool)

    assert not add(spool, 1)
    assert accounting(spool) == before


def test_prune_updates_accounting(tmp_path):
    spool = make_spool(tmp_path)

    add(spool, 1)
    add(spool, 2, 150)

    assert ClipMaintenance(spool).run_once() == 1
    assert accounting(spool)[1] == 1


def test_rollback_preserves_accounting(tmp_path):
    spool = make_spool(tmp_path)
    add(spool, 1)

    before = accounting(spool)

    with pytest.raises(RuntimeError):
        with spool.connection() as db:
            db.execute("DELETE FROM frames")
            raise RuntimeError("Rollback simulado")

    assert accounting(spool) == before


def test_restart_preserves_accounting(tmp_path):
    spool = make_spool(tmp_path)
    add(spool, 1)

    before = accounting(spool)
    reopened = make_spool(tmp_path)

    assert accounting(reopened) == before


def test_quota_rejection(tmp_path):
    spool = make_spool(tmp_path)
    add(spool, 1)

    before = accounting(spool)
    spool.max_bytes = before[0]

    with pytest.raises(ClipSpoolFull):
        add(spool, 2)

    assert accounting(spool) == before


def test_existing_database_migration(tmp_path):
    spool = make_spool(tmp_path)
    add(spool, 1)

    before = accounting(spool)

    with spool.connection() as db:
        for name in (
            "spool_frame_insert",
            "spool_frame_delete",
            "spool_frame_update",
        ):
            db.execute(f"DROP TRIGGER {name}")

        db.execute("DROP TABLE spool_accounting")

    reopened = make_spool(tmp_path)

    assert accounting(reopened) == before


def test_reserved_frames_preserved(tmp_path):
    spool = make_spool(tmp_path)
    add(spool, 1)
    add(spool, 2, 150)

    spool.reserve(
        "event", "A1", "session",
        BASE - timedelta(seconds=1),
        BASE + timedelta(seconds=1),
    )

    before = accounting(spool)

    assert ClipMaintenance(spool).run_once() == 0
    assert accounting(spool) == before
