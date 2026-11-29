from datetime import datetime, timedelta, timezone

import pytest

from app.media.clip_result import evaluate_clip


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def reservation(direction="INWARD", reason="ROOM_ENTRY"):
    return {
        "state": "SEALED",
        "direction": direction,
        "seal_reason": reason,
        "start": NOW.timestamp(),
        "end": (NOW + timedelta(seconds=10)).timestamp(),
    }


def frames(count=51):
    return [
        {
            "captured_at": NOW + timedelta(
                seconds=i / 5
            )
        }
        for i in range(count)
    ]


def test_complete_entry():
    result = evaluate_clip(reservation(), frames())

    assert result.status == "READY"
    assert result.reason == "COMPLETE"


def test_complete_exit():
    result = evaluate_clip(
        reservation("OUTWARD", "EXIT_WINDOW"),
        frames(),
    )

    assert result.status == "READY"


def test_entry_without_room_is_partial():
    result = evaluate_clip(
        reservation(reason="ROOM_TIMEOUT"),
        frames(),
    )

    assert result.status == "PARTIAL"
    assert result.reason == "ROOM_TIMEOUT"


@pytest.mark.parametrize("reason", [
    "SESSION_INTERRUPTED",
    "PROCESS_INTERRUPTED",
])
def test_interrupted_video_is_partial(reason):
    result = evaluate_clip(
        reservation(reason=reason),
        frames(),
    )

    assert result.status == "PARTIAL"


def test_missing_frames_is_partial():
    result = evaluate_clip(
        reservation(),
        frames(10),
    )

    assert result.status == "PARTIAL"
    assert result.reason == "INCOMPLETE_COVERAGE"


def test_no_frames_is_failed():
    result = evaluate_clip(reservation(), [])

    assert result.status == "FAILED"


def test_unknown_end_is_partial():
    result = evaluate_clip(
        reservation(reason=None),
        frames(),
    )

    assert result.status == "PARTIAL"


def test_wrong_end_for_direction():
    result = evaluate_clip(
        reservation("INWARD", "EXIT_WINDOW"),
        frames(),
    )

    assert result.status == "PARTIAL"


def test_active_reservation_rejected():
    row = reservation()
    row["state"] = "ACTIVE"

    with pytest.raises(ValueError):
        evaluate_clip(row, frames())
