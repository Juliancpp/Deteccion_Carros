from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from threading import Lock
import queue

from app.media.clip_spool import ClipSpool
from app.media.clip_lifecycle import ClipLifecycle
from app.multicamera.coordinator import MultiCameraCoordinator


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def setup(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    lifecycle = ClipLifecycle(spool)

    coordinator = MultiCameraCoordinator.__new__(
        MultiCameraCoordinator
    )

    coordinator._lock = Lock()
    coordinator._event_queue = queue.Queue()
    coordinator._event_queue_dropped = 0
    coordinator.set_clip_lifecycle(lifecycle)

    context = SimpleNamespace(
        camera_id="A1",
        events_published=0,
        event_queue_dropped=0,
    )

    event = SimpleNamespace(
        event_id="event-1",
        camera_id="A1",
        session_id="session-1",
        track_id=10,
        direction="INWARD",
        captured_at=NOW,
    )

    return coordinator, context, event, spool


def room(track=10, session="session-1"):
    return SimpleNamespace(
        event_type="ROOM_ENTRY",
        camera_id="A1",
        session_id=session,
        track_id=track,
        occurred_at=NOW + timedelta(seconds=20),
    )


def test_crossing_creates_reservation(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    coordinator._publish_event(context, event)

    reservation = spool.get_reservation(event.event_id)

    assert reservation is not None
    assert reservation["state"] == "ACTIVE"
    assert context.events_published == 1
    assert coordinator._event_queue.get_nowait() is event


def test_reservation_exists_before_enqueue(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    class CheckingQueue:
        def put_nowait(self, candidate):
            assert spool.get_reservation(
                candidate.event_id
            ) is not None

    coordinator._event_queue = CheckingQueue()
    coordinator._publish_event(context, event)

    assert context.events_published == 1


def test_room_seals_crossing(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    coordinator._publish_event(context, event)
    coordinator._notify_clip_rooms([room()])

    reservation = spool.get_reservation(event.event_id)

    assert reservation["state"] == "SEALED"
    assert reservation["seal_reason"] == "ROOM_ENTRY"


def test_unrelated_room_ignored(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    coordinator._publish_event(context, event)
    coordinator._notify_clip_rooms([
        room(track=99),
        room(session="session-2"),
    ])

    assert spool.get_reservation(
        event.event_id
    )["state"] == "ACTIVE"


def test_reservation_failure_does_not_drop_event(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    class BrokenLifecycle:
        def on_crossing(self, *args):
            raise OSError("Simulated storage failure")

    coordinator.set_clip_lifecycle(BrokenLifecycle())
    coordinator._publish_event(context, event)

    assert context.events_published == 1
    assert coordinator._event_queue.get_nowait() is event


def test_room_failure_isolated(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    class BrokenLifecycle:
        def on_room_entry(self, *args):
            raise OSError("Simulated storage failure")

    coordinator.set_clip_lifecycle(BrokenLifecycle())
    coordinator._notify_clip_rooms([room()])


def test_disabled_lifecycle(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    coordinator.set_clip_lifecycle(None)
    coordinator._publish_event(context, event)

    assert spool.get_reservation(event.event_id) is None
    assert context.events_published == 1


def test_rejected_event_leaves_recoverable_reservation(tmp_path):
    coordinator, context, event, spool = setup(tmp_path)

    coordinator._event_queue = queue.Queue(maxsize=1)
    coordinator._event_queue.put_nowait(object())

    coordinator._publish_event(context, event)

    assert context.event_queue_dropped == 1
    assert context.events_published == 0

    # Pendiente de reconciliación de reservas huérfanas.
    assert spool.get_reservation(event.event_id) is not None
