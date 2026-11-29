from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

import app.multicamera.coordinator as module


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def coordinator_class():
    matches = [
        value for value in vars(module).values()
        if isinstance(value, type)
        and value.__module__ == module.__name__
        and "set_clip_writer" in vars(value)
    ]

    assert len(matches) == 1
    return matches[0]


def setup():
    cls = coordinator_class()
    coordinator = cls.__new__(cls)

    context = SimpleNamespace(
        camera_id="A1",
        session_id="session-1",
    )

    latest = SimpleNamespace(
        sequence=42,
        captured_at=NOW,
    )

    frame = np.zeros(
        (360, 640, 3),
        dtype=np.uint8,
    )

    return coordinator, context, latest, frame


def test_disabled_writer():
    coordinator, context, latest, frame = setup()

    assert coordinator._submit_clip_frame(
        context, latest, frame
    ) is False


def test_correct_frame_identity():
    coordinator, context, latest, frame = setup()

    calls = []

    class Writer:
        def submit(self, *args):
            calls.append(args)
            return True

    coordinator.set_clip_writer(Writer())

    assert coordinator._submit_clip_frame(
        context, latest, frame
    )

    assert len(calls) == 1

    camera, session, sequence, captured, pixels = calls[0]

    assert camera == "A1"
    assert session == "session-1"
    assert sequence == 42
    assert captured == NOW
    assert pixels is frame


def test_writer_error_isolated():
    coordinator, context, latest, frame = setup()

    class BrokenWriter:
        def submit(self, *args):
            raise OSError("Simulated disk failure")

    coordinator.set_clip_writer(BrokenWriter())

    assert coordinator._submit_clip_frame(
        context, latest, frame
    ) is False


def test_writer_backpressure_isolated():
    coordinator, context, latest, frame = setup()

    class FullWriter:
        def submit(self, *args):
            return False

    coordinator.set_clip_writer(FullWriter())

    assert coordinator._submit_clip_frame(
        context, latest, frame
    ) is False
