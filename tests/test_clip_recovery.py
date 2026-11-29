from datetime import datetime, timezone, timedelta

from app.media.clip_spool import ClipSpool
from app.media.clip_lifecycle import ClipLifecycle


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def setup(tmp_path):
    return ClipLifecycle(
        ClipSpool(tmp_path / "spool")
    )


def reserve(lifecycle, event="e1",
            camera="A1", session="s1"):
    lifecycle.on_crossing(
        event, camera, session,
        10, "INWARD", NOW,
    )


def test_interrupted_session_is_sealed(tmp_path):
    lifecycle = setup(tmp_path)
    reserve(lifecycle)

    assert lifecycle.interrupt_session(
        "A1", "s1"
    ) == 1

    row = lifecycle.spool.get_reservation("e1")

    assert row["state"] == "SEALED"
    assert row["seal_reason"] == "SESSION_INTERRUPTED"


def test_interruption_preserves_expected_window(tmp_path):
    lifecycle = setup(tmp_path)
    reserve(lifecycle)

    before = lifecycle.spool.get_reservation("e1")

    lifecycle.interrupt_session("A1", "s1")

    after = lifecycle.spool.get_reservation("e1")

    assert before["start"] == after["start"]
    assert before["end"] == after["end"]


def test_interruption_isolates_cameras(tmp_path):
    lifecycle = setup(tmp_path)

    reserve(lifecycle, "e1", "A1")
    reserve(lifecycle, "e2", "A5")

    lifecycle.interrupt_session("A1", "s1")

    assert lifecycle.spool.get_reservation(
        "e2"
    )["state"] == "ACTIVE"


def test_interruption_isolates_sessions(tmp_path):
    lifecycle = setup(tmp_path)

    reserve(lifecycle, "e1", session="s1")
    reserve(lifecycle, "e2", session="s2")

    lifecycle.interrupt_session("A1", "s1")

    assert lifecycle.spool.get_reservation(
        "e2"
    )["state"] == "ACTIVE"


def test_restart_recovers_active_reservations(tmp_path):
    lifecycle = setup(tmp_path)
    reserve(lifecycle)

    recovered = ClipLifecycle(
        ClipSpool(lifecycle.spool.directory)
    )

    assert recovered.recover_interrupted() == 1

    row = recovered.spool.get_reservation("e1")

    assert row["state"] == "SEALED"
    assert row["seal_reason"] == "PROCESS_INTERRUPTED"


def test_recovery_is_idempotent(tmp_path):
    lifecycle = setup(tmp_path)
    reserve(lifecycle)

    assert lifecycle.recover_interrupted() == 1
    assert lifecycle.recover_interrupted() == 0


def test_recovery_preserves_room_confirmation(tmp_path):
    lifecycle = setup(tmp_path)
    reserve(lifecycle)

    lifecycle.on_room_entry(
        "A1", "s1", 10,
        NOW + timedelta(seconds=20),
    )

    assert lifecycle.recover_interrupted() == 0

    assert lifecycle.spool.get_reservation(
        "e1"
    )["seal_reason"] == "ROOM_ENTRY"


def test_list_sealed_excludes_active_and_released(tmp_path):
    lifecycle = setup(tmp_path)

    reserve(lifecycle, "e1", session="s1")
    reserve(lifecycle, "e2", session="s2")
    reserve(lifecycle, "e3", session="s3")

    lifecycle.interrupt_session("A1", "s1")
    lifecycle.interrupt_session("A1", "s3")

    lifecycle.spool.release("e3")

    rows = lifecycle.list_sealed()

    assert [row["event_id"] for row in rows] == ["e1"]
