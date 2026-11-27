"""Microbenchmarks with synthetic tracks, private SQLite copy and generated media."""

from contextlib import closing
from datetime import datetime, timezone
import resource
import argparse
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

import cv2
import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from benchmark_phase_d import distribution
from app.hotel.phase1_analyzer import HotelPhase1Analyzer
from app.media.clip_encoder import encode_clip
from app.runtime import atomic_write_jpeg
from app.settings import CameraSettings, CameraCorridorSettings
from app import visit_dashboard as dashboard


def profile(source, tmp, tracks=400):
    times = {}

    def measure(name, action, n):
        values = []
        cpu = time.process_time()
        for _ in range(n):
            start = time.perf_counter()
            action()
            values.append(1000 * (time.perf_counter() - start))
        times[name] = {"wall_ms": distribution(values), "cpu_s": time.process_time() - cpu}

    frame = np.zeros((360, 640, 3), np.uint8)
    now = datetime.now(timezone.utc)
    counter = [0.0]
    cam = CameraSettings(
        camera_id="A1",
        name="fixture",
        enabled=True,
        channel=1,
        target_fps=5,
        corridor=CameraCorridorSettings(True, ((0.5, 0.9), (0.5, 0.1)), 0.15, False),
    )
    analyzer = HotelPhase1Analyzer(cam, time_fn=lambda: counter[0])
    rss = []
    for i in range(tracks):
        counter[0] += 10
        analyzer.update(
            tracked_vehicles=[dict(id=i, bbox=(5, 5, 30, 30))],
            frame=frame,
            captured_at=now,
            frame_width=640,
            frame_height=360,
        )
        if (i + 1) % 100 == 0:
            rss.append(round(psutil.Process().memory_info().rss / 2**20, 2))
    times["track_churn"] = dict(
        rss_mib=rss,
        tracks=len(analyzer._tracks),
        finalized=len(analyzer.finalized_results),
        retained_frame_bytes=sum(
            r.evidence_frame.nbytes for r in analyzer.latest_results() if r.evidence_frame is not None
        ),
    )
    measure("snapshot", lambda: atomic_write_jpeg(tmp / "snapshot.jpg", frame), 100)
    frames = [dict(frame=frame, captured_at=now, sequence=i) for i in range(55)]
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    try:
        measure("clip_55_frames", lambda: encode_clip(frames, {}, str(tmp / "clip.mp4")), 3)
    except RuntimeError as exc:
        times["clip_failure"] = str(exc)
    end = resource.getrusage(resource.RUSAGE_CHILDREN)
    times["encoder_child_cpu_s"] = end.ru_utime + end.ru_stime - usage.ru_utime - usage.ru_stime
    if (tmp / "clip.mp4").exists():
        times["clip_bytes"] = (tmp / "clip.mp4").stat().st_size
    try:
        from app.multicamera.durable_queue import DurableEventQueue
    except ModuleNotFoundError as exc:
        if exc.name != "app.multicamera.durable_queue":
            raise
        times["durable_queue"] = "unavailable_in_this_revision"
    else:
        measure_queue(DurableEventQueue, tmp, now, measure, times)
    cap = cv2.VideoCapture(str(ROOT / "data/videos/test.mp4"))
    try:
        measure("decode", cap.read, 150)
    finally:
        cap.release()
    with (
        closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(tmp / "benchmark.db")) as db,
    ):
        src.backup(db)
        db.row_factory = sqlite3.Row
        from app.hotel import visits

        db.executescript(visits.SCHEMA)
        times["events"] = db.execute("SELECT count(*) FROM hotel_vehicle_events").fetchone()[0]
        measure("history_page", lambda: list(dashboard.rows(db, dashboard.Filters(), 25)), 100)
        measure("indicators", lambda: visits.indicators(db), 100)
        db.execute("CREATE TABLE perf_writes(id INTEGER PRIMARY KEY)")

        def write():
            with db:
                db.execute("INSERT INTO perf_writes DEFAULT VALUES")

        measure("sqlite_commit", write, 100)
        times["sqlite"] = dict(
            mode=db.execute("PRAGMA journal_mode").fetchone()[0],
            size=(tmp / "benchmark.db").stat().st_size,
            integrity=db.execute("PRAGMA integrity_check").fetchone()[0],
            fk=len(db.execute("PRAGMA foreign_key_check").fetchall()),
        )
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        measure("wal_commit", write, 100)
        times["wal_bytes_before_checkpoint"] = (tmp / "benchmark.db-wal").stat().st_size
        times["passive_checkpoint"] = list(db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone())
        times["integrity_after_checkpoint"] = db.execute("PRAGMA integrity_check").fetchone()[0]
    return times


def measure_queue(queue_type, tmp, now, measure, times):
    from app.multicamera.event_candidate import EventCandidate
    from app.hotel.frame_buffer import TrackFrameBuffer
    from dataclasses import replace

    raw = np.full((540, 960, 3), 128, np.uint8)
    buf = TrackFrameBuffer()
    event = EventCandidate(
        "0",
        "A1",
        "fixture",
        1,
        "INWARD",
        now,
        6,
        "car",
        2,
        0.9,
        (100, 100, 500, 400),
        (300, 400),
        960,
        540,
        raw,
    )
    for seq in range(1, 6):
        buf.add("A1", 1, raw, dict(bbox=event.bbox, source_sequence=seq), now)
    spool = queue_type(tmp / "queue", buf)
    try:
        import itertools

        ids = itertools.count()
        measure(
            "durable_publish_6_frames", lambda: spool.put_nowait(replace(event, event_id=str(next(ids)))), 25
        )
        times["queue_peak_file_bytes"] = spool.path.stat().st_size

        def deliver():
            job = spool.get(0)
            spool.finish(job.event_id)

        measure("durable_claim_ack", deliver, 25)
        times["durable_final"] = spool.stats()
    finally:
        spool.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-copy", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--tracks", default=400, type=int)
    p.add_argument("--ocr-models", type=Path)
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        result = profile(args.source_copy, Path(tmp), args.tracks)
        if args.ocr_models:
            import easyocr
            import torch
            from app.ocr import PlateReader

            torch.set_num_threads(2)
            reader = PlateReader(enabled=False)
            reader.reader = easyocr.Reader(
                ["en"],
                gpu=False,
                model_storage_directory=str(args.ocr_models),
                user_network_directory=str(Path(tmp) / "network"),
                download_enabled=False,
                verbose=False,
            )
            reader.enabled = True
            image = np.zeros((80, 180, 3), np.uint8)
            cv2.rectangle(image, (23, 45), (146, 70), (240, 240, 240), -1)
            cv2.putText(image, "TEST123", (25, 65), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
            cpu = time.process_time()
            start = time.perf_counter()
            _, metrics = reader.inspect_frame(image, "fixture")
            result["ocr_synthetic"] = dict(
                metrics, wall_s=time.perf_counter() - start, cpu_s=time.process_time() - cpu
            )
        args.output.write_text(json.dumps(result, indent=2))
