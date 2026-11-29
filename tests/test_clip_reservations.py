from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.media.clip_spool import ClipSpool


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def at(seconds):
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def spool(tmp_path):
    result = ClipSpool(tmp_path / "spool")
    frame = np.zeros((360, 640, 3), dtype=np.uint8)

    for i in range(10):
        result.add_frame("A1", "s1", i, at(i), frame)

    return result


def test_reservation_survives_restart(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(8))

    recovered = ClipSpool(spool.directory)

    assert recovered.get_reservation("e1")["state"] == "ACTIVE"


def test_prune_protects_active_frames(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(8))

    assert spool.prune(at(20)) == 3

    frames = list(spool.get_frames(
        "A1", "s1", at(0), at(20)
    ))

    assert [f["sequence"] for f in frames] == list(range(2, 9))


def test_sealed_reservation_protected(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(8))
    spool.seal("e1", at(5))

    assert spool.prune(at(20)) == 6
    assert spool.stats()["frames"] == 4


def test_release_allows_cleanup(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(8))
    spool.seal("e1", at(5))

    assert spool.release("e1")
    assert spool.prune(at(20)) == 10


def test_overlapping_reservations(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(6))
    spool.reserve("e2", "A1", "s1", at(4), at(8))

    spool.seal("e1", at(6))
    spool.release("e1")

    spool.prune(at(20))

    frames = list(spool.get_frames(
        "A1", "s1", at(0), at(20)
    ))

    assert [f["sequence"] for f in frames] == list(range(4, 9))


def test_reserve_is_idempotent(spool):
    assert spool.reserve("e1", "A1", "s1", at(2), at(8))
    assert not spool.reserve("e1", "A1", "s1", at(2), at(8))


def test_conflicting_identity_rejected(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(8))

    with pytest.raises(ValueError):
        spool.reserve("e1", "A5", "s1", at(2), at(8))


def test_invalid_seal_rejected(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(8))

    with pytest.raises(ValueError):
        spool.seal("e1", at(9))


def test_active_cannot_be_released(spool):
    spool.reserve("e1", "A1", "s1", at(2), at(8))

    assert not spool.release("e1")
    assert spool.get_reservation("e1")["state"] == "ACTIVE"


def test_session_isolation(spool):
    spool.reserve("e1", "A1", "different", at(2), at(8))

    assert spool.prune(at(20)) == 10


def test_camera_isolation(spool):
    spool.reserve("e1", "A5", "s1", at(2), at(8))

    assert spool.prune(at(20)) == 10
