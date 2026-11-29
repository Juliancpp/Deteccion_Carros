"""Build two labeled, composited vehicle crossings from a fixed local video frame."""

import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE_SHA = "4a4f00da283781c89fdef525eeae99ed8c72167de2b73bf4e82a9b8cfbae6378"


def build(output):
    path = ROOT / "data/videos/test.mp4"
    if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCE_SHA:
        raise ValueError("El fotograma anotado pertenece a otra versión del archivo")
    cap = cv2.VideoCapture(str(path))
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 60)
        ok, original = cap.read()
        if not ok:
            raise ValueError("No se pudo decodificar el fotograma 60")
    finally:
        cap.release()
    crop = original[246:420, 660:831]
    output.mkdir(mode=0o700, exist_ok=False)
    manifest = {}
    for camera, movement in [("A1", "INWARD"), ("A5", "OUTWARD")]:
        path = output / (camera + ".avi")
        writer = cv2.VideoWriter(
            str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (960, 540)
        )
        if not writer.isOpened():
            raise RuntimeError("No se pudo crear AVI/MJPEG")
        try:
            for i in range(360):
                progress = min(1, max(0, (i - 55) / 100))
                if camera == "A5":
                    progress = 1 - progress
                y = round(56 + progress * 265)
                frame = np.full((540, 960, 3), 80, np.uint8)
                frame[y : y + crop.shape[0], 390 : 390 + crop.shape[1]] = crop
                frame[:20, :20] = (220, 20, 20) if camera == "A1" else (20, 20, 220)
                writer.write(frame)
        finally:
            writer.release()
        manifest[camera] = dict(
            file=path.name,
            vehicle_count=1,
            crossings=1,
            movement=movement,
            plate_truth=None,
            room_truth=None,
            clip_expected=True,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
    (output / "manifest.json").write_text(
        json.dumps(
            dict(
                kind="composite",
                source_sha256=SOURCE_SHA,
                source_frame=60,
                cameras=manifest,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_output_directory", type=Path)
    build(parser.parse_args().new_output_directory)
