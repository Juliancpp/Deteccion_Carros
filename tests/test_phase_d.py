from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import errno
import multiprocessing
import os
from pathlib import Path
import queue
import sqlite3
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from app.database import DatabaseManager
from app.hotel.frame_buffer import TrackFrameBuffer
from app.hotel.phase1_analyzer import HotelPhase1Analyzer
from app.hotel.store import HotelStore
from app.media.clip_encoder import encode_clip
from app.media.clip_manager import ClipManager
from app.multicamera.durable_queue import DurableEventQueue
from app.multicamera.event_consumer import HotelEvidenceCapture, MultiCameraEventConsumer
from test_final_stability_audit import make_candidate
from test_hotel_phase1_logic import camera
from test_ocr_trace import reader_with
from test_multicamera_event_flow import make_coordinator, CrossingDetector


def pixels():
    return np.full((100, 100, 3), 128, np.uint8)


def crash(directory, event):
    spool = DurableEventQueue(directory, TrackFrameBuffer())
    spool.put_nowait(event)
    assert spool.get(0).event_id == event.event_id
    os._exit(43)


def test_abrupt_exit_recovery_and_duplicate_after_sqlite_commit(tmp_path):
    path = tmp_path / "queue"
    event = make_candidate(pixels())
    child = multiprocessing.get_context("fork").Process(target=crash, args=(path, event))
    child.start()
    child.join(5)
    assert child.exitcode == 43
    spool = DurableEventQueue(path, TrackFrameBuffer())
    with pytest.raises(BlockingIOError):
        DurableEventQueue(path, TrackFrameBuffer())
    event = spool.get(0)
    worker = MultiCameraEventConsumer(
        SimpleNamespace(_event_queue=spool),
        db_path=str(tmp_path / "mirror.db"),
        hotel_db_path=str(tmp_path / "hotel.db"),
        plate_reader=reader_with("TEST123", 0.7),
        evidence=HotelEvidenceCapture(str(tmp_path / "captures")),
    )
    worker.hotel_store = HotelStore(worker.hotel_db_path)
    worker.db_manager = DatabaseManager(worker._db_path)
    assert worker._process_resolved_candidate(event, None)
    spool.close()  # committed visit, no ACK
    spool = DurableEventQueue(path, TrackFrameBuffer())
    worker.coordinator._event_queue = spool
    worker._process_candidate_safely(spool.get(0), None)
    spool.put_nowait(event)
    assert spool.stats() == {"completed": 1}
    with spool.connection() as c:
        assert c.execute("SELECT payload FROM jobs").fetchone()[0] is None
    assert len(worker.hotel_store.list_events()) == len(worker.db_manager.get_events()) == 1
    assert worker.hotel_store.conn.execute("SELECT count(*) FROM visit_cases").fetchone()[0] == 1
    assert worker.hotel_store.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    worker.hotel_store.close()
    spool.close()


def test_durable_multiframe_concurrent_quota_and_retry(tmp_path):
    buf = TrackFrameBuffer()
    event = make_candidate(pixels())
    buf.add("A1", event.track_id, pixels(), dict(bbox=event.bbox, source_sequence=7), event.occurred_at)
    spool = DurableEventQueue(tmp_path / "q", buf, max_jobs=1)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(spool.put_nowait, [event] * 8))
    with pytest.raises(queue.Full):
        spool.put_nowait(replace(event, event_id="second", camera_id="A5"))
    for attempt in range(4):
        with spool.connection() as c:
            c.execute("UPDATE jobs SET ready=0")
        got = spool.get(0)
        assert got.saved_frames[0]["source_sequence"] == 7
        assert np.array_equal(got.saved_frames[0]["frame"], pixels())
        spool.finish(got.event_id, "OperationalError")
    assert spool.stats() == {"failed": 1}
    assert spool.retry_failed() == 1 and spool.get(0).event_id == event.event_id
    spool.close()


def test_io_failures_never_ack_pending_data(tmp_path, monkeypatch):
    spool = DurableEventQueue(tmp_path / "q", TrackFrameBuffer())
    event = make_candidate(pixels())
    spool.put_nowait(event)
    with closing(sqlite3.connect(spool.path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError):
            spool.put_nowait(replace(event, event_id="blocked"))
        writer.rollback()

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(np, "savez", full)
    with pytest.raises(OSError):
        spool.put_nowait(replace(event, event_id="rejected"))
    assert spool.stats() == {"pending": 1}
    assert spool.get(0).event_id == event.event_id
    spool.close()


def test_private_clip_success_failure_cleanup_and_restart(tmp_path, monkeypatch):
    event = make_candidate(pixels())
    meta = {}
    frames = [dict(captured_at=event.occurred_at, sequence=1, frame=pixels())]
    path = tmp_path / "encoded.mp4"
    encode_clip(frames, meta, str(path), width=100, height=100)
    cap = cv2.VideoCapture(str(path))
    assert cap.read()[0]
    cap.release()
    assert path.stat().st_mode & 0o077 == 0
    monkeypatch.setattr("app.media.clip_encoder._codec_options", lambda: ["-c:v", "missing_codec"])
    with pytest.raises((RuntimeError, OSError)):
        encode_clip(frames, meta, str(tmp_path / "failed.mp4"), width=100, height=100)
    assert not list(tmp_path.glob("*.tmp.mp4")) and not (tmp_path / "failed.mp4").exists()


def test_clip_recovery_and_room_endpoint(tmp_path):
    from test_canonical_visits import sample

    store = HotelStore(str(tmp_path / "hotel.db"))
    event = sample("entry", clip_status="PENDING")
    store.save_event_and_update_visit(event)
    manager = ClipManager(store.db_path, str(tmp_path / "clips"))
    manager.recover_interrupted()
    assert store.get_event("entry")["clip_status"] == "FAILED"
    path = Path(manager.clip_path("A1", event.occurred_at, "entry"))
    path.parent.mkdir(parents=True)
    encode_clip(
        [dict(frame=pixels(), captured_at=event.occurred_at, sequence=2)],
        {},
        str(path),
        width=100,
        height=100,
    )
    with store.conn as c:
        c.execute("UPDATE hotel_vehicle_events SET clip_status='PENDING'")
        c.execute(
            "INSERT INTO visit_rooms(visit_id,source_key,instant,origin) VALUES('entry','obs',?,'geometry')",
            (event.occurred_at.timestamp() + 2,),
        )
    manager.recover_interrupted()
    assert store.get_event("entry")["clip_path"] == str(path)
    assert (
        manager._post_window(
            store.conn, dict(event_id="entry", event_type="ENTRADA_NORMAL", anchor_at=event.occurred_at)
        )
        == 2
    )
    store.close()


def test_finalized_tracks_and_frame_budget(monkeypatch):
    monkeypatch.setenv("HOTEL_FINAL_TRACK_LIMIT", "3")
    monkeypatch.setenv("HOTEL_BUFFER_TRACKS", "4")
    now = [0.0]
    a = HotelPhase1Analyzer(camera(), time_fn=lambda: now[0])
    buf = TrackFrameBuffer(time_fn=lambda: now[0], ttl_seconds=20)
    for i in range(250):
        now[0] += 2
        frame = pixels()
        at = datetime.now(timezone.utc)
        v = dict(id=i, bbox=(5, 5, 45, 45))
        a.update(tracked_vehicles=[v], frame=frame, captured_at=at, frame_width=100, frame_height=100)
        buf.add("A1", i, frame, v, at)
    assert len(a._tracks) <= 4 and len(a.linker._logical_map) <= 4
    assert all(r.evidence_frame is None for r in a.latest_results())
    assert buf.stats()["tracks"] <= 4
    now[0] += 60
    buf.cleanup()
    a.cleanup()
    assert not a.finalized_results and buf.stats()["bytes"] == 0


@pytest.mark.parametrize("fps", [3, 4, 5, 6])
def test_two_camera_crossings_independent_of_overlay_and_rate(fps):
    class FixedTrajectory(CrossingDetector):
        def detect(self, frame):
            y = round(90 - min(70, 35 * frame.value / fps))
            return [dict(bbox=[45, y - 10, 55, y], confidence=0.95, **{"class": "Auto", "class_id": 2})]

    outcomes = []
    for overlay in (True, False):
        co = make_coordinator(detector=FixedTrajectory())
        co.show_passage_overlay = overlay
        for i in range(fps * 3):
            for ctx in co.contexts:
                co._process_camera(ctx, 100 + i / fps)
        results = []
        while (event := co.get_event(timeout=0)) is not None:
            results.append((event.camera_id, event.track_id, event.direction))
        outcomes.append(results)
    assert outcomes[0] == outcomes[1] == [("A1", 1, "ENTRADA"), ("A5", 1, "ENTRADA")]


def test_slow_ocr_does_not_prevent_next_durable_commit(tmp_path):
    from threading import Event
    from test_multicamera_event_flow import wait_for

    gate, release = Event(), Event()

    class SlowReader:
        def inspect_frame(self, frame, frame_id):
            gate.set()
            if not release.wait(5):
                raise TimeoutError
            return [], dict(engine_status="OK", engine_calls=1)

    buf = TrackFrameBuffer()
    spool = DurableEventQueue(tmp_path / "q", buf)
    co = make_coordinator()
    co._event_queue = spool
    w = MultiCameraEventConsumer(
        co,
        db_path=str(tmp_path / "events.db"),
        hotel_db_path=str(tmp_path / "hotel.db"),
        plate_reader=SlowReader(),
        evidence=HotelEvidenceCapture(str(tmp_path / "imgs")),
    )
    event = make_candidate(pixels())
    spool.put_nowait(event)
    w.start()
    try:
        assert gate.wait(5)
        co._publish_event(co.contexts[1], replace(event, event_id="second", camera_id="A5"))
        assert spool.stats() == dict(pending=1, processing=1)
        release.set()
        assert wait_for(lambda: spool.stats() == dict(completed=2), timeout=5)
    finally:
        release.set()
        w.stop()
        spool.close()
    with closing(sqlite3.connect(tmp_path / "hotel.db")) as c:
        assert c.execute("SELECT count(DISTINCT camera_id) FROM hotel_vehicle_events").fetchone()[0] == 2


def test_room_frame_is_private_and_atomic_on_disk_full(tmp_path, monkeypatch):
    from app import runtime

    path = tmp_path / "snapshot.jpg"
    assert runtime.atomic_write_jpeg(path, pixels())
    before = path.read_bytes()

    def full(fd):
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        runtime.atomic_write_jpeg(path, np.zeros_like(pixels()))
    assert path.read_bytes() == before and not list(tmp_path.glob("*.tmp"))
    assert path.stat().st_mode & 0o077 == 0


def test_evidence_failure_keeps_durable_pixels_until_repaired(tmp_path, monkeypatch):
    spool = DurableEventQueue(tmp_path / "q", TrackFrameBuffer())
    event = make_candidate(pixels(), bbox=(20, 20, 40, 40))
    spool.put_nowait(event)
    evidence = HotelEvidenceCapture(str(tmp_path / "images"))
    worker = MultiCameraEventConsumer(
        SimpleNamespace(_event_queue=spool),
        db_path=str(tmp_path / "mirror.db"),
        hotel_db_path=str(tmp_path / "hotel.db"),
        plate_reader=reader_with("TEST123", 0.7),
        evidence=evidence,
    )

    def full(*args):
        raise OSError(errno.ENOSPC, "no space")

    with monkeypatch.context() as m:
        m.setattr(evidence, "capture", full)
        m.setattr(evidence, "save_ocr_frame", full)
        worker._process_candidate_safely(spool.get(0), None)
    assert spool.stats() == {"pending": 1}
    with spool.connection() as c:
        c.execute("UPDATE jobs SET ready=0")
    worker._process_candidate_safely(spool.get(0), None)
    assert spool.stats() == {"completed": 1}
    row = worker.hotel_store.get_event(event.event_id)
    assert cv2.imread(row["evidence_path"]).shape[0] < event.frame_height
    assert len(worker.hotel_store.list_events()) == 1
    worker.hotel_store.close()
    spool.close()


def test_yellow_reference_can_be_hidden_without_changing_detector():
    from app.line_detector import VirtualLineDetector

    co = make_coordinator()
    ctx = co.contexts[0]
    detector = VirtualLineDetector(normalized_start=(0.2, 0.55), normalized_end=(0.8, 0.55))
    ctx.line_detector = detector
    blank = np.zeros((400, 600, 3), np.uint8)
    visible = co._annotate_frame(blank, ctx, [], 0)
    co.show_passage_overlay = False
    hidden = co._annotate_frame(blank, ctx, [], 0)
    assert tuple(visible[220, 300]) == (0, 255, 255)
    assert not hidden[220, 300].any()
    assert ctx.line_detector is detector


def test_media_retention_on_disposable_directory(tmp_path):
    from scripts.cleanup_old_media import cleanup_directory
    from datetime import date

    old = tmp_path / (date.today() - timedelta(days=16)).isoformat() / "fixture.mp4"
    fresh = tmp_path / date.today().isoformat() / "fixture.jpg"
    for file in (old, fresh):
        file.parent.mkdir()
        file.write_bytes(b"fixture")
    assert cleanup_directory(tmp_path, 15) == (1, 7)
    assert fresh.is_file() and not old.exists()
