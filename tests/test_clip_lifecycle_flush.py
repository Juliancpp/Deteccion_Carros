from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from app.multicamera.coordinator import MultiCameraCoordinator


def setup():
    coordinator = object.__new__(MultiCameraCoordinator)

    coordinator._clip_lifecycle = Mock()
    coordinator._clip_lifecycle.advance.return_value = 1

    context = SimpleNamespace(
        camera_id="A1",
        session_id="session-1",
    )

    now = datetime.now(timezone.utc)

    return coordinator, context, now


def test_clip_flush_bypasses_throttle():
    coordinator, context, now = setup()

    coordinator._advance_clip_lifecycle(context, now)

    latest = now + timedelta(milliseconds=400)

    coordinator._advance_clip_lifecycle(context, latest)

    lifecycle = coordinator._clip_lifecycle

    assert lifecycle.advance.call_count == 1

    coordinator._flush_clip_lifecycle(context)

    assert lifecycle.advance.call_count == 2

    lifecycle.advance.assert_called_with(
        "A1",
        "session-1",
        latest,
    )


def test_clip_flush_does_not_mix_sessions():
    coordinator, context, now = setup()

    coordinator._advance_clip_lifecycle(context, now)

    context.session_id = "session-2"

    assert coordinator._flush_clip_lifecycle(context) == 0

    assert coordinator._clip_lifecycle.advance.call_count == 1


def test_clip_flush_without_observed_frame():
    coordinator, context, now = setup()

    assert coordinator._flush_clip_lifecycle(context) == 0

    coordinator._clip_lifecycle.advance.assert_not_called()


def test_clip_flush_precedes_interruption():
    coordinator, context, now = setup()

    coordinator._advance_clip_lifecycle(context, now)

    latest = now + timedelta(milliseconds=600)

    coordinator._advance_clip_lifecycle(context, latest)

    lifecycle = coordinator._clip_lifecycle
    lifecycle.reset_mock()

    coordinator._interrupt_clip_session(context)

    assert [
        call[0] for call in lifecycle.method_calls
    ] == [
        "advance",
        "interrupt_session",
    ]

    lifecycle.advance.assert_called_once_with(
        "A1",
        "session-1",
        latest,
    )
