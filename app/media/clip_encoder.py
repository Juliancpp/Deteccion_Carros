from __future__ import annotations

import os
import tempfile
import select
import time
from functools import lru_cache
import shutil
import subprocess
import logging
from datetime import datetime
import cv2
import numpy as np

logger = logging.getLogger(__name__)


def is_ffmpeg_available() -> bool:
    """Checks if FFmpeg is installed and accessible in the system path."""
    return shutil.which("ffmpeg") is not None


def _draw_clip_overlay(frame: np.ndarray, captured_at: datetime, sequence: int, metadata: dict) -> None:
    """Draws a discrete semi-transparent overlay at the bottom of the clip frame."""
    h, w = frame.shape[:2]
    overlay_h = 32
    
    # Draw dark banner
    cv2.rectangle(frame, (0, h - overlay_h), (w, h), (15, 15, 15), -1)
    
    # Extract metadata details
    cam = str(metadata.get("camera_id", "Unknown")).upper()
    evt = str(metadata.get("event_type", "EVENTO")).upper()
    plate = str(metadata.get("plate") or "NO_LEGIBLE").upper()
    room = metadata.get("room_number")
    room_str = f"HAB: {room}" if room else "HAB: NO_DET"
    track = metadata.get("track_id", 0)
    ts = captured_at.strftime("%Y-%m-%d %H:%M:%S")
    
    info_text = f"{ts} | CAM: {cam} | TIPO: {evt} | PLACA: {plate} | {room_str} | ID: {track} | SEQ: {sequence}"
    
    # Write text with dynamic scale
    cv2.putText(
        frame,
        info_text,
        (15, h - 10),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.4,
        (240, 240, 240),
        1,
        cv2.LINE_AA
    )


def encode_clip(
    frames: list[dict],
    metadata: dict,
    output_path: str,
    fps: int = 5,
    crf: int = 28,
    width: int = 960,
    height: int = 540
) -> None:
    """
    Encodes raw frames to a web-playable H.264 MP4 file using an FFmpeg subprocess.
    If FFmpeg is not available, raises a RuntimeError.
    """
    if not is_ffmpeg_available():
        raise RuntimeError("FFmpeg command line utility is not available on the system.")

    if not frames:
        raise ValueError("Cannot encode an empty frame list.")

    width = int(width) - (int(width) % 2)
    height = int(height) - (int(height) % 2)
    if width <= 0 or height <= 0:
        raise ValueError("Invalid clip dimensions.")

    valid_frames = [
        item for item in frames
        if item.get("frame") is not None
        and isinstance(item.get("frame"), np.ndarray)
        and item["frame"].size > 0
        and len(item["frame"].shape) >= 2
    ]
    if not valid_frames:
        raise ValueError("Cannot encode a clip without valid frames.")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    codec = _codec_options()
    fd, tmp_output = tempfile.mkstemp(
        prefix="." + os.path.basename(output_path) + ".", suffix=".tmp.mp4", dir=os.path.dirname(output_path)
    )
    os.close(fd)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        *codec,
        "-crf",
        str(crf),
        "-threads",
        "2",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        tmp_output,
    ]
    try:
        with subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, bufsize=0
        ) as proc:
            try:
                deadline = time.monotonic() + max(20, len(valid_frames) / fps * 3)
                pipe = proc.stdin.fileno()
                os.set_blocking(pipe, False)
                for item in valid_frames:
                    resized = cv2.resize(item["frame"], (width, height), interpolation=cv2.INTER_AREA)
                    _draw_clip_overlay(resized, item["captured_at"], item["sequence"], metadata)
                    remaining = memoryview(resized).cast("B")
                    while remaining:
                        timeout = deadline - time.monotonic()
                        if timeout <= 0 or not select.select([], [pipe], [], timeout)[1]:
                            raise TimeoutError("FFmpeg agotó el tiempo de escritura")
                        remaining = remaining[os.write(pipe, remaining) :]
                proc.stdin.close()
                if proc.wait(timeout=max(0.1, deadline - time.monotonic())):
                    raise RuntimeError("FFmpeg no pudo codificar el clip")
            finally:
                if proc.poll() is None:
                    proc.kill()
        os.replace(tmp_output, output_path)
    finally:
        if os.path.exists(tmp_output):
            os.unlink(tmp_output)


@lru_cache(maxsize=1)
def _codec_options():
    listing = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, check=True, timeout=5
    ).stdout
    encoders = {
        line.split()[1]
        for line in listing.splitlines()
        if line.strip().startswith("V") and len(line.split()) > 1
    }
    if "libx264" in encoders:
        return ["-c:v", "libx264", "-preset", "ultrafast"]
    if "libvpx-vp9" in encoders:
        return ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "0"]
    raise RuntimeError("FFmpeg requiere libx264 o libvpx-vp9")
