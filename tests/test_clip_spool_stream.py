from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.media.clip_spool import ClipSpool


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
END = NOW + timedelta(seconds=10)

FRAME = np.zeros(
    (240, 320, 3),
    dtype=np.uint8,
)


@pytest.fixture
def spool(tmp_path):
    obj = ClipSpool(
        tmp_path / "spool",
        width=320,
        height=240,
    )

    for i in range(20):
        obj.add_frame(
            "A1", "s1", i,
            NOW + timedelta(seconds=i / 5),
            FRAME,
        )

    return obj


def test_read_all_batches(spool):
    result = list(spool.iter_frames(
        "A1", "s1", NOW, END,
        batch_size=3,
    ))

    assert len(result) == 20

    assert [
        item["sequence"] for item in result
    ] == list(range(20))


def test_timestamps_without_decoding(
    spool, monkeypatch
):
    def fail(*args, **kwargs):
        raise AssertionError("JPEG decoded")

    monkeypatch.setattr(
        "cv2.imdecode", fail
    )

    result = spool.get_timestamps(
        "A1", "s1", NOW, END
    )

    assert len(result) == 20
    assert result[0] == NOW


def test_writer_not_blocked_by_reader(spool):
    reader = spool.iter_frames(
        "A1", "s1", NOW, END,
        batch_size=3,
    )

    try:
        assert next(reader)["sequence"] == 0

        assert spool.add_frame(
            "A5", "s2", 100,
            NOW, FRAME,
        )

    finally:
        reader.close()


def test_equal_timestamps_across_batches(spool):
    for i in range(100, 105):
        spool.add_frame(
            "A5", "s2", i,
            NOW, FRAME,
        )

    result = list(spool.iter_frames(
        "A5", "s2", NOW, END,
        batch_size=2,
    ))

    assert [
        item["sequence"] for item in result
    ] == list(range(100, 105))


def test_camera_session_isolation(spool):
    assert not list(spool.iter_frames(
        "A5", "s1", NOW, END
    ))

    assert not list(spool.iter_frames(
        "A1", "s2", NOW, END
    ))


def test_empty_window(spool):
    assert not list(spool.iter_frames(
        "A1", "s1",
        END,
        END + timedelta(seconds=5),
    ))


@pytest.mark.parametrize("size", [0, -1, 65])
def test_invalid_batch_size(spool, size):
    with pytest.raises(ValueError):
        list(spool.iter_frames(
            "A1", "s1", NOW, END,
            batch_size=size,
        ))


def test_matches_original_reader(spool):
    original = list(spool.get_frames(
        "A1", "s1", NOW, END
    ))

    incremental = list(spool.iter_frames(
        "A1", "s1", NOW, END
    ))

    assert len(original) == len(incremental)

    for a, b in zip(original, incremental):
        assert a["sequence"] == b["sequence"]
        assert a["captured_at"] == b["captured_at"]
        assert np.array_equal(
            a["frame"], b["frame"]
        )
