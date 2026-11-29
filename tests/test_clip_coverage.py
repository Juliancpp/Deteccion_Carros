from datetime import datetime, timedelta, timezone

from app.media.clip_coverage import assess_coverage


START = datetime(2026, 11, 27, tzinfo=timezone.utc)
END = START + timedelta(seconds=10)


def frames(first=0, last=50):
    return [
        START + timedelta(seconds=i / 5)
        for i in range(first, last + 1)
    ]


def test_complete_clip():
    result = assess_coverage(frames(), START, END)
    assert result.status == "READY"
    assert result.frame_count == 51


def test_missing_start():
    result = assess_coverage(frames(15), START, END)
    assert result.status == "PARTIAL"
    assert result.missing_start_seconds == 3


def test_missing_end():
    result = assess_coverage(frames(0, 25), START, END)
    assert result.status == "PARTIAL"
    assert result.missing_end_seconds == 5


def test_camera_interruption():
    timestamps = frames(0, 10) + frames(30, 50)
    result = assess_coverage(timestamps, START, END)
    assert result.status == "PARTIAL"
    assert result.max_gap_seconds == 4


def test_empty_clip():
    result = assess_coverage([], START, END)
    assert result.status == "FAILED"


def test_duplicate_frames():
    timestamps = frames() + frames()
    result = assess_coverage(timestamps, START, END)
    assert result.frame_count == 51
    assert result.status == "READY"


def test_four_frames_are_not_complete():
    result = assess_coverage(frames(0, 3), START, END)
    assert result.status == "PARTIAL"
