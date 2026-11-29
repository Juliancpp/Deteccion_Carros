from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from app.multicamera.coordinator import MultiCameraCoordinator


def test_clip_advance_throttle():
    coordinator = SimpleNamespace(
        _clip_lifecycle=Mock()
    )

    lifecycle = coordinator._clip_lifecycle
    lifecycle.advance.return_value = 1

    advance = MultiCameraCoordinator._advance_clip_lifecycle

    start = datetime.now(timezone.utc)

    a1 = SimpleNamespace(
        camera_id="A1", session_id="session-1"
    )

    a5 = SimpleNamespace(
        camera_id="A5", session_id="session-2"
    )

    for index in range(50):
        instant = start + timedelta(
            milliseconds=index * 200
        )

        advance(coordinator, a1, instant)
        advance(coordinator, a5, instant)

    # 100 inferencias, solamente 20 consultas.
    assert lifecycle.advance.call_count == 20

    # Una sesión nueva debe comprobarse inmediatamente.
    a1.session_id = "session-3"

    advance(
        coordinator, a1,
        start + timedelta(seconds=9.9)
    )

    assert lifecycle.advance.call_count == 21

    # Un retroceso temporal no bloquea el avance.
    advance(coordinator, a1, start)

    assert lifecycle.advance.call_count == 22


def test_clip_advance_failure_can_retry():
    coordinator = SimpleNamespace(
        _clip_lifecycle=Mock()
    )

    lifecycle = coordinator._clip_lifecycle
    lifecycle.advance.side_effect = [
        RuntimeError("temporary failure"),
        1,
    ]

    context = SimpleNamespace(
        camera_id="A1", session_id="session-1"
    )

    now = datetime.now(timezone.utc)
    advance = MultiCameraCoordinator._advance_clip_lifecycle

    assert advance(coordinator, context, now) == 0

    assert advance(
        coordinator,
        context,
        now + timedelta(milliseconds=200),
    ) == 1

    assert lifecycle.advance.call_count == 2
