"""Verify every disposable fixture clip by decoding frames and checking presentation timestamps."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess

import cv2
import numpy as np


def inspect(row):
    camera, path = row
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "frame=best_effort_timestamp_time:format_tags",
                "-of",
                "json",
                path,
            ]
        )
    )
    pts = [float(x["best_effort_timestamp_time"]) for x in info["frames"]]
    assert pts and pts[0] == 0 and all(a < b for a, b in zip(pts, pts[1:]))
    assert re.fullmatch(r"[a-f0-9]{32}\.mp4", Path(path).name)
    assert not any(
        "/home/" in str(value) for value in info["format"].get("tags", {}).values()
    )
    cap = cv2.VideoCapture(path)
    n = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            blue, _, red = np.mean(frame[6:14, 6:14], axis=(0, 1))
            assert blue > red + 70 if camera == "A1" else red > blue + 70
            n += 1
    finally:
        cap.release()
    assert n == len(pts)
    return n


def validate(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT camera_id,clip_path FROM hotel_vehicle_events WHERE clip_status='READY'"
        ).fetchall()
    assert rows and len({p for _, p in rows}) == len(rows)
    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(inspect, rows))
    return dict(
        clips=len(rows),
        frames=sum(counts),
        frames_per_clip=dict(sorted(Counter(counts).items())),
        opaque_names=True,
        monotonic_pts=True,
        camera_marker_every_frame=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture_db", type=Path)
    print(json.dumps(validate(parser.parse_args().fixture_db), indent=2))
