import threading
from datetime import datetime, timezone

import numpy as np

from app.media.clip_writer import AsyncClipWriter


def test_writer_drains_backlog_with_larger_batches():
    entered = threading.Event()
    release = threading.Event()

    class Spool:
        def __init__(self):
            self.batches = []
            self.sequences = []

        def add_frames(self, batch):
            self.batches.append(len(batch))

            if len(self.batches) == 1:
                entered.set()
                assert release.wait(10)

            self.sequences.extend(
                item[2] for item in batch
            )

            return [True] * len(batch)

    spool = Spool()
    writer = AsyncClipWriter(spool, max_pending=32)

    frame = np.zeros((540, 960, 3), dtype=np.uint8)
    now = datetime.now(timezone.utc)

    writer.start()

    try:
        assert writer.submit(
            "A1", "session", 0, now, frame
        )

        assert entered.wait(5)

        for sequence in range(1, 31):
            assert writer.submit(
                "A1", "session", sequence, now, frame
            )

        checkpoint = writer.checkpoint()
        release.set()

        assert writer.wait_until(checkpoint, timeout=10)

    finally:
        release.set()
        assert writer.stop(timeout=15)

    assert spool.batches[0] <= 4
    assert max(spool.batches) == 16
    assert spool.sequences == list(range(31))
    assert writer.written == 31
    assert writer.dropped == 0
    assert writer.errors == 0
    assert writer.pending_bytes == 0
