from datetime import datetime, timezone
import threading

import numpy as np

from app.media.clip_spool import ClipSpool
from app.media.clip_writer import AsyncClipWriter


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def image():
    return np.zeros((360, 640, 3), dtype=np.uint8)


def submit(writer, sequence):
    return writer.submit(
        "A1", "s1", sequence, NOW, image()
    )


def test_writer_drains_on_stop(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    writer = AsyncClipWriter(spool)

    writer.start()

    for i in range(10):
        assert submit(writer, i)

    assert writer.stop()
    assert spool.stats()["frames"] == 10
    assert writer.stats()["written"] == 10
    assert writer.stats()["pending_bytes"] == 0


def test_duplicate_is_not_error(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    writer = AsyncClipWriter(spool)

    writer.start()

    assert submit(writer, 1)
    assert submit(writer, 1)
    assert writer.stop()

    assert writer.stats()["written"] == 1
    assert writer.stats()["duplicates"] == 1
    assert writer.stats()["errors"] == 0


def test_quota_error_is_observable(tmp_path):
    spool = ClipSpool(
        tmp_path / "spool", max_bytes=10
    )

    writer = AsyncClipWriter(spool)
    writer.start()

    assert submit(writer, 1)
    assert writer.stop()

    assert writer.stats()["errors"] == 1
    assert writer.stats()["written"] == 0


def test_queue_is_bounded():
    entered = threading.Event()
    release = threading.Event()

    class SlowSpool:
        def add_frame(self, *args):
            entered.set()
            if not release.wait(timeout=5):
                raise TimeoutError()
            return True

    writer = AsyncClipWriter(
        SlowSpool(), max_pending=1
    )

    writer.start()

    try:
        assert submit(writer, 1)
        assert entered.wait(timeout=2)

        assert submit(writer, 2)
        assert not submit(writer, 3)

        assert writer.stats()["dropped"] == 1

    finally:
        release.set()
        assert writer.stop()


def test_memory_limit(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    writer = AsyncClipWriter(
        spool, max_pending_bytes=100
    )

    writer.start()

    assert not submit(writer, 1)
    assert writer.stop()

    assert writer.stats()["dropped"] == 1


def test_reject_after_stop(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    writer = AsyncClipWriter(spool)

    writer.start()
    assert writer.stop()

    assert not submit(writer, 1)


def test_reject_before_start(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    writer = AsyncClipWriter(spool)

    assert not submit(writer, 1)
