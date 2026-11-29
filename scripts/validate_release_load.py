"""Local two-camera runner with explicitly injected crossings and real CPU models."""

import argparse
from collections import Counter
from dataclasses import replace
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def sampled_bytes(folder):
    size = 0
    for path in folder.rglob("*"):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue  # Atomic rename or SQLite journal cleanup between listing and stat.
        if stat.S_ISREG(info.st_mode):
            size += info.st_size
    return size


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path, help="new private directory")
    p.add_argument("--seconds", type=int, default=3600)
    p.add_argument("--fps", type=int, choices=(3, 4, 5, 6), default=5)
    p.add_argument("--threads", type=int, choices=(1, 2, 4), default=2)
    p.add_argument("--period", type=int, default=60)
    p.add_argument(
        "--composites", type=Path, help="A1/A5 AVI from build_release_crossings.py"
    )
    p.add_argument("--ocr-models", type=Path, required=True)
    p.add_argument("--video", type=Path)
    p.add_argument("--mixed", action="store_true")
    args = p.parse_args()
    if args.mixed and not args.composites:
        p.error("--mixed requiere --composites")
    if args.period < 1 or args.seconds < 1:
        p.error("positive duration and period required")
    out = args.output.resolve()
    out.mkdir(mode=0o700, exist_ok=False)
    os.environ["RUNTIME_DIR"] = str(out / "runtime")
    os.environ["HOTEL_TORCH_THREADS"] = str(args.threads)
    os.environ["HOTEL_CLIP_BACKEND"] = "durable"

    os.umask(0o077)
    import cv2
    import easyocr
    import psutil
    import torch
    import run_hotel_mvp as runner
    from app import config
    from app.hotel import visits
    from app.multicamera.event_candidate import EventCandidate
    from app.settings import load_settings
    from benchmark_phase_d import distribution

    video = (
        args.video.resolve(strict=True)
        if args.video
        else ROOT / "data/videos/test.mp4"
    )
    assert video.is_file() and Path(config.MODEL_PATH).is_file()
    config.BASE_DIR = str(out)
    config.DATABASE_PATH = str(out / "events.db")
    config.HOTEL_DATABASE_PATH = str(out / "hotel.db")
    config.CAPTURE_DIR = str(out / "captures")
    settings = {}
    for cam in ["A1", "A5"]:
        for key, value in dict(
            ID=cam,
            NAME=cam,
            CHANNEL=cam[1:],
            ENABLED="true",
            VIDEO_PATH=str(video),
            TARGET_FPS=str(args.fps),
            GEOMETRY_FILE=str(ROOT / f"config/geometry/{cam}.json"),
        ).items():
            settings[f"CAMERA_{cam}_{key}"] = value
    if args.composites:
        if not 23 <= args.seconds <= 34:
            p.error(
                "Los videos anotados requieren entre 23 y 34 segundos, sin rebobinado"
            )
        for cam in ("A1", "A5"):
            path = (args.composites / (cam + ".avi")).resolve(strict=True)
            settings.update(
                {
                    f"CAMERA_{cam}_VIDEO_PATH": str(path),
                    f"CAMERA_{cam}_GEOMETRY_FILE": "",
                    f"CAMERA_{cam}_LINE_START_Y": "0.5",
                    f"CAMERA_{cam}_LINE_END_Y": "0.5",
                    f"CAMERA_{cam}_CORRIDOR_ENABLED": "false",
                }
            )
    runner.load_settings = lambda **_: load_settings(environ=settings)
    reader = runner.PlateReader(enabled=False)
    reader.reader = easyocr.Reader(
        ["en"],
        gpu=False,
        model_storage_directory=str(args.ocr_models.resolve()),
        user_network_directory=str(out / "network"),
        download_enabled=False,
        verbose=False,
    )
    reader.enabled = True
    runner.PlateReader = lambda: reader
    torch.set_num_threads(args.threads)
    process = psutil.Process()
    counts = Counter()
    expected = {}
    observed_natural = []
    optical_events = {}
    scheduler_timings = {
        "A1": [],
        "A5": [],
    }

    lifecycle_timings = {
        "A1": [],
        "A5": [],
    }

    effective_threads = set()
    inference = {"A1": [], "A5": []}
    next_event = {}
    pending = {}
    pending_rooms = {}
    room_confirmed = set()
    samples = []
    from fastapi.testclient import TestClient
    from app import administration

    (out / "web").symlink_to(ROOT / "web", target_is_directory=True)
    from app.api import app

    client = TestClient(app)
    client.__enter__()
    password = uuid.uuid4().hex
    administration.create_user("release-fixture", password, "operator")
    login = client.post(
        "/api/auth/login", json=dict(username="release-fixture", password=password)
    )
    login.raise_for_status()
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    start = time.monotonic()
    latencies = []
    last_cpu = time.process_time()
    last_sample = start

    class Replay(runner.MultiCameraCoordinator):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.detector.model.add_callback(
                "on_predict_end",
                lambda _: effective_threads.add(torch.get_num_threads()),
            )

        def _process_camera(self, context, now):
            started = time.perf_counter()

            result = super()._process_camera(context, now)

            if result:
                scheduler_timings[context.camera_id].append(
                    (time.perf_counter() - started) * 1000
                )

            return result

        def _advance_clip_lifecycle(self, context, captured_at, *, force=False):
            started = time.perf_counter()

            try:
                return super()._advance_clip_lifecycle(context, captured_at, force=force)
            finally:
                lifecycle_timings[context.camera_id].append(
                    (time.perf_counter() - started) * 1000
                )

        def _publish_event(self, context, event):
            if args.composites:
                optical_events[event.event_id] = (
                    event.camera_id,
                    {"ENTRADA": "INWARD",
                     "SALIDA": "OUTWARD"}.get(
                        event.direction, event.direction
                    ),
                )
                return super()._publish_event(context, event)

            observed_natural.append({
                "event_id": event.event_id,
                "camera": event.camera_id,
                "direction": event.direction,
                "track_id": event.track_id,
                "occurred_at": event.occurred_at.isoformat(),
            })

        def _submit_clip_frame(self, context, latest, frame):
            if not args.composites:
                frame = frame.copy()
                color = (
                    (220, 20, 20)
                    if context.camera_id == "A1"
                    else (20, 20, 220)
                )
                frame[:32, :32] = color

            return super()._submit_clip_frame(
                context, latest, frame
            )

        def start_clip_sampling(self, fps=5):
            if not args.composites:
                writer = self._clip_writer
                original_submit = writer.submit

                def marked_submit(
                    camera_id,
                    session_id,
                    sequence,
                    captured_at,
                    frame,
                ):
                    pixels = frame.copy()

                    pixels[:32, :32] = (
                        (220, 20, 20)
                        if camera_id == "A1"
                        else (20, 20, 220)
                    )

                    return original_submit(
                        camera_id,
                        session_id,
                        sequence,
                        captured_at,
                        pixels,
                    )

                writer.submit = marked_submit

            super().start_clip_sampling(fps=fps)

        def get_latest_result(self, camera_id, *a, **kw):
            result = super().get_latest_result(camera_id, *a, **kw)
            if result is None:
                return None
            if args.composites and not args.mixed:
                inference[camera_id].append(result.inference_ms)
                return result
            # Each buffered video frame and its injected crop carry the same camera marker.
            pixels = result.raw_frame.copy()
            color = (220, 20, 20) if camera_id == "A1" else (20, 20, 220)
            pixels[:120, :240] = 0
            pixels[:20, :20] = color
            cv2.rectangle(pixels, (40, 65), (187, 100), (235, 235, 235), -1)
            cv2.putText(
                pixels,
                "TEST123",
                (43, 92),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.85,
                (0, 0, 0),
                2,
            )
            result = replace(result, raw_frame=pixels)
            now = time.monotonic()
            inference[camera_id].append(result.inference_ms)
            for key, room in list(pending_rooms.items()):
                cam, session, track, anchor = room

                if cam != camera_id:
                    continue

                if session != result.session_id:
                    counts["room_session_interrupted"] += 1
                    pending_rooms.pop(key)
                    continue

                if (result.captured_at - anchor).total_seconds() >= 5:
                    confirmed = self._clip_lifecycle.on_room_entry(
                        cam, session, track, result.captured_at
                    )

                    if confirmed == key:
                        room_confirmed.add(key)
                    else:
                        counts["room_confirmation_errors"] += 1

                    pending_rooms.pop(key)

            first_due = 12 if not args.mixed else 6
            cutoff = args.seconds - (25 if not args.mixed else 15)
            due = next_event.setdefault(camera_id, start + first_due)
            if now >= due and now - start < cutoff:
                next_event[camera_id] = due + args.period
                # Recurring upstream event fixture. The video itself has no annotated crossing.
                key = uuid.uuid5(
                    uuid.NAMESPACE_URL, f"qa/{camera_id}/{len(expected)}"
                ).hex
                event = EventCandidate(
                    key,
                    camera_id,
                    camera_id,
                    100000 + sum(counts.values()),
                    "INWARD" if camera_id == "A1" else "OUTWARD",
                    result.captured_at,
                    result.source_sequence,
                    "car",
                    2,
                    0.95,
                    (1, 1, 238, 118),
                    (120, 60),
                    pixels.shape[1],
                    pixels.shape[0],
                    pixels,
                    session_id=result.session_id,
                )
                expected[key] = camera_id
                try:
                    if not self._reserve_clip(event):
                        counts["reservation_errors"] += 1

                    self._event_queue.put_nowait(event)
                    pending[key] = now
                    counts["admitted"] += 1

                    if camera_id == "A1":
                        pending_rooms[key] = (
                            camera_id,
                            event.session_id,
                            event.track_id,
                            event.captured_at,
                        )
                except Exception as exc:
                    counts["rejected_" + type(exc).__name__] += 1
            return result

    runner.MultiCameraCoordinator = Replay
    write_status = runner._write_status_json

    def sample(path, coord, analyzers, worker, clips, started, wall):
        nonlocal last_sample, last_cpu
        write_status(path, coord, analyzers, worker, clips, started, wall)
        now = time.monotonic()
        runtime = json.loads(Path(path).read_text())
        tic = time.perf_counter()
        for url in (
            "/",
            "/api/hotel/visit-cases/indicators",
            "/api/hotel/visit-cases?page_size=1",
        ):
            client.get(url).raise_for_status()
        export = client.post("/api/hotel/reports/visits", json={})
        export.raise_for_status()
        rows = int(export.headers["X-Visit-Count"])
        dashboard_ms = (time.perf_counter() - tic) * 1000
        try:
            for key in coord._event_queue.completed_ids():
                pending.pop(key, None)
        except sqlite3.OperationalError as exc:
            if not coord._event_queue._is_transient_lock(exc):
                raise

            counts["monitoring_lock_errors"] += 1
            print(
                "[BENCHMARK] durable_queue_monitoring_lock: "
                f"{exc}",
                file=sys.stderr,
                flush=True,
            )
        cpu = time.process_time()
        row = dict(
            elapsed=round(now - start, 2),
            rss_mib=round(process.memory_info().rss / 2**20, 2),
            cpu_pct=round(100 * (cpu - last_cpu) / max(0.001, now - last_sample), 1),
            queue=runtime["durable_queue"],
            oldest_s=None
            if args.composites
            else round(max((now - v for v in pending.values()), default=0), 2),
            frames=runtime["frame_buffer"],
            export_rows=rows,
            dashboard_excel_ms=round(dashboard_ms, 2),
            clip_pending=runtime["clip_jobs_pending"],
            clip_metrics=runtime.get("clip_metrics", {}),
            ocr=runtime["ocr_session_counts"],
            fps={c: v["inference_fps"] for c, v in runtime["cameras"].items()},
            disk_bytes=sampled_bytes(out),
        )
        samples.append(row)
        with (out / "samples.jsonl").open("a") as f:
            print(json.dumps(row), file=f)
        latencies.append(dashboard_ms)
        last_sample, last_cpu = now, cpu

    runner._write_status_json = sample
    sys.argv = [
        "runner",
        "--duration",
        str(args.seconds),
        "--status-interval",
        "5",
        "--enable-clips",
        "--latest-snapshots",
        "--status-file",
        str(out / "status.json"),
        "--excel-output",
        str(out / "final.xlsx"),
    ]
    try:
        code = runner.main()
    finally:
        client.__exit__(None, None, None)
    if counts.get("monitoring_lock_errors", 0):
        code = code or 1

    elapsed = time.monotonic() - start
    with closing(sqlite3.connect(config.HOTEL_DATABASE_PATH)) as db:
        records = db.execute(
            "SELECT event_id,clip_status FROM hotel_vehicle_events"
        ).fetchall()
        saved = {r[0] for r in records}
        db.row_factory = sqlite3.Row
        indicators = visits.indicators(db)
        from app.media.clip_repository import ClipRepository
        from app.media.clip_verify import verify_clip

        clips_checked = 0
        clips_verified = 0
        evidence_errors = []
        evidence_paths = set()

        for row in db.execute("""
            SELECT e.event_id, e.camera_id,
                   e.clip_status, e.clip_path,
                   r.status AS result_status,
                   r.sha256, r.coverage_json,
                   r.video_json, r.reason
            FROM hotel_vehicle_events e
            LEFT JOIN hotel_clip_results r
                ON r.event_id=e.event_id
        """):
            key = row["event_id"]

            try:
                assert row["clip_status"] == row["result_status"]
                assert row["clip_status"] in {"READY", "PARTIAL"}

                path = Path(row["clip_path"]).resolve(strict=True)
                assert path.is_relative_to(out / "data" / "clips")
                assert path not in evidence_paths
                evidence_paths.add(path)

                assert ClipRepository.file_hash(path) == row["sha256"]

                coverage = json.loads(row["coverage_json"])
                video_info = json.loads(row["video_json"])

                verify_clip(
                    path,
                    expected_frames=coverage["expected_frames"],
                    fps=5,
                    width=960,
                    height=540,
                )

                assert video_info["real_frames"] == coverage["occupied_slots"]

                if row["clip_status"] == "READY":
                    assert coverage["coverage_ratio"] >= 0.90
                    assert row["reason"] == "COMPLETE"

                if args.composites:
                    if key in expected:
                        assert row["clip_status"] == "READY"
                    elif row["camera_id"] == "A5":
                        assert row["clip_status"] == "READY"
                    else:
                        assert row["clip_status"] == "PARTIAL"
                        assert row["reason"] == "PROCESS_INTERRUPTED"

                clips_verified += 1

                cap = cv2.VideoCapture(str(path))
                matched = 0
                opposite = 0

                try:
                    while True:
                        ok, frame = cap.read()
                        if not ok:
                            break

                        b, _, r = frame[6:14, 6:14].mean(axis=(0, 1))

                        correct = (
                            b > r + 70
                            if row["camera_id"] == "A1"
                            else r > b + 70
                        )

                        wrong = (
                            r > b + 70
                            if row["camera_id"] == "A1"
                            else b > r + 70
                        )

                        matched += int(correct)
                        opposite += int(wrong)
                finally:
                    cap.release()

                assert matched > 0 and opposite == 0
                clips_checked += 1

            except Exception as exc:
                evidence_errors.append({
                    "event_id": key,
                    "error": repr(exc),
                })

        directions = sorted(
            [r[0], r[1]]
            for r in db.execute("SELECT camera_id,movement FROM hotel_vehicle_events")
        )
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    result = dict(
        seconds=args.seconds,
        wall_s=elapsed,
        fps=args.fps,
        threads=args.threads,
        expected=len(expected),
        counts=dict(counts),
        persisted=len(expected.keys() & saved),
        extra=len(saved - expected.keys()),
        duplicates=len(records) - len(saved),
        clips=dict(Counter(r[1] for r in records)),
        directions=directions,
        indicators=indicators,
        clips_matching_camera=clips_checked,
        clips_verified=clips_verified,
        evidence_errors=evidence_errors,
        rooms_confirmed=len(room_confirmed),
        kind="injected_continuous",
        natural_crossings_observed=observed_natural,
        storage_samples=[
            x["clip_metrics"].get("storage", {})
            for x in samples
        ],
        integrity=integrity,
        code=code,
        samples=len(samples),
        rss_range_mib=[
            min(x["rss_mib"] for x in samples),
            max(x["rss_mib"] for x in samples),
        ],
        inference_ms={c: distribution(v) for c, v in inference.items()},
        processed_fps={
            c: round(len(v) / args.seconds, 2) for c, v in inference.items()
        },
        dashboard_excel_ms=distribution(latencies),
        effective_threads=sorted(effective_threads),
        temp_files=sum(
            1 for p in out.rglob("*")
            if p.is_file() and (
                ".tmp" in p.name
                or p.name.startswith(".publishing-")
            )
        ),
    )
    if args.composites:
        all_expected = set(optical_events) | set(expected)

        result.update(
            expected=2 + (2 if args.mixed else 0),
            persisted=len(saved & all_expected),
            extra=len(saved - all_expected),
            kind="mixed" if args.mixed else "composite",
            optical_events=optical_events,
            optical_persisted=len(saved & set(optical_events)),
            injected_persisted=len(saved & set(expected)),
        )

        expected_directions = sorted(
            [["A1", "INWARD"], ["A5", "OUTWARD"]]
            * (2 if args.mixed else 1)
        )
    else:
        expected_directions = [
            ["A1", "INWARD"] if cam == "A1" else ["A5", "OUTWARD"]
            for cam in sorted(expected.values())
        ]
    errors = []
    if directions != expected_directions:
        errors.append("direction")
    if elapsed < args.seconds:
        errors.append("duration")
    if code or integrity != "ok" or effective_threads != {args.threads}:
        errors.append("runtime")
    if (
        not result["expected"]
        or result["persisted"] != result["expected"]
        or result["extra"]
        or result["duplicates"]
    ):
        errors.append("event_identity")
    if (
        clips_verified != result["expected"]
        or evidence_errors
        or result["temp_files"]
    ):
        errors.append("clip_evidence")

    if clips_checked != result["expected"]:
        errors.append("camera_identity")

    if args.composites:
        if sorted(optical_events.values()) != [
            ("A1", "INWARD"), ("A5", "OUTWARD")
        ]:
            errors.append("optical_identity")

        if set(optical_events) & set(expected):
            errors.append("event_id_collision")

        if args.mixed:
            if Counter(expected.values()) != {"A1": 1, "A5": 1}:
                errors.append("mixed_schedule")

            if counts["admitted"] != 2:
                errors.append("mixed_admission")

            if len(room_confirmed) != 1:
                errors.append("mixed_room_confirmation")

            if any(v for k, v in counts.items() if k != "admitted"):
                errors.append("mixed_injection_errors")

    if not args.composites:

        if result["clips"].get("READY", 0) != result["expected"]:
            errors.append("incomplete_clips")

        if len(room_confirmed) != list(expected.values()).count("A1"):
            errors.append("room_confirmation")

        if counts["admitted"] != len(expected):
            errors.append("admission")

        if any(
            value for key, value in counts.items()
            if key != "admitted"
        ):
            errors.append("injection_errors")

    if not samples:
        errors.append("missing_metrics")

    final_sample = None

    try:
        final_status = json.loads(
            (out / "status.json").read_text()
        )

        if (
            final_status.get("shutdown_clean") is not True
            or final_status.get("shutdown_state") != "STOPPED"
            or final_status.get("running") is not False
            or final_status.get("clip_jobs_pending") != 0
            or not final_status.get("clip_metrics")
        ):
            errors.append("final_shutdown_status")

        else:
            final_sample = {
                "clip_pending": final_status["clip_jobs_pending"],
                "clip_metrics": final_status["clip_metrics"],
            }

            final_writer = final_sample["clip_metrics"].get(
                "writer", {}
            )

            final_worker = final_sample["clip_metrics"].get(
                "worker", {}
            )

            if (
                final_writer.get("running") is not False
                or final_writer.get("pending") != 0
                or final_writer.get("pending_bytes") != 0
                or final_writer.get("inflight_total") != 0
                or final_worker.get("alive") is not False
            ):
                errors.append("final_active_components")

            required_counters = {
                "accepted", "finished", "written",
                "duplicates", "errors", "dropped",
            }

            if (
                not required_counters.issubset(final_writer)
                or final_writer.get("accepted") != final_writer.get("finished")
                or final_writer.get("errors") != 0
                or final_writer.get("dropped") != 0
            ):
                errors.append("final_writer_accounting")

    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        errors.append("missing_final_metrics")

    result["final_clip_sample"] = final_sample

    validation_samples = list(samples)

    if final_sample is not None:
        validation_samples.append(final_sample)

    for sample in validation_samples:
        metrics = sample["clip_metrics"]
        writer = metrics.get("writer", {})
        storage = metrics.get("storage", {})
        worker = metrics.get("worker", {})
        telemetry = metrics.get("telemetry", {})

        required_metrics = {"pending", "worker", "storage"}

        if (
            not required_metrics.issubset(telemetry)
            or sample["clip_pending"] < 0
            or any(
                item.get("stale", True)
                or item.get("total_errors", -1) != 0
                or item.get("consecutive_errors", -1) != 0
                or item.get("age_seconds") is None
                for item in telemetry.values()
            )
        ):
            errors.append("clip_telemetry")
            break

        if (
            not writer or not storage or not worker
            or writer.get("errors", 0)
            or writer.get("dropped", 0)
            or storage.get("errors", 0)
            or storage.get("low_disk", False)
            or worker.get("errors", 0)
            or worker.get("scan_errors", 0)
            or storage.get("bytes", 0) > storage.get("max_bytes", 0)
        ):
            errors.append("clip_runtime_metrics")
            break
    if any(
        value < args.fps * 0.96
        for value in result["processed_fps"].values()
    ):
        errors.append("inference_fps")

    def timing_summary(values):
        if not values:
            return {"n": 0}

        ordered = sorted(values)

        return {
            "n": len(ordered),
            "mean": round(sum(ordered) / len(ordered), 3),
            "p50": round(ordered[len(ordered) // 2], 3),
            "p95": round(ordered[int((len(ordered)-1)*0.95)], 3),
            "p99": round(ordered[int((len(ordered)-1)*0.99)], 3),
            "max": round(ordered[-1], 3),
            "over_100ms": sum(v > 100 for v in ordered),
        }

    result["scheduler_total_ms"] = {
        camera: timing_summary(values)
        for camera, values in scheduler_timings.items()
    }

    result["lifecycle_ms"] = {
        camera: timing_summary(values)
        for camera, values in lifecycle_timings.items()
    }

    if not args.composites:
        scheduled_per_camera = len(
            range(12, args.seconds - 25, args.period)
        )

        scheduled_total = scheduled_per_camera * 2

        result["scheduled_expected"] = scheduled_total

        result["scheduled_per_camera"] = {
            "A1": scheduled_per_camera,
            "A5": scheduled_per_camera,
        }

        result["injection_missing"] = max(
            0, scheduled_total - len(expected)
        )

        for camera in ("A1", "A5"):
            generated = sum(
                value == camera
                for value in expected.values()
            )

            if generated != scheduled_per_camera:
                errors.append(
                    "injection_schedule_" + camera
                )

    result["validation_errors"] = errors
    (out / "result.json").write_text(json.dumps(result, indent=2))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
