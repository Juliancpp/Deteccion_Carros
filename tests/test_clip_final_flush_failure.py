import threading

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.multicamera.coordinator import MultiCameraCoordinator


def build_coordinator():
    coordinator = object.__new__(MultiCameraCoordinator)

    coordinator._clip_lifecycle = Mock()
    coordinator._lock = threading.Lock()
    coordinator._stop_event = threading.Event()
    coordinator._stopped_event = threading.Event()
    coordinator._thread = None
    coordinator._running = True

    now = datetime.now(timezone.utc)

    coordinator.contexts = [
        SimpleNamespace(
            camera_id=camera,
            session_id="s1",
            _clip_latest_capture=("s1", now),
        )
        for camera in ("A1", "A5")
    ]

    return coordinator


def test_clip_forced_advance_propagates_failure():
    coordinator = build_coordinator()

    coordinator._clip_lifecycle.advance.side_effect = (
        RuntimeError("forced failure")
    )

    with pytest.raises(RuntimeError):
        coordinator._flush_clip_lifecycle(
            coordinator.contexts[0]
        )


def test_clip_stop_continues_after_flush_failure():
    coordinator = build_coordinator()

    coordinator._clip_lifecycle.advance.side_effect = [
        RuntimeError("A1 failure"),
        1,
    ]

    assert coordinator.stop(stop_streams=False) is False

    calls = coordinator._clip_lifecycle.advance.call_args_list

    assert len(calls) == 2
    assert calls[0].args[0] == "A1"
    assert calls[1].args[0] == "A5"

    assert coordinator._stopped_event.is_set()
    assert not coordinator._running


def test_clip_stop_successful_flush():
    coordinator = build_coordinator()

    coordinator._clip_lifecycle.advance.return_value = 1

    assert coordinator.stop(stop_streams=False) is True
    assert coordinator._clip_lifecycle.advance.call_count == 2


def test_clip_interruption_preserves_reservation_on_failure():
    coordinator = build_coordinator()

    coordinator._clip_lifecycle.advance.side_effect = (
        RuntimeError("forced failure")
    )

    coordinator._interrupt_clip_session(
        coordinator.contexts[0]
    )

    coordinator._clip_lifecycle.interrupt_session.assert_not_called()
