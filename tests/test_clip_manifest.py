from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.media.clip_spool import ClipSpool
from app.media.clip_manifest import ClipManifest


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
END = NOW + timedelta(seconds=10)

FRAME = np.zeros(
    (240, 320, 3),
    dtype=np.uint8,
)


@pytest.fixture
def setup(tmp_path):
    spool = ClipSpool(
        tmp_path / "spool",
        width=320,
        height=240,
    )

    spool.reserve(
        "e1", "A1", "s1", NOW, END
    )

    for i in range(10):
        spool.add_frame(
            "A1", "s1", i,
            NOW + timedelta(seconds=i),
            FRAME,
        )

    spool.seal("e1", END)

    return spool, ClipManifest(spool)


def test_freeze_manifest(setup):
    spool, manifest = setup

    assert manifest.freeze("e1")
    assert len(manifest.timestamps("e1")) == 10


def test_freeze_is_idempotent(setup):
    spool, manifest = setup

    assert manifest.freeze("e1")
    assert not manifest.freeze("e1")


def test_late_frame_not_in_manifest(setup):
    spool, manifest = setup

    manifest.freeze("e1")

    spool.add_frame(
        "A1", "s1", 100,
        NOW + timedelta(seconds=0.5),
        FRAME,
    )

    assert len(manifest.timestamps("e1")) == 10

    result = list(manifest.iter_frames("e1"))

    assert len(result) == 10
    assert all(
        item["sequence"] != 100
        for item in result
    )


def test_manifest_survives_restart(setup):
    spool, manifest = setup

    manifest.freeze("e1")

    reopened = ClipManifest(
        ClipSpool(spool.directory)
    )

    assert len(reopened.timestamps("e1")) == 10


def test_active_reservation_rejected(setup):
    spool, manifest = setup

    spool.reserve(
        "e2", "A1", "s1", NOW, END
    )

    with pytest.raises(ValueError):
        manifest.freeze("e2")


def test_missing_reservation_rejected(setup):
    spool, manifest = setup

    with pytest.raises(LookupError):
        manifest.freeze("missing")


def test_missing_manifest_rejected(setup):
    spool, manifest = setup

    with pytest.raises(LookupError):
        manifest.timestamps("e1")


def test_camera_session_isolation(setup):
    spool, manifest = setup

    spool.add_frame(
        "A5", "s1", 100, NOW, FRAME
    )

    spool.add_frame(
        "A1", "s2", 101, NOW, FRAME
    )

    manifest.freeze("e1")

    assert len(manifest.timestamps("e1")) == 10


def test_incremental_batches(setup):
    spool, manifest = setup

    manifest.freeze("e1")

    result = list(
        manifest.iter_frames("e1", batch_size=3)
    )

    assert [
        item["sequence"] for item in result
    ] == list(range(10))


def test_missing_frame_detected(setup):
    spool, manifest = setup

    manifest.freeze("e1")

    with spool.connection() as conn:
        conn.execute("""
            DELETE FROM frames
            WHERE camera='A1'
              AND session='s1'
              AND sequence=5
        """)

    with pytest.raises(RuntimeError):
        list(manifest.iter_frames("e1"))


def test_prune_preserves_manifest_frames(setup):
    spool, manifest = setup

    manifest.freeze("e1")

    spool.prune(
        END + timedelta(seconds=100)
    )

    assert len(
        list(manifest.iter_frames("e1"))
    ) == 10


def test_empty_manifest_is_persistent(setup):
    spool, manifest = setup

    spool.reserve(
        "empty", "A5", "s2", NOW, END
    )

    spool.seal("empty", END)

    assert manifest.freeze("empty")
    assert manifest.timestamps("empty") == []
    assert not manifest.freeze("empty")
