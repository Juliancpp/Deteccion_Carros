"""Publicación atómica de evidencia multimedia."""

import os
import tempfile
from pathlib import Path

from app.media.clip_encoder import encode_clip
from app.media.clip_verify import verify_clip


def publish_clip(
    frames,
    metadata,
    output_path,
    fps=5,
    width=960,
    height=540,
    crf=28,
    max_frames=600,
    max_memory_bytes=256 * 1024**2,
):
    selected = []
    used_bytes = 0

    for item in frames:
        if len(selected) >= max_frames:
            raise ValueError("Límite de frames excedido")

        used_bytes += item["frame"].nbytes

        if used_bytes > max_memory_bytes:
            raise MemoryError("Límite de memoria excedido")

        selected.append(item)

    if not selected:
        raise ValueError("No existen fotogramas")

    if all(item.get("synthetic") for item in selected):
        raise ValueError("No existe evidencia real")

    target = Path(output_path).absolute()
    target.parent.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700,
    )

    fd, name = tempfile.mkstemp(
        prefix=".publishing-",
        suffix=".mp4",
        dir=target.parent,
    )

    os.close(fd)
    temporary = Path(name)

    try:
        encode_clip(
            frames=selected,
            metadata=metadata,
            output_path=str(temporary),
            fps=fps,
            width=width,
            height=height,
            crf=crf,
        )

        verified = verify_clip(
            temporary,
            expected_frames=len(selected),
            fps=fps,
            width=width,
            height=height,
        )

        os.chmod(temporary, 0o600)

        with temporary.open("rb") as file:
            os.fsync(file.fileno())

        os.replace(temporary, target)

        directory_fd = os.open(
            target.parent,
            os.O_RDONLY | os.O_DIRECTORY,
        )

        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

        return verified

    finally:
        temporary.unlink(missing_ok=True)


def publish_stream(
    frames,
    metadata,
    output_path,
    expected_frames,
    fps=5,
    width=960,
    height=540,
    crf=28,
):
    from app.media.clip_stream_encoder import encode_stream

    target = Path(output_path).absolute()

    target.parent.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700,
    )

    fd, name = tempfile.mkstemp(
        prefix=".publishing-",
        suffix=".mp4",
        dir=target.parent,
    )

    os.close(fd)
    temporary = Path(name)

    try:
        stats = encode_stream(
            frames=frames,
            metadata=metadata,
            output_path=temporary,
            expected_frames=expected_frames,
            fps=fps,
            width=width,
            height=height,
            crf=crf,
        )

        verified = verify_clip(
            temporary,
            expected_frames=expected_frames,
            fps=fps,
            width=width,
            height=height,
        )

        os.chmod(temporary, 0o600)

        with temporary.open("rb") as file:
            os.fsync(file.fileno())

        os.replace(temporary, target)

        directory_fd = os.open(
            target.parent,
            os.O_RDONLY | os.O_DIRECTORY,
        )

        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

        return verified, stats

    finally:
        temporary.unlink(missing_ok=True)
