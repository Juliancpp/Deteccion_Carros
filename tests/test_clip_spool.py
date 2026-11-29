from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.media.clip_spool import ClipSpool, ClipSpoolFull


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def image():
    return np.full(
        (360, 640, 3),
        120,
        dtype=np.uint8,
    )


def test_persist_and_reopen(tmp_path):
    path = tmp_path / "spool"

    spool = ClipSpool(path)
    spool.add_frame("A1", "session-1", 1, NOW, image())

    recovered = ClipSpool(path)

    frames = list(recovered.get_frames(
        "A1", "session-1",
        NOW, NOW + timedelta(seconds=1),
    ))

    assert len(frames) == 1
    assert frames[0]["sequence"] == 1
    assert frames[0]["frame"].shape == (540, 960, 3)


def test_duplicate_frame(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    assert spool.add_frame(
        "A1", "s1", 1, NOW, image()
    )

    assert not spool.add_frame(
        "A1", "s1", 1, NOW, image()
    )

    assert spool.stats()["frames"] == 1


def test_camera_isolation(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    for camera in ("A1", "A5"):
        spool.add_frame(camera, "s1", 1, NOW, image())

    frames = list(spool.get_frames("A1", "s1", NOW, NOW))

    assert len(frames) == 1
    assert spool.stats()["frames"] == 2


def test_session_isolation(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    for session in ("s1", "s2"):
        spool.add_frame("A1", session, 1, NOW, image())

    frames = list(spool.get_frames("A1", "s2", NOW, NOW))

    assert len(frames) == 1
    assert frames[0]["session_id"] == "s2"


def test_quota(tmp_path):
    spool = ClipSpool(tmp_path / "spool", max_bytes=10)

    with pytest.raises(ClipSpoolFull):
        spool.add_frame("A1", "s1", 1, NOW, image())

    assert spool.stats()["frames"] == 0


def test_private_permissions(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    assert spool.directory.stat().st_mode & 0o777 == 0o700
    assert spool.path.stat().st_mode & 0o777 == 0o600


def test_temporal_order(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    for sequence in (3, 1, 2):
        spool.add_frame(
            "A1", "s1", sequence,
            NOW + timedelta(seconds=sequence),
            image(),
        )

    frames = list(spool.get_frames(
        "A1", "s1", NOW,
        NOW + timedelta(seconds=5),
    ))

    assert [f["sequence"] for f in frames] == [1, 2, 3]


def test_naive_timestamp_rejected(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    with pytest.raises(ValueError):
        spool.add_frame(
            "A1", "s1", 1,
            NOW.replace(tzinfo=None),
            image(),
        )
