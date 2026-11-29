from datetime import datetime, timezone

import numpy as np
import pytest

from app.media.clip_spool import ClipSpool, ClipSpoolFull
from app.media.clip_writer import AsyncClipWriter


def item(sequence, camera="A1", session="session-1"):
    return (
        camera,
        session,
        sequence,
        datetime.now(timezone.utc),
        np.zeros((120, 160, 3), dtype=np.uint8),
    )


def test_batch_insert(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    assert spool.add_frames([
        item(1), item(2), item(3), item(4)
    ]) == [True] * 4

    assert spool.stats()["frames"] == 4


def test_batch_duplicates(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    first = item(1)

    assert spool.add_frames([
        first, first, item(2)
    ]) == [True, False, True]

    assert spool.stats()["frames"] == 2


def test_batch_camera_isolation(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    assert spool.add_frames([
        item(1, "A1"),
        item(1, "A5"),
        item(1, "A1", "session-2"),
    ]) == [True, True, True]

    assert spool.stats()["frames"] == 3


def test_batch_atomic_rollback(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    first = item(1)
    second = item(2)

    payload = spool._prepare_frame(*first)[-1]

    spool.max_bytes = len(payload)

    with pytest.raises(ClipSpoolFull):
        spool.add_frames([first, second])

    assert spool.stats()["frames"] == 0
    assert spool.stats()["bytes"] == 0


def test_writer_batch_checkpoint(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    writer = AsyncClipWriter(spool)

    writer.start()

    try:
        for i in range(8):
            assert writer.submit(*item(i))

        checkpoint = writer.checkpoint()

        assert writer.wait_until(
            checkpoint, timeout=10
        )

        stats = writer.stats()

        assert stats["written"] == 8
        assert stats["finished"] == 8
        assert stats["errors"] == 0
        assert stats["pending_bytes"] == 0
        assert spool.stats()["frames"] == 8

    finally:
        assert writer.stop()


def test_writer_stop_flushes_batch(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    writer = AsyncClipWriter(spool)

    writer.start()

    for i in range(7):
        assert writer.submit(*item(i))

    assert writer.stop()

    stats = writer.stats()

    assert stats["accepted"] == 7
    assert stats["finished"] == 7
    assert stats["written"] == 7
    assert stats["pending_bytes"] == 0
    assert stats["errors"] == 0


def test_writer_invalid_frame_fallback(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    writer = AsyncClipWriter(spool)

    invalid = list(item(2))
    invalid[-1] = np.zeros((10, 10), dtype=np.uint8)

    writer.start()

    try:
        assert writer.submit(*item(1))
        assert writer.submit(*invalid)
        assert writer.submit(*item(3))

        assert writer.wait_until(
            writer.checkpoint(), timeout=10
        )

        stats = writer.stats()

        assert stats["written"] == 2
        assert stats["errors"] == 1
        assert stats["finished"] == 3
        assert spool.stats()["frames"] == 2

    finally:
        assert writer.stop()
