from datetime import datetime, timezone, timedelta

import numpy as np

from app.media.clip_spool import ClipSpool
from app.media.clip_lifecycle import ClipLifecycle
from app.media.clip_maintenance import ClipMaintenance


def test_batched_cleanup_preserves_reserved_frames(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    lifecycle = ClipLifecycle(spool)
    maintenance = ClipMaintenance(spool)

    base = datetime.now(timezone.utc)
    frame = np.zeros((120, 160, 3), dtype=np.uint8)

    for i in range(80):
        assert spool.add_frame(
            "A1",
            "session",
            i,
            base + timedelta(seconds=i),
            frame,
        )

    assert lifecycle.on_crossing(
        "protected-event",
        "A1",
        "session",
        100,
        "OUTWARD",
        base + timedelta(seconds=30),
    )

    assert spool.add_frame(
        "A1",
        "session",
        80,
        base + timedelta(seconds=300),
        frame,
    )

    deleted = maintenance.run_once()

    assert deleted == 68

    with spool.connection() as conn:
        remaining = conn.execute("""
            SELECT sequence
            FROM frames
            ORDER BY sequence
        """).fetchall()

        assert remaining == [
            (i,) for i in range(24, 36)
        ] + [(80,)]

        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

    assert maintenance.deleted_frames == 68
    assert spool.stats()["frames"] == 13

    assert maintenance.run_once() == 0
