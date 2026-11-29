from datetime import datetime, timedelta, timezone
import shutil

import numpy as np
import pytest

from app.media.clip_publish import publish_stream


NOW = datetime.now(timezone.utc)

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg")
    or not shutil.which("ffprobe"),
    reason="FFmpeg o FFprobe no disponible",
)


def frames(count, synthetic=False, width=320, height=240):
    for i in range(count):
        yield {
            "frame": np.full(
                (height, width, 3),
                i % 255,
                dtype=np.uint8,
            ),
            "captured_at": NOW + timedelta(seconds=i / 5),
            "sequence": i,
            "synthetic": synthetic,
        }


def publish(items, target, count):
    return publish_stream(
        items,
        {"camera_id": "A1"},
        target,
        expected_frames=count,
        width=320,
        height=240,
    )


def test_stream_publication(tmp_path):
    target = tmp_path / "clip.mp4"

    verified, stats = publish(
        frames(10), target, 10
    )

    assert target.is_file()
    assert verified.frame_count == 10
    assert stats["real_frames"] == 10


def test_long_clip(tmp_path):
    verified, stats = publish_stream(
        frames(330, width=960, height=540),
        {"camera_id": "A1"},
        tmp_path / "long.mp4",
        expected_frames=330,
        width=960,
        height=540,
    )

    assert verified.frame_count == 330
    assert verified.duration == pytest.approx(66, abs=0.2)
    assert stats["real_frames"] == 330


def test_too_few_frames(tmp_path):
    target = tmp_path / "clip.mp4"

    with pytest.raises(ValueError):
        publish(frames(5), target, 10)

    assert not target.exists()
    assert not list(tmp_path.glob(".publishing-*"))


def test_too_many_frames(tmp_path):
    target = tmp_path / "clip.mp4"

    with pytest.raises(ValueError):
        publish(frames(11), target, 10)

    assert not target.exists()


def test_synthetic_only_rejected(tmp_path):
    target = tmp_path / "clip.mp4"

    with pytest.raises(ValueError):
        publish(
            frames(10, synthetic=True),
            target,
            10,
        )

    assert not target.exists()


def test_mixed_evidence(tmp_path):
    def mixed():
        yield from frames(5)
        yield from frames(5, synthetic=True)

    verified, stats = publish(
        mixed(),
        tmp_path / "mixed.mp4",
        10,
    )

    assert verified.frame_count == 10
    assert stats["real_frames"] == 5
    assert stats["synthetic_frames"] == 5


def test_invalid_frame_preserves_previous_file(tmp_path):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"previous evidence")

    def broken():
        yield from frames(5)
        yield {"frame": None}

    with pytest.raises(ValueError):
        publish(broken(), target, 10)

    assert target.read_bytes() == b"previous evidence"


def test_generator_failure_cleanup(tmp_path):
    target = tmp_path / "clip.mp4"

    def broken():
        yield from frames(5)
        raise OSError("Simulated read failure")

    with pytest.raises(OSError):
        publish(broken(), target, 10)

    assert not target.exists()
    assert not list(tmp_path.glob(".publishing-*"))
