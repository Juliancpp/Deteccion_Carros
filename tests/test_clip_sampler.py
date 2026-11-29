from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from app.media.clip_sampler import ClipFrameSampler


class Writer:
    def __init__(self):
        self.frames = []
        self.accept = True

    def submit(self, *args):
        if self.accept:
            self.frames.append(args)
        return self.accept


def frame(seq, generation=(0, 0)):
    return SimpleNamespace(
        sequence=seq,
        generation=generation,
        captured_at=datetime.now(timezone.utc),
        frame=np.zeros((32, 32, 3), dtype=np.uint8),
    )


def setup_sampler():
    writer = Writer()
    sampler = ClipFrameSampler("A1", writer, fps=5)
    sampler.bind((0, 0), "session-a")
    return sampler, writer


def test_sampling_30_to_5_fps():
    sampler, writer = setup_sampler()

    for i in range(300):
        sampler.submit(frame(i + 1), now=i / 30)

    assert len(writer.frames) == 50


def test_duplicate_sequence():
    sampler, writer = setup_sampler()

    assert sampler.submit(frame(1), now=0)
    assert not sampler.submit(frame(1), now=1)
    assert len(writer.frames) == 1


def test_unmapped_generation():
    sampler, writer = setup_sampler()

    assert not sampler.submit(
        frame(1, (1, 0)), now=0
    )
    assert sampler.stats()["unmapped"] == 1
    assert not writer.frames


def test_reconnect_isolation():
    sampler, writer = setup_sampler()

    assert sampler.submit(frame(1), now=0)

    sampler.bind((1, 0), "session-b")

    assert not sampler.submit(frame(2), now=1)

    assert sampler.submit(
        frame(1, (1, 0)), now=1
    )

    assert writer.frames[0][1] == "session-a"
    assert writer.frames[1][1] == "session-b"


def test_same_binding_preserves_cadence():
    sampler, writer = setup_sampler()

    assert sampler.submit(frame(1), now=0)

    sampler.bind((0, 0), "session-a")

    assert not sampler.submit(frame(2), now=0.1)
    assert sampler.submit(frame(3), now=0.2)


def test_writer_rejection():
    sampler, writer = setup_sampler()
    writer.accept = False

    assert not sampler.submit(frame(1), now=0)
    assert sampler.stats()["rejected"] == 1


def test_no_burst_after_delay():
    sampler, writer = setup_sampler()

    assert sampler.submit(frame(1), now=0)
    assert sampler.submit(frame(2), now=3.01)
    assert not sampler.submit(frame(3), now=3.02)

    assert len(writer.frames) == 2


def test_stop_prevents_submission():
    sampler, writer = setup_sampler()

    sampler.stop()

    assert not sampler.submit(frame(1), now=0)
    assert not writer.frames


def test_disconnect_unbind():
    sampler, writer = setup_sampler()

    sampler.bind(None, None)

    assert not sampler.submit(frame(1), now=0)
    assert not writer.frames
