from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.media.clip_spool import ClipSpool
from app.media.clip_lifecycle import ClipLifecycle
from app.multicamera.coordinator import MultiCameraCoordinator


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


@pytest.fixture
def setup(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    lifecycle = ClipLifecycle(spool)

    coordinator = MultiCameraCoordinator.__new__(
        MultiCameraCoordinator
    )

    coordinator.set_clip_lifecycle(lifecycle)

    context = SimpleNamespace(
        camera_id="A1",
        session_id="s1",
    )

    return spool, lifecycle, coordinator, context


def reserve(lifecycle, direction="OUTWARD"):
    lifecycle.on_crossing(
        "e1", "A1", "s1",
        10, direction, NOW,
    )


def test_exit_window_sealed(setup):
    spool, lifecycle, coordinator, context = setup

    reserve(lifecycle)

    coordinator._advance_clip_lifecycle(
        context,
        NOW + timedelta(seconds=5),
    )

    result = spool.get_reservation("e1")

    assert result["state"] == "SEALED"
    assert result["seal_reason"] == "EXIT_WINDOW"


def test_early_frame_does_not_seal(setup):
    spool, lifecycle, coordinator, context = setup

    reserve(lifecycle)

    coordinator._advance_clip_lifecycle(
        context,
        NOW + timedelta(seconds=2),
    )

    assert spool.get_reservation(
        "e1"
    )["state"] == "ACTIVE"


def test_entry_timeout(setup):
    spool, lifecycle, coordinator, context = setup

    reserve(lifecycle, "INWARD")

    coordinator._advance_clip_lifecycle(
        context,
        NOW + timedelta(seconds=61),
    )

    assert spool.get_reservation(
        "e1"
    )["seal_reason"] == "ROOM_TIMEOUT"


def test_session_interruption(setup):
    spool, lifecycle, coordinator, context = setup

    reserve(lifecycle)

    coordinator._interrupt_clip_session(context)

    result = spool.get_reservation("e1")

    assert result["state"] == "SEALED"
    assert result["seal_reason"] == "SESSION_INTERRUPTED"


def test_other_camera_not_interrupted(setup):
    spool, lifecycle, coordinator, context = setup

    reserve(lifecycle)

    context.camera_id = "A5"

    coordinator._interrupt_clip_session(context)

    assert spool.get_reservation(
        "e1"
    )["state"] == "ACTIVE"


def test_other_session_not_interrupted(setup):
    spool, lifecycle, coordinator, context = setup

    reserve(lifecycle)

    context.session_id = "s2"

    coordinator._interrupt_clip_session(context)

    assert spool.get_reservation(
        "e1"
    )["state"] == "ACTIVE"


def test_advance_failure_isolated(setup, monkeypatch):
    _, lifecycle, coordinator, context = setup

    monkeypatch.setattr(
        lifecycle,
        "advance",
        Mock(side_effect=OSError("Database failure")),
    )

    assert coordinator._advance_clip_lifecycle(
        context, NOW
    ) == 0


def test_interrupt_failure_isolated(setup, monkeypatch):
    _, lifecycle, coordinator, context = setup

    monkeypatch.setattr(
        lifecycle,
        "interrupt_session",
        Mock(side_effect=OSError("Database failure")),
    )

    assert coordinator._interrupt_clip_session(
        context
    ) == 0


def test_disabled_lifecycle(setup):
    _, _, coordinator, context = setup

    coordinator.set_clip_lifecycle(None)

    assert coordinator._advance_clip_lifecycle(
        context, NOW
    ) == 0

    assert coordinator._interrupt_clip_session(
        context
    ) == 0


def test_reconnect_interrupts_old_session(setup):
    spool, lifecycle, coordinator, context = setup

    reserve(lifecycle)

    context.last_stream_connected = True
    context.last_reconnect_count = 0
    context.last_consumed_sequence = 10
    context.last_loop_count = 0
    context.tracker = Mock()
    context.geometry_detector = None
    context.line_detector = None
    context.active_track_ids = set()

    status = SimpleNamespace(
        connected=True,
        reconnect_count=1,
        frame_sequence=0,
        loop_count=0,
    )

    coordinator._handle_reconnect_if_needed(
        context, status
    )

    assert context.session_id != "s1"

    assert spool.get_reservation(
        "e1"
    )["seal_reason"] == "SESSION_INTERRUPTED"
