from datetime import datetime, timedelta, timezone

import pytest

from app.media.clip_coverage import assess_coverage
from app.media.clip_result import evaluate_clip


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
END = NOW + timedelta(seconds=10)


def timestamps(count=50):
    return [
        NOW + timedelta(seconds=i / 5)
        for i in range(count)
    ]


def test_full_density():
    result = assess_coverage(
        timestamps(), NOW, END
    )

    assert result.status == "READY"
    assert result.expected_frames == 50
    assert result.occupied_slots == 50
    assert result.coverage_ratio == 1


def test_one_fps_is_partial():
    result = assess_coverage(
        [
            NOW + timedelta(seconds=i)
            for i in range(11)
        ],
        NOW, END,
    )

    assert result.status == "PARTIAL"
    assert result.coverage_ratio < 0.30


def test_ninety_percent_accepted():
    result = assess_coverage(
        [
            ts for i, ts in enumerate(timestamps())
            if i not in {5, 15, 25, 35, 45}
        ],
        NOW, END,
    )

    assert result.status == "READY"
    assert result.coverage_ratio == pytest.approx(0.90)


def test_eighty_percent_rejected():
    result = assess_coverage(
        [
            ts for i, ts in enumerate(timestamps())
            if i % 5 != 2
        ],
        NOW, END,
    )

    assert result.status == "PARTIAL"
    assert result.coverage_ratio == pytest.approx(0.80)


def test_clustered_frames_do_not_inflate_coverage():
    result = assess_coverage(
        [
            NOW + timedelta(milliseconds=i)
            for i in range(50)
        ],
        NOW, END,
    )

    assert result.frame_count == 50
    assert result.occupied_slots == 1
    assert result.status == "PARTIAL"


def test_synthetic_frames_excluded():
    reservation = {
        "state": "SEALED",
        "direction": "INWARD",
        "seal_reason": "ROOM_ENTRY",
        "start": NOW.timestamp(),
        "end": END.timestamp(),
    }

    frames = [
        {
            "captured_at": ts,
            "synthetic": True,
        }
        for ts in timestamps()
    ]

    result = evaluate_clip(
        reservation, frames
    )

    assert result.status == "FAILED"
    assert result.coverage.frame_count == 0


@pytest.mark.parametrize("fps", [
    float("nan"), float("inf"), 0, -1
])
def test_invalid_fps(fps):
    with pytest.raises(ValueError):
        assess_coverage(
            timestamps(), NOW, END,
            fps=fps,
        )
