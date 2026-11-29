"""Verificación de integridad de clips publicados."""

from dataclasses import dataclass
from pathlib import Path
import json
import math
import subprocess


@dataclass(frozen=True)
class VerifiedClip:
    duration: float
    frame_count: int
    width: int
    height: int
    codec: str
    size_bytes: int


def verify_clip(
    path,
    expected_frames,
    fps=5,
    width=960,
    height=540,
):
    path = Path(path)

    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError("Archivo inexistente o vacío")

    if expected_frames <= 0:
        raise ValueError("Cantidad de frames inválida")

    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("FPS inválidos")

    probe = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-count_frames",
            "-select_streams", "v:0",
            "-show_streams",
            "-show_format",
            "-of", "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )

    if probe.stderr.strip():
        raise ValueError("Errores al decodificar video")

    data = json.loads(probe.stdout)
    streams = data.get("streams", [])

    if len(streams) != 1:
        raise ValueError("Stream de video inválido")

    stream = streams[0]

    duration = float(data["format"]["duration"])
    count = int(stream["nb_read_frames"])

    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Duración inválida")

    if count != expected_frames:
        raise ValueError("Cantidad de frames incorrecta")

    if abs(duration - expected_frames / fps) > 1 / fps:
        raise ValueError("Duración inesperada")

    if (
        int(stream["width"]) != width
        or int(stream["height"]) != height
    ):
        raise ValueError("Resolución incorrecta")

    if stream["codec_name"] not in {"h264", "vp9"}:
        raise ValueError("Codec no admitido")

    return VerifiedClip(
        duration=duration,
        frame_count=count,
        width=width,
        height=height,
        codec=stream["codec_name"],
        size_bytes=path.stat().st_size,
    )
