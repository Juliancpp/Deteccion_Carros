from datetime import datetime, timedelta, timezone

import pytest

from app.media.clip_spool import ClipSpool
from app.media.clip_lifecycle import ClipLifecycle


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def at(seconds):
    return NOW + timedelta(seconds=seconds)


@pytest.fixture
def lifecycle(tmp_path):
    return ClipLifecycle(
        ClipSpool(tmp_path / "spool")
    )


def crossing(lifecycle, event="e1", track=10,
             direction="INWARD"):
    return lifecycle.on_crossing(
        event, "A1", "s1", track,
        direction, NOW,
    )


def test_entry_window(lifecycle):
    assert crossing(lifecycle)

    row = lifecycle.spool.get_reservation("e1")

    assert row["start"] == at(-6).timestamp()
    assert row["end"] == at(60).timestamp()
    assert row["state"] == "ACTIVE"
    assert row["track_id"] == 10


def test_exit_window(lifecycle):
    crossing(lifecycle, direction="OUTWARD")

    row = lifecycle.spool.get_reservation("e1")

    assert row["start"] == at(-6).timestamp()
    assert row["end"] == at(5).timestamp()


def test_room_seals_entry(lifecycle):
    crossing(lifecycle)

    assert lifecycle.on_room_entry(
        "A1", "s1", 10, at(40)
    ) == "e1"

    row = lifecycle.spool.get_reservation("e1")

    assert row["state"] == "SEALED"
    assert row["end"] == at(40).timestamp()
    assert row["seal_reason"] == "ROOM_ENTRY"


def test_wrong_track_ignored(lifecycle):
    crossing(lifecycle)

    assert lifecycle.on_room_entry(
        "A1", "s1", 99, at(20)
    ) is None


def test_wrong_session_ignored(lifecycle):
    crossing(lifecycle)

    assert lifecycle.on_room_entry(
        "A1", "s2", 10, at(20)
    ) is None


def test_wrong_camera_ignored(lifecycle):
    crossing(lifecycle)

    assert lifecycle.on_room_entry(
        "A5", "s1", 10, at(20)
    ) is None


def test_room_does_not_seal_exit(lifecycle):
    crossing(lifecycle, direction="OUTWARD")

    assert lifecycle.on_room_entry(
        "A1", "s1", 10, at(3)
    ) is None


def test_entry_timeout(lifecycle):
    crossing(lifecycle)

    assert lifecycle.advance("A1", "s1", at(59)) == 0
    assert lifecycle.advance("A1", "s1", at(60)) == 1

    row = lifecycle.spool.get_reservation("e1")

    assert row["seal_reason"] == "ROOM_TIMEOUT"


def test_exit_finishes(lifecycle):
    crossing(lifecycle, direction="OUTWARD")

    assert lifecycle.advance("A1", "s1", at(4)) == 0
    assert lifecycle.advance("A1", "s1", at(5)) == 1

    row = lifecycle.spool.get_reservation("e1")

    assert row["seal_reason"] == "EXIT_WINDOW"


def test_idempotent_crossing(lifecycle):
    assert crossing(lifecycle)
    assert not crossing(lifecycle)


def test_conflicting_crossing(lifecycle):
    crossing(lifecycle)

    with pytest.raises(ValueError):
        crossing(lifecycle, track=99)


def test_simultaneous_vehicles(lifecycle):
    crossing(lifecycle, event="e1", track=10)
    crossing(lifecycle, event="e2", track=20)

    assert lifecycle.on_room_entry(
        "A1", "s1", 20, at(15)
    ) == "e2"

    assert lifecycle.spool.get_reservation(
        "e1"
    )["state"] == "ACTIVE"


def test_ambiguous_room_not_assigned(lifecycle):
    crossing(lifecycle, event="e1", track=10)
    crossing(lifecycle, event="e2", track=10)

    assert lifecycle.on_room_entry(
        "A1", "s1", 10, at(15)
    ) is None


def test_recovery_after_restart(lifecycle):
    crossing(lifecycle)

    recovered = ClipLifecycle(
        ClipSpool(lifecycle.spool.directory)
    )

    assert recovered.on_room_entry(
        "A1", "s1", 10, at(30)
    ) == "e1"


def test_advance_isolates_sessions(lifecycle):
    crossing(lifecycle)

    assert lifecycle.advance(
        "A1", "s2", at(100)
    ) == 0


def test_room_before_crossing_ignored(lifecycle):
    crossing(lifecycle)

    assert lifecycle.on_room_entry(
        "A1", "s1", 10, at(-1)
    ) is None
