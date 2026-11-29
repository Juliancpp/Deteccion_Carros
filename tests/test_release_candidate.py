"""Isolated release acceptance with real SQLite, subprocess death and browser."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import multiprocessing
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from openpyxl import load_workbook
import pytest

from app import config
from app.database import DatabaseManager
from app.hotel.frame_buffer import TrackFrameBuffer
from app.hotel.geometry import GeometryEvent
from app.hotel.store import HotelStore
from app.media.clip_buffer import CameraClipBuffer
from app.media.clip_manager import ClipManager
from app.multicamera.durable_queue import DurableEventQueue
from app.multicamera.event_consumer import (
    HotelEvidenceCapture,
    MultiCameraEventConsumer,
)
from scripts import calibrate_passage_corridors, calibrate_virtual_lines
from test_canonical_visits import sample
from test_dashboard_regression import browser_page, browser_login, runtime_fixture
from test_final_stability_audit import make_candidate
from test_manual_administration import client, login
from test_ocr_trace import reader_with


def worker(path, spool):
    consumer = MultiCameraEventConsumer(
        SimpleNamespace(_event_queue=spool),
        db_path=str(path / "events.db"),
        hotel_db_path=str(path / "hotel.db"),
        evidence=HotelEvidenceCapture(str(path / "captures")),
        plate_reader=reader_with("QA12", 0.15),
    )
    consumer.hotel_store = HotelStore(consumer.hotel_db_path)
    consumer.db_manager = DatabaseManager(consumer._db_path)
    return consumer


def interrupt_event(path, stage):
    event = make_candidate(np.ones((100, 100, 3), np.uint8))
    spool = DurableEventQueue(path / "queue", TrackFrameBuffer())
    if stage == "before-admission":
        connection = spool.connection

        @contextmanager
        def before_commit():
            with connection() as c:
                yield c
                if c.in_transaction:
                    os._exit(72)

        spool.connection = before_commit
    spool.put_nowait(event)
    if stage == "after-admission":
        os._exit(72)
    consumer = worker(path, spool)
    if stage == "during-ocr":
        consumer.plate_reader.inspect_frame = lambda *_: os._exit(72)
    if stage == "during-persistence":

        def interrupt(sql):
            if sql.lstrip().upper().startswith("INSERT INTO VISIT_CASES"):
                os._exit(72)

        consumer.hotel_store.conn.set_trace_callback(interrupt)
    consumer._process_resolved_candidate(spool.get(0), None)
    if stage == "before-ack":
        os._exit(72)


@pytest.mark.parametrize(
    "stage",
    [
        "before-admission",
        "after-admission",
        "during-ocr",
        "during-persistence",
        "before-ack",
    ],
)
def test_release_crash_boundaries(tmp_path, stage):
    process = multiprocessing.get_context("fork").Process(
        target=interrupt_event, args=(tmp_path, stage)
    )
    process.start()
    process.join(15)
    assert process.exitcode == 72
    spool = DurableEventQueue(tmp_path / "queue", TrackFrameBuffer())
    try:
        with spool.connection() as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        if stage == "before-admission":
            assert spool.stats() == {}
            return
        assert spool.stats() == {"pending": 1}
        consumer = worker(tmp_path, spool)
        consumer._process_candidate_safely(spool.get(0), None)
        assert spool.stats() == {"completed": 1}
        assert (
            len(consumer.hotel_store.list_events())
            == len(consumer.db_manager.get_events())
            == 1
        )
        assert (
            consumer.hotel_store.conn.execute(
                "select count(*) from visit_cases"
            ).fetchone()[0]
            == 1
        )
        assert not consumer.hotel_store.conn.execute(
            "pragma foreign_key_check"
        ).fetchall()
        consumer.hotel_store.close()
    finally:
        spool.close()


def interrupt_clip(path, point):
    from app.media import clip_encoder

    store = HotelStore(str(path / "hotel.db"))
    e = sample("interrupted", clip_status="PENDING")
    store.save_event_and_update_visit(e)
    manager = ClipManager(
        store.db_path, str(path / "clips"), width=100, height=100, post_seconds=0
    )
    manager.add_frame("A1", e.occurred_at, 1, np.ones((100, 100, 3), np.uint8), "test")
    if point == "before-rename":
        clip_encoder.os.replace = lambda *_: os._exit(73)
    else:
        manager._update_db_success_conn = lambda *_: os._exit(73)
    manager.request_clip(
        e.event_id, "A1", e.occurred_at, e.event_type, None, None, 1, "test"
    )
    manager._stop_event.set()
    manager._worker_loop()


@pytest.mark.parametrize(
    "stage,status", [("before-rename", "FAILED"), ("after-rename", "READY")]
)
def test_release_clip_publication_crash(tmp_path, stage, status):
    process = multiprocessing.get_context("fork").Process(
        target=interrupt_clip, args=(tmp_path, stage)
    )
    process.start()
    process.join(15)
    assert process.exitcode == 73
    manager = ClipManager(str(tmp_path / "hotel.db"), str(tmp_path / "clips"))
    manager.recover_interrupted()
    store = HotelStore(manager.db_path)
    try:
        assert store.get_event("interrupted")["clip_status"] == status
        assert len(list(tmp_path.rglob("*.mp4"))) == int(status == "READY")
    finally:
        store.close()


def test_unreadable_published_video_needs_review(tmp_path):
    store = HotelStore(str(tmp_path / "hotel.db"))
    e = sample("broken", clip_status="PENDING")
    store.save_event_and_update_visit(e)
    manager = ClipManager(store.db_path, str(tmp_path / "clips"))
    path = Path(manager.clip_path(e.camera_id, e.occurred_at, e.event_id))
    path.parent.mkdir(parents=True)
    path.write_bytes(b"incomplete")
    manager.recover_interrupted()
    assert store.get_event(e.event_id)["clip_status"] == "FAILED"
    store.close()


def test_clip_frames_are_scoped_to_capture_session(monkeypatch):
    t = datetime.now(timezone.utc)
    clock = iter([100.0, 101.0])
    monkeypatch.setattr("app.media.clip_buffer.time.monotonic", lambda: next(clock))
    buf = CameraClipBuffer()
    for camera_session in ["before", "after"]:
        assert buf.add_frame(t, 1, np.ones((40, 40, 3), np.uint8), camera_session)
    frames = buf.get_frames_in_range(t, 2, 2, "before")
    assert [f["session_id"] for f in frames] == ["before"]
    assert not buf.get_frames_in_range(t, 2, 2, "absent")


@pytest.mark.parametrize(
    "calibrator", [calibrate_passage_corridors, calibrate_virtual_lines]
)
def test_private_calibration_backup(tmp_path, calibrator):
    src = tmp_path / ".env"
    content = b"CAMERA_A1_ENABLED=true\n"
    src.write_bytes(content)
    src.chmod(0o644)
    calibrator._update_env_file(src, {"CAMERA_A1_ENABLED": "false"})
    (backup,) = tmp_path.glob(".env.backup*")
    assert backup.read_bytes() == content and backup.stat().st_mode & 0o077 == 0
    assert src.read_bytes() != content and src.stat().st_mode & 0o077 == 0


def test_visit_from_line_replay_to_dashboard_and_excel(
    browser_page, client, tmp_path, monkeypatch
):
    # Simulated crossing and engine hypotheses, real C1 processing, media, C2, HTTP, JS and XLSX.
    from playwright.sync_api import expect

    page, base = browser_page
    login(client)
    monkeypatch.setattr(config, "CAPTURE_DIR", str(tmp_path / "captures"))
    spool = DurableEventQueue(tmp_path / "queue", TrackFrameBuffer())
    consumer = worker(tmp_path, spool)
    entry = replace(
        make_candidate(np.full((100, 100, 3), 90, np.uint8), event_id="release-entry"),
        captured_at=datetime.fromisoformat("2026-09-15T15:00:00+00:00"),
        occurred_at=datetime.fromisoformat("2026-09-15T15:00:00+00:00"),
        direction="ENTRADA",
        session_id="run-a",
    )
    exit_at = entry.occurred_at + timedelta(minutes=2)
    departure = replace(
        entry,
        event_id="release-exit",
        direction="SALIDA",
        source_sequence=9,
        captured_at=exit_at,
        occurred_at=exit_at,
    )
    try:
        for event in (entry, departure):
            spool.put_nowait(event)
            spool.put_nowait(event)
            consumer._process_candidate_safely(spool.get(0), None)
            if event is entry:
                consumer.hotel_store.save_geometry_events(
                    [
                        GeometryEvent(
                            "run-a",
                            "A1",
                            entry.track_id,
                            5,
                            entry.occurred_at + timedelta(seconds=5),
                            "hab-3",
                            "ROOM_ENTRY",
                        )
                    ]
                )
        assert spool.stats() == {"completed": 2}
        detail = client.get("/api/hotel/visit-cases/release-entry").json()
        assert detail["state"] == "COMPLETADA" and detail["room_number"] == 3
        assert [e["event_id"] for e in detail["events"]] == [
            entry.event_id,
            departure.event_id,
        ]
        assert all(
            e["plate_status"] == "PARCIAL"
            and client.get(e["evidence_url"]).content.startswith(b"\xff\xd8")
            for e in detail["events"]
        )
        filters = dict(category="visits_completed", month="2026-09")
        report = client.post("/api/hotel/reports/visits", json=filters)
        wb = load_workbook(BytesIO(report.content), read_only=True)
        try:
            assert [r[0] for r in list(wb.active.values)[1:]] == [entry.event_id]
        finally:
            wb.close()
        browser_login(page, base)
        page.locator('[data-category="visits_completed"]').click()
        expect(page.locator('[data-detail="release-entry"]')).to_be_visible()
        page.locator('[data-detail="release-entry"]').click()
        expect(page.locator("#correctionModal")).to_contain_text("Completada")
    finally:
        spool.close()
        consumer.hotel_store.close()


def test_restore_stopped_installation_with_pending_work_and_corrected_visit(
    tmp_path, monkeypatch
):
    """Retain the superseded directory and restore to the original absolute paths."""
    import shutil
    import sqlite3
    from contextlib import closing
    import cv2

    live = tmp_path / "installation"
    live.mkdir(mode=0o700)
    evidence = live / "captures"
    evidence.mkdir()
    media = evidence / "fixture.jpg"
    assert cv2.imwrite(str(media), np.full((64, 64, 3), 190, np.uint8))
    conf = live / ".env"
    conf.touch(mode=0o600)
    conf.write_text("CAMERA_A1_ENABLED=true\n")
    store = HotelStore(str(live / "hotel.db"))
    entry = sample("restorable", evidence_path=str(media))
    store.save_event_and_update_visit(entry)
    import secrets
    from app import administration

    monkeypatch.setattr(config, "HOTEL_DATABASE_PATH", store.db_path)
    administration.migrate()
    password = secrets.token_urlsafe()
    administration.create_user("qa", password, "operator")
    administration.correct_plate(
        entry.event_id, "TST0123", administration.authenticate("qa", password)
    )
    with store.conn as db:
        from app.hotel import visits

        visits.change_room(db, entry.event_id, 5, "fixture")
    store.close()
    queue = DurableEventQueue(live / "queue", TrackFrameBuffer())
    frame = np.ones((100, 100, 3), np.uint8)
    event = make_candidate(frame)
    queue.put_nowait(event)
    queue.close()
    mirror = DatabaseManager(str(live / "events.db"))
    mirror.save_event(
        dict(source_event_id=entry.event_id, type="INWARD", camera="A1", vehicle_id=1)
    )
    paths = ["hotel.db", "events.db", "queue/crossings.db"]
    backup = tmp_path / "backup"
    backup.mkdir(mode=0o700)
    for name in paths:
        target = backup / name
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        target.touch(mode=0o600)
        with (
            closing(
                sqlite3.connect((live / name).as_uri() + "?mode=ro", uri=True)
            ) as src,
            closing(sqlite3.connect(target)) as dst,
        ):
            src.backup(dst)
            assert dst.execute("pragma integrity_check").fetchone() == ("ok",)
    shutil.copytree(evidence, backup / "captures")
    shutil.copy2(conf, backup / ".env")
    live.rename(tmp_path / "retained-candidate")
    shutil.copytree(backup, live)
    restored = HotelStore(str(live / "hotel.db"))
    try:
        row = visits.case(restored.conn, entry.event_id)
        assert row["plate_manual"] == "TST0123"
        assert row["room_number"] == 5 and cv2.imread(
            restored.get_event(entry.event_id)["evidence_path"]
        ).shape == (64, 64, 3)
        assert len(DatabaseManager(str(live / "events.db")).get_events()) == 1
        assert (
            conf.stat().st_mode & 0o077 == 0
            and conf.read_bytes() == (backup / ".env").read_bytes()
        )
        queue = DurableEventQueue(live / "queue", TrackFrameBuffer())
        try:
            assert np.array_equal(queue.get(0).frame, frame)
            queue.finish(event.event_id)
            assert queue.stats() == {"completed": 1}
        finally:
            queue.close()
    finally:
        restored.close()
