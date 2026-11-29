from datetime import datetime, timezone
from threading import Event

import numpy as np
import pytest

from app.media.clip_writer import AsyncClipWriter


NOW = datetime.now(timezone.utc)
FRAME = np.zeros((360, 640, 3), dtype=np.uint8)


class SlowSpool:
    def __init__(self):
        self.started = Event()
        self.resume = Event()

    def add_frame(self, *args):
        self.started.set()

        if not self.resume.wait(5):
            raise TimeoutError("Test timeout")

        return True


def test_checkpoint_waits_for_pending_write():
    spool = SlowSpool()
    writer = AsyncClipWriter(spool)
    writer.start()

    try:
        assert writer.submit("A1", "s1", 1, NOW, FRAME)
        assert spool.started.wait(2)

        checkpoint = writer.checkpoint()

        assert checkpoint == 1
        assert not writer.wait_until(checkpoint, 0.01)

        spool.resume.set()

        assert writer.wait_until(checkpoint, 2)

    finally:
        spool.resume.set()
        assert writer.stop()


def test_empty_checkpoint():
    writer = AsyncClipWriter(None)

    assert writer.checkpoint() == 0
    assert writer.wait_until(0, 0)


def test_invalid_checkpoint():
    writer = AsyncClipWriter(None)

    with pytest.raises(ValueError):
        writer.wait_until(1, 0)


def test_failed_write_finishes_checkpoint():
    class BrokenSpool:
        def add_frame(self, *args):
            raise OSError("Simulated failure")

    writer = AsyncClipWriter(BrokenSpool())
    writer.start()

    try:
        assert writer.submit("A1", "s1", 1, NOW, FRAME)
        assert writer.wait_until(writer.checkpoint(), 2)

        assert writer.stats()["errors"] == 1
        assert writer.stats()["finished"] == 1
        assert writer.stats()["written"] == 0

    finally:
        assert writer.stop()
