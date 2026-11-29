from datetime import datetime, timedelta, timezone

import numpy as np

from app.media.clip_spool import ClipSpool
from app.media.clip_maintenance import ClipMaintenance


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def setup_storage(tmp_path):
    spool = ClipSpool(
        tmp_path / "spool",
        width=64,
        height=48,
    )

    maintenance = ClipMaintenance(
        spool,
        retention_seconds=120,
    )

    return spool, maintenance


def add(spool, camera, session, sequence, seconds):
    spool.add_frame(
        camera,
        session,
        sequence,
        BASE + timedelta(seconds=seconds),
        np.zeros((48, 64, 3), dtype=np.uint8),
    )


def test_old_session_removed(tmp_path):
    spool, maintenance = setup_storage(tmp_path)

    add(spool, "A1", "old", 1, 0)
    add(spool, "A1", "new", 1, 150)

    assert maintenance.run_once() == 1
    assert spool.stats()["frames"] == 1


def test_recent_session_preserved(tmp_path):
    spool, maintenance = setup_storage(tmp_path)

    add(spool, "A1", "old", 1, 100)
    add(spool, "A1", "new", 1, 150)

    assert maintenance.run_once() == 0
    assert spool.stats()["frames"] == 2


def test_reserved_old_session_preserved(tmp_path):
    spool, maintenance = setup_storage(tmp_path)

    add(spool, "A1", "old", 1, 0)
    add(spool, "A1", "new", 1, 150)

    spool.reserve(
        "event",
        "A1",
        "old",
        BASE - timedelta(seconds=1),
        BASE + timedelta(seconds=1),
    )

    assert maintenance.run_once() == 0
    assert spool.stats()["frames"] == 2


def test_camera_watermarks_independent(tmp_path):
    spool, maintenance = setup_storage(tmp_path)

    add(spool, "A1", "new", 1, 150)
    add(spool, "A5", "old", 1, 0)

    assert maintenance.run_once() == 0
    assert spool.stats()["frames"] == 2


def test_released_reservation_can_be_pruned(tmp_path):
    spool, maintenance = setup_storage(tmp_path)

    add(spool, "A1", "old", 1, 0)
    add(spool, "A1", "new", 1, 150)

    spool.reserve(
        "event",
        "A1",
        "old",
        BASE - timedelta(seconds=1),
        BASE + timedelta(seconds=2),
    )

    spool.seal(
        "event",
        BASE + timedelta(seconds=1),
    )

    assert maintenance.run_once() == 0

    spool.release("event")

    assert maintenance.run_once() == 1
    assert spool.stats()["frames"] == 1
