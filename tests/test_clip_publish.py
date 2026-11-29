from datetime import datetime, timedelta, timezone
import shutil

import numpy as np
import pytest

from app.media.clip_publish import publish_clip
from app.media.clip_verify import verify_clip


NOW = datetime.now(timezone.utc)

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg")
    or not shutil.which("ffprobe"),
    reason="Herramientas multimedia no disponibles",
)


def frames(count=10):
    return [
        {
            "frame": np.full(
                (240, 320, 3),
                i * 10,
                dtype=np.uint8,
            ),
            "captured_at": NOW + timedelta(seconds=i / 5),
            "sequence": i,
            "synthetic": False,
        }
        for i in range(count)
    ]


def publish(items, path, **kwargs):
    return publish_clip(
        items,
        {"camera_id": "A1"},
        path,
        width=320,
        height=240,
        **kwargs,
    )


def test_real_mp4_publication(tmp_path):
    target = tmp_path / "clip.mp4"

    result = publish(frames(), target)

    assert target.is_file()
    assert result.frame_count == 10
    assert result.duration == pytest.approx(2, abs=0.2)
    assert result.size_bytes > 0
    assert target.stat().st_mode & 0o777 == 0o600


def test_corrupted_video_rejected(tmp_path):
    target = tmp_path / "invalid.mp4"
    target.write_bytes(b"invalid video")

    with pytest.raises(Exception):
        verify_clip(target, 10)


def test_empty_video_rejected(tmp_path):
    with pytest.raises(ValueError):
        publish([], tmp_path / "clip.mp4")


def test_synthetic_only_rejected(tmp_path):
    items = frames()

    for item in items:
        item["synthetic"] = True

    with pytest.raises(ValueError):
        publish(items, tmp_path / "clip.mp4")


def test_memory_limit(tmp_path):
    with pytest.raises(MemoryError):
        publish(
            frames(),
            tmp_path / "clip.mp4",
            max_memory_bytes=100,
        )


def test_frame_limit(tmp_path):
    with pytest.raises(ValueError):
        publish(
            frames(),
            tmp_path / "clip.mp4",
            max_frames=5,
        )


def test_failed_verification_preserves_previous_file(
    tmp_path, monkeypatch
):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"previous evidence")

    def fail(*args, **kwargs):
        raise ValueError("Verification failed")

    monkeypatch.setattr(
        "app.media.clip_publish.verify_clip",
        fail,
    )

    with pytest.raises(ValueError):
        publish(frames(), target)

    assert target.read_bytes() == b"previous evidence"
    assert not list(tmp_path.glob(".publishing-*"))


def test_wrong_frame_count_rejected(tmp_path):
    target = tmp_path / "clip.mp4"
    publish(frames(), target)

    with pytest.raises(ValueError):
        verify_clip(
            target,
            expected_frames=20,
            width=320,
            height=240,
        )
