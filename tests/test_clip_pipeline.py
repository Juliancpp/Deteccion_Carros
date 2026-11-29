from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
import time

import numpy as np
import pytest

from app.hotel.store import HotelStore
from app.media.clip_pipeline import DurableClipPipeline


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


@pytest.fixture
def pipeline(tmp_path):
    db = tmp_path / "hotel.db"

    store = HotelStore(str(db))
    store.close()

    inbox = Mock()
    inbox.get_job_state.return_value = None

    coordinator = Mock()

    pipeline = DurableClipPipeline(
        db_path=db,
        clips_dir=tmp_path / "clips",
        inbox=inbox,
        coordinator=coordinator,
    )

    yield pipeline

    assert pipeline.stop(drain=False)


def test_pipeline_start_stop(pipeline):
    recovery = pipeline.start()

    assert recovery["interrupted"] == 0
    assert pipeline.is_alive()

    pipeline.coordinator.set_clip_writer.assert_called_once_with(
        pipeline.writer
    )

    pipeline.coordinator.set_clip_lifecycle.assert_called_once_with(
        pipeline.lifecycle
    )

    assert pipeline.stop()
    assert not pipeline.is_alive()


def test_capture_persisted(pipeline):
    pipeline.start()

    frame = np.zeros(
        (540, 960, 3),
        dtype=np.uint8,
    )

    assert pipeline.writer.submit(
        "A1", "session-1", 1, NOW, frame
    )

    checkpoint = pipeline.writer.checkpoint()

    assert pipeline.writer.wait_until(
        checkpoint, timeout=10
    )

    assert pipeline.spool.stats()["frames"] == 1


def test_recover_interrupted_reservation(pipeline):
    pipeline.inbox.get_job_state.return_value = "pending"

    pipeline.lifecycle.on_crossing(
        "event-1", "A1", "session-1",
        10, "INWARD", NOW,
    )

    recovery = pipeline.start()

    assert recovery["interrupted"] == 1

    reservation = pipeline.spool.get_reservation(
        "event-1"
    )

    assert reservation["state"] == "SEALED"
    assert reservation["seal_reason"] == "PROCESS_INTERRUPTED"

    # El evento todavía no existe: conservar la reserva
    # para el siguiente arranque sin esperar el drenaje.
    assert pipeline.stop(drain=False)

    assert not pipeline.is_alive()

    assert pipeline.spool.get_reservation(
        "event-1"
    )["state"] == "SEALED"


def test_orphan_released(pipeline):
    pipeline.lifecycle.on_crossing(
        "orphan", "A1", "session-1",
        10, "INWARD", NOW,
    )

    recovery = pipeline.start()

    assert recovery["orphans"]["released"] == 1

    assert pipeline.spool.get_reservation(
        "orphan"
    )["state"] == "RELEASED"


def test_maintenance_protects_reserved_frames(pipeline):
    frame = np.zeros(
        (540, 960, 3),
        dtype=np.uint8,
    )

    pipeline.lifecycle.on_crossing(
        "event-1", "A1", "session-1",
        10, "INWARD", NOW,
    )

    for sequence, seconds in enumerate(
        [-300, -5, 0, 300]
    ):
        pipeline.spool.add_frame(
            "A1", "session-1", sequence,
            NOW + timedelta(seconds=seconds),
            frame,
        )

    deleted = pipeline.maintenance.run_once()

    assert deleted == 1
    assert pipeline.spool.stats()["frames"] == 3


def test_pipeline_metrics(pipeline):
    pipeline.start()

    stats = pipeline.stats()

    assert "writer" in stats
    assert "worker" in stats
    assert "storage" in stats


def test_adapter_existing_reservation(pipeline):
    pipeline.lifecycle.on_crossing(
        "event-1", "A1", "session-1",
        10, "OUTWARD", NOW,
    )

    assert pipeline.adapter.request_clip(
        "event-1"
    )


def test_adapter_missing_reservation(pipeline):
    pipeline.adapter.repository = Mock()

    assert not pipeline.adapter.request_clip(
        "missing"
    )

    kwargs = (
        pipeline.adapter.repository
        .commit_result.call_args.kwargs
    )

    assert kwargs["status"] == "FAILED"
    assert kwargs["reason"] == "RESERVATION_MISSING"


def test_end_to_end_video(pipeline):
    event_id = "complete-event"

    with pipeline.repository.connection() as conn:
        conn.execute("""
            INSERT INTO hotel_vehicle_events (
                event_id, occurred_at,
                camera_id, camera_name,
                track_id, movement,
                movement_confidence,
                event_type,
                plate_confidence, plate_status,
                plate_candidates,
                room_confidence, room_status,
                vehicle_class, vehicle_confidence,
                review_required, notes,
                clip_status
            ) VALUES (
                ?, ?, 'A1', 'A1',
                10, 'OUTWARD', 1,
                'SALIDA', 0, 'NO_LEGIBLE',
                '[]', 0, 'NO_DET',
                'car', 1, 0, '', 'PENDING'
            )
        """, (event_id, NOW.isoformat()))

    pipeline.start()

    pipeline.lifecycle.on_crossing(
        event_id, "A1", "session-1",
        10, "OUTWARD", NOW,
    )

    frame = np.zeros(
        (540, 960, 3),
        dtype=np.uint8,
    )

    for sequence in range(55):
        timestamp = NOW + timedelta(
            seconds=-6 + sequence / 5
        )

        pipeline.spool.add_frame(
            "A1", "session-1",
            sequence, timestamp, frame,
        )

    pipeline.lifecycle.advance(
        "A1", "session-1",
        NOW + timedelta(seconds=5),
    )

    deadline = time.monotonic() + 30
    result = None

    while time.monotonic() < deadline:
        result = pipeline.repository.get_result(
            event_id
        )

        if result is not None:
            reservation = pipeline.spool.get_reservation(
                event_id
            )

            if reservation["state"] == "RELEASED":
                break

        time.sleep(0.1)

    assert result is not None
    assert result["status"] == "READY"
    assert result["sha256"]
    assert result["coverage"]["coverage_ratio"] >= 0.90

    from pathlib import Path

    assert Path(result["path"]).is_file()

    assert pipeline.spool.get_reservation(
        event_id
    )["state"] == "RELEASED"
