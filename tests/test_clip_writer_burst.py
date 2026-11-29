from datetime import datetime, timezone
import threading

import numpy as np

from app.media.clip_writer import AsyncClipWriter


class BlockingSpool:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.saved = []

    def add_frames(self, items):
        self.started.set()

        if not self.release.wait(10):
            raise TimeoutError("Test timeout")

        self.saved.extend(item[2] for item in items)
        return [True] * len(items)


def test_writer_absorbs_burst():
    spool = BlockingSpool()
    writer = AsyncClipWriter(spool)

    frame = np.zeros((540, 960, 3), dtype=np.uint8)
    now = datetime.now(timezone.utc)

    writer.start()

    try:
        assert writer.submit(
            "A1", "session", 0, now, frame
        )

        assert spool.started.wait(5)

        for i in range(1, 30):
            assert writer.submit(
                "A1", "session", i, now, frame
            )

        stats = writer.stats()

        assert stats["dropped"] == 0
        assert stats["pending_high_water"] == 30
        assert stats["inflight_total"] == 30
        assert stats["pending_bytes"] <= 64 * 1024**2

        spool.release.set()

        assert writer.wait_until(
            writer.checkpoint(), timeout=10
        )

        assert spool.saved == list(range(30))
        assert writer.stats()["written"] == 30
        assert writer.stats()["pending_bytes"] == 0

    finally:
        spool.release.set()
        assert writer.stop()
