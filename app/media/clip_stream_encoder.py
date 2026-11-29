"""Codificación incremental de evidencia con memoria acotada."""

import os
import math
import select
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np

from app.media.clip_encoder import (
    _codec_options,
    _draw_clip_overlay,
)


def encode_stream(
    frames,
    metadata,
    output_path,
    expected_frames,
    fps=5,
    width=960,
    height=540,
    crf=28,
    timeout=180,
    max_frames=600,
):
    if not 0 < expected_frames <= max_frames:
        raise ValueError("Cantidad de frames inválida")

    if not math.isfinite(fps) or not 0 < fps <= 30:
        raise ValueError("FPS inválidos")

    if (
        width <= 0 or height <= 0
        or width % 2 or height % 2
    ):
        raise ValueError("Dimensiones inválidas")

    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout inválido")

    target = Path(output_path).absolute()

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-f", "rawvideo",
        "-pix_fmt", "bgr24",
        "-s", f"{width}x{height}",
        "-r", str(fps),
        "-i", "-",
        "-an",
        *_codec_options(),
        "-crf", str(crf),
        "-threads", "2",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(target),
    ]

    count = 0
    real_count = 0
    deadline = time.monotonic() + timeout

    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as proc:
        try:
            pipe = proc.stdin.fileno()
            os.set_blocking(pipe, False)

            for item in frames:
                if count >= expected_frames:
                    raise ValueError("Demasiados frames")

                frame = item["frame"]

                if (
                    not isinstance(frame, np.ndarray)
                    or frame.dtype != np.uint8
                    or frame.ndim != 3
                    or frame.shape[2] != 3
                    or frame.size == 0
                ):
                    raise ValueError("Frame inválido")

                resized = cv2.resize(
                    frame,
                    (width, height),
                    interpolation=cv2.INTER_AREA,
                )

                _draw_clip_overlay(
                    resized,
                    item["captured_at"],
                    item["sequence"],
                    metadata,
                )

                remaining = memoryview(resized).cast("B")

                while remaining:
                    delay = deadline - time.monotonic()

                    if delay <= 0:
                        raise TimeoutError("FFmpeg timeout")

                    if not select.select(
                        [], [pipe], [], delay
                    )[1]:
                        raise TimeoutError("FFmpeg bloqueado")

                    try:
                        written = os.write(pipe, remaining)
                    except BlockingIOError:
                        continue

                    if written <= 0:
                        raise OSError("Escritura incompleta")

                    remaining = remaining[written:]

                count += 1

                if not item.get("synthetic", False):
                    real_count += 1

            if count != expected_frames:
                raise ValueError("Cantidad de frames incorrecta")

            if real_count == 0:
                raise ValueError("Sin evidencia real")

            proc.stdin.close()

            remaining_time = deadline - time.monotonic()

            if remaining_time <= 0:
                raise TimeoutError("FFmpeg timeout")

            if proc.wait(timeout=remaining_time) != 0:
                raise RuntimeError("Error de codificación")

        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    return {
        "frames": count,
        "real_frames": real_count,
        "synthetic_frames": count - real_count,
    }
