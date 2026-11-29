"""Crash recovery of the durable multimedia processor."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock
import hashlib
import multiprocessing
import os
import signal

import numpy as np
import pytest

from app.hotel.store import HotelStore
from app.media.clip_pipeline import DurableClipPipeline
from app.media import clip_processor


EVENT = "crash-test-event"
NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


def build_pipeline(path):
    inbox = Mock()
    inbox.get_job_state.return_value = "completed"

    return DurableClipPipeline(
        db_path=path / "hotel.db",
        clips_dir=path / "clips",
        inbox=inbox,
        coordinator=Mock(),
    )


def prepare(path):
    store = HotelStore(str(path / "hotel.db"))
    store.close()

    pipeline = build_pipeline(path)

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
        """, (EVENT, NOW.isoformat()))

    pipeline.lifecycle.on_crossing(
        EVENT, "A1", "session-1",
        10, "OUTWARD", NOW,
    )

    frame = np.zeros((540, 960, 3), np.uint8)
    frame[:32, :32] = (255, 0, 0)

    for sequence in range(55):
        assert pipeline.spool.add_frame(
            "A1",
            "session-1",
            sequence,
            NOW + timedelta(
                seconds=-6 + sequence / 5
            ),
            frame,
        )

    assert pipeline.lifecycle.advance(
        "A1", "session-1",
        NOW + timedelta(seconds=5),
    ) == 1


def interrupt(path, stage):
    pipeline = build_pipeline(path)

    def crash(*args, **kwargs):
        os.kill(os.getpid(), signal.SIGKILL)

    if stage == "before-publish":
        clip_processor.publish_stream = crash

    elif stage == "before-commit":
        pipeline.repository.commit_result = crash

    elif stage == "before-release":
        pipeline.spool.release = crash

    pipeline.processor.process(EVENT)


@pytest.mark.parametrize("stage", [
    "before-publish",
    "before-commit",
    "before-release",
])
def test_durable_clip_survives_crash(tmp_path, stage):
    prepare(tmp_path)

    process = multiprocessing.get_context("spawn").Process(
        target=interrupt,
        args=(tmp_path, stage),
    )

    process.start()

    try:
        process.join(60)
        assert process.exitcode == -signal.SIGKILL
    finally:
        if process.is_alive():
            process.kill()
            process.join(10)

    pipeline = build_pipeline(tmp_path)

    reservation = pipeline.spool.get_reservation(EVENT)
    assert reservation["state"] == "SEALED"

    committed = pipeline.repository.get_result(EVENT)

    if stage == "before-release":
        assert committed["status"] == "READY"
    else:
        assert committed is None

    assert pipeline.processor.process(EVENT) == "READY"

    result = pipeline.repository.get_result(EVENT)

    assert result["status"] == "READY"
    assert result["reason"] == "COMPLETE"

    path = Path(result["path"])

    assert path.is_file()
    assert hashlib.sha256(
        path.read_bytes()
    ).hexdigest() == result["sha256"]

    if committed is not None:
        assert committed == result

    assert pipeline.spool.get_reservation(
        EVENT
    )["state"] == "RELEASED"

    assert pipeline.processor.process(
        EVENT
    ) == "ALREADY_RELEASED"

    assert pipeline.repository.get_result(EVENT) == result

    assert list(tmp_path.rglob("*.mp4")) == [path]

    for database in (
        pipeline.spool.connection,
        pipeline.repository.connection,
    ):
        with database() as conn:
            assert conn.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0] == "ok"
