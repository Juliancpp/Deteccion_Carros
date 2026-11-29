from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.media.clip_timeline import (
    build_timeline,
    stream_timeline,
)


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
END = NOW + timedelta(seconds=10)


def frame(seconds, sequence=1):
    return {
        "captured_at": NOW + timedelta(seconds=seconds),
        "sequence": sequence,
        "frame": np.zeros(
            (240, 320, 3),
            dtype=np.uint8,
        ),
    }


def stream(items):
    return stream_timeline(
        items,
        NOW,
        END,
        width=320,
        height=240,
    )


def test_complete_timeline():
    result = list(stream(
        frame(i / 5, i)
        for i in range(50)
    ))

    assert len(result) == 50
    assert not any(
        item["synthetic"] for item in result
    )


def test_gap_preserved():
    result = list(stream(
        frame(i / 5, i)
        for i in range(50)
        if not 15 <= i < 35
    ))

    assert len(result) == 50
    assert sum(
        item["synthetic"] for item in result
    ) == 20


def test_empty_input():
    result = list(stream([]))

    assert len(result) == 50
    assert all(
        item["synthetic"] for item in result
    )


def test_duplicate_slot():
    result = list(stream([
        frame(0, 1),
        frame(0, 2),
    ]))

    real = [
        item for item in result
        if not item["synthetic"]
    ]

    assert len(real) == 1
    assert real[0]["sequence"] == 1


def test_unordered_input_rejected():
    with pytest.raises(ValueError):
        list(stream([
            frame(2),
            frame(1),
        ]))


def test_outside_window_ignored():
    result = list(stream([
        frame(-1),
        frame(11),
    ]))

    assert all(
        item["synthetic"] for item in result
    )


def test_incremental_consumption():
    consumed = []

    def source():
        for i in range(50):
            consumed.append(i)
            yield frame(i / 5, i)

    output = stream(source())

    first = next(output)

    assert first["sequence"] == 0
    assert len(consumed) == 2

    output.close()


def test_equivalent_to_original():
    items = [
        frame(i / 5 + 0.01, i)
        for i in range(50)
        if i % 7 != 0
    ]

    original = list(build_timeline(
        items,
        NOW,
        END,
        width=320,
        height=240,
    ))

    incremental = list(stream(items))

    assert [
        (item["sequence"], item["synthetic"])
        for item in original
    ] == [
        (item["sequence"], item["synthetic"])
        for item in incremental
    ]


def test_closest_frame_selected():
    result = list(stream([
        frame(0.15, 1),
        frame(0.20, 2),
        frame(0.23, 3),
    ]))

    assert result[1]["sequence"] == 2


def test_original_timestamp_preserved():
    result = list(stream([
        frame(0.21, 9)
    ]))

    assert result[1]["captured_at"] == (
        NOW + timedelta(seconds=0.21)
    )
