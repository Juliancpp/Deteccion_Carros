"""Measure the CPU coordinator on two independent local decoders; no DVR settings."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import detector
from app.multicamera.coordinator import MultiCameraCoordinator
from app.settings import load_settings


def distribution(values):
    result = {"n": len(values)}
    for percentile, minimum in [(50, 1), (95, 20), (99, 100)]:
        if len(values) >= minimum:
            result[f"p{percentile}"] = round(float(np.percentile(values, percentile)), 3)
    return result


def run(video, fps, duration, model):
    env = {}
    for id, channel in [("A1", "1"), ("A5", "5")]:
        for k, v in dict(
            ID=id,
            NAME=id,
            CHANNEL=channel,
            ENABLED="true",
            TARGET_FPS=str(fps),
            VIDEO_PATH=str(video),
            GEOMETRY_FILE=str(ROOT / f"config/geometry/{id}.example.json"),
        ).items():
            env[f"CAMERA_{id}_{k}"] = v
    settings = load_settings(environ=env)
    co = MultiCameraCoordinator(settings.dvr, settings.cameras, detector=model)
    times = defaultdict(list)

    def instrument(obj, name, label):
        original = getattr(obj, name)

        def measured(*a, **kw):
            start = time.perf_counter()
            result = original(*a, **kw)
            times[label].append((time.perf_counter() - start) * 1000)
            return result

        setattr(obj, name, measured)

    original_detect = model.detect

    def detect(frame):
        detections = original_detect(frame)
        for key, ms in model.model.predictor.results[0].speed.items():
            times["yolo_" + key].append(ms)
        return detections

    model.detect = detect
    for ctx in co.contexts:
        instrument(ctx.tracker, "update", ctx.camera_id + "_tracking")
    for method in ["_annotate_frame", "_process_crossings"]:
        instrument(co, method, method)
    process = psutil.Process()
    observations = defaultdict(list)
    tracks = defaultdict(set)
    seen = {}
    peak = process.memory_info().rss
    start = time.monotonic()
    cpu = time.process_time()
    co.start()
    try:
        while time.monotonic() - start < duration:
            for ctx in co.contexts:
                session, sequence = seen.get(ctx.camera_id, (None, None))
                r = co.get_latest_result(ctx.camera_id, after_sequence=sequence, after_session=session)
                if r is not None:
                    seen[ctx.camera_id] = (r.session_id, r.source_sequence)
                    observations[ctx.camera_id].append(r.inference_ms)
                    tracks[ctx.camera_id].update((r.session_id, t["id"]) for t in r.tracked_vehicles)
            peak = max(peak, process.memory_info().rss)
            time.sleep(0.005)
        wall = time.monotonic() - start
        cpu = time.process_time() - cpu
        status = co.get_status()
        return dict(
            target=fps,
            wall_s=wall,
            cpu_s=cpu,
            rss_peak_mib=peak / 2**20,
            queue=status.pending_events,
            stages_ms={k: distribution(v) for k, v in times.items()},
            cameras={
                c.camera_id: dict(
                    capture_fps=c.capture_fps,
                    inference_fps=c.inference_count / wall,
                    processed_fps=len(observations[c.camera_id]) / wall,
                    skipped=c.dropped_or_skipped_frames,
                    tracks=len(tracks[c.camera_id]),
                    events=c.events_published,
                    inference_ms=distribution(observations[c.camera_id]),
                )
                for c in status.cameras
            },
        )
    finally:
        co.stop()
        model.detect = original_detect


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--video", type=Path, default=ROOT / "data/videos/test.mp4")
    p.add_argument("--seconds", type=float, default=8)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--threads", type=int)
    p.add_argument("--targets", nargs="+", type=int, default=[3, 4, 5, 6])
    p.add_argument("--size", type=int, default=detector.INFERENCE_SIZE)
    args = p.parse_args()
    detector.INFERENCE_SIZE = args.size
    if not Path(detector.MODEL_PATH).is_file() or not args.video.is_file():
        p.error("Se requieren un video y pesos locales")
    model = detector.VehicleDetector()
    model.detect(np.zeros((540, 960, 3), np.uint8))
    import torch

    if args.threads:
        torch.set_num_threads(args.threads)
    result = dict(
        threads=torch.get_num_threads(),
        size=args.size,
        video_sha256=hashlib.sha256(args.video.read_bytes()).hexdigest(),
        weights_sha256=hashlib.sha256(Path(detector.MODEL_PATH).read_bytes()).hexdigest(),
        runs=[run(args.video.resolve(), fps, args.seconds, model) for fps in args.targets],
    )
    args.output.write_text(json.dumps(result, indent=2))
