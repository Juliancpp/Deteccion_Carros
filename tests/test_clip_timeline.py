from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.media.clip_timeline import build_timeline


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)

FRAME = np.zeros(
    (360, 640, 3),
    dtype=np.uint8,
)


def frame(seconds, sequence=1):
    return {
        "captured_at": NOW + timedelta(seconds=seconds),
        "sequence": sequence,
        "frame": FRAME,
    }


def timeline(frames, seconds=10, fps=5):
    return list(build_timeline(
        frames,
        NOW,
        NOW + timedelta(seconds=seconds),
        fps=fps,
    ))


def test_expected_duration():
    result = timeline([
        frame(i / 5, i)
        for i in range(50)
    ])

    assert len(result) == 50
    assert not any(
        item["synthetic"] for item in result
    )


def test_gap_preserves_duration():
    frames = [
        frame(i / 5, i)
        for i in range(50)
        if not 15 <= i < 35
    ]

    result = timeline(frames)

    assert len(result) == 50
    assert sum(
        item["synthetic"] for item in result
    ) == 20


def test_empty_timeline_contains_only_markers():
    result = timeline([])

    assert len(result) == 50
    assert all(
        item["synthetic"] for item in result
    )


def test_duplicate_slot_not_repeated():
    result = timeline([
        frame(0, 1),
        frame(0, 2),
    ])

    real = [
        item for item in result
        if not item["synthetic"]
    ]

    assert len(real) == 1


def test_outside_window_ignored():
    result = timeline([
        frame(-1),
        frame(11),
    ])

    assert all(
        item["synthetic"] for item in result
    )


def test_original_timestamp_preserved():
    result = timeline([
        frame(0.21, 9)
    ])

    assert result[1]["sequence"] == 9
    assert result[1]["captured_at"] == (
        NOW + timedelta(seconds=0.21)
    )


def test_unordered_frames():
    result = timeline([
        frame(2, 10),
        frame(0, 1),
        frame(1, 5),
    ])

    real = [
        item["sequence"]
        for item in result
        if not item["synthetic"]
    ]

    assert real == [1, 5, 10]


def test_invalid_duration():
    with pytest.raises(ValueError):
        timeline([], seconds=0)


def test_excessive_duration():
    with pytest.raises(ValueError):
        timeline([], seconds=121)


@pytest.mark.parametrize("fps", [
    0, -1, float("nan"), float("inf")
])
def test_invalid_fps(fps):
    with pytest.raises(ValueError):
        timeline([], fps=fps)
