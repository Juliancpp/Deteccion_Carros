from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil

import numpy as np
import pytest

from app.media.clip_spool import ClipSpool
from app.media.clip_manifest import ClipManifest
from app.media.clip_lifecycle import ClipLifecycle
from app.media.clip_writer import AsyncClipWriter
from app.media.clip_processor import DurableClipProcessor


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)

FRAME = np.zeros(
    (240, 320, 3),
    dtype=np.uint8,
)


class Repository:
    def __init__(self):
        self.events = {
            "e1": {
                "event_type": "SALIDA",
                "plate": None,
                "room_number": None,
            }
        }

        self.results = {}
        self.fail = False

    def get_event(self, event_id):
        return self.events.get(event_id)

    def commit_result(self, **result):
        if self.fail:
            raise OSError("Simulated commit failure")

        self.results[result["event_id"]] = result


@pytest.fixture
def setup(tmp_path):
    spool = ClipSpool(
        tmp_path / "spool",
        width=320,
        height=240,
    )

    lifecycle = ClipLifecycle(spool)

    lifecycle.on_crossing(
        "e1", "A1", "s1",
        10, "OUTWARD", NOW,
    )

    manifest = ClipManifest(spool)
    writer = AsyncClipWriter(spool)
    repository = Repository()

    processor = DurableClipProcessor(
        spool,
        manifest,
        writer,
        repository,
        tmp_path / "clips",
        width=320,
        height=240,
    )

    return (
        spool, lifecycle, manifest,
        writer, repository, processor,
    )


def fill(spool, indexes=range(55)):
    start = NOW - timedelta(seconds=6)

    for i in indexes:
        spool.add_frame(
            "A1", "s1", i,
            start + timedelta(seconds=i / 5),
            FRAME,
        )


def seal(lifecycle):
    lifecycle.advance(
        "A1", "s1",
        NOW + timedelta(seconds=5),
    )


requires_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg")
    or not shutil.which("ffprobe"),
    reason="Herramientas multimedia no disponibles",
)


@requires_ffmpeg
def test_complete_clip(setup):
    spool, lifecycle, _, _, repo, processor = setup

    fill(spool)
    seal(lifecycle)

    assert processor.process("e1") == "READY"

    result = repo.results["e1"]

    assert Path(result["path"]).is_file()
    assert result["video"]["real_frames"] == 55
    assert result["coverage"]["coverage_ratio"] == 1

    assert spool.get_reservation(
        "e1"
    )["state"] == "RELEASED"


@requires_ffmpeg
def test_partial_clip(setup):
    spool, lifecycle, _, _, repo, processor = setup

    fill(spool, range(0, 55, 5))
    seal(lifecycle)

    assert processor.process("e1") == "PARTIAL"

    result = repo.results["e1"]

    assert Path(result["path"]).is_file()
    assert result["video"]["synthetic_frames"] > 0


def test_no_frames(setup):
    spool, lifecycle, _, _, repo, processor = setup

    seal(lifecycle)

    assert processor.process("e1") == "FAILED"
    assert repo.results["e1"]["path"] is None

    assert spool.get_reservation(
        "e1"
    )["state"] == "RELEASED"


def test_waiting_reservation(setup):
    _, _, _, _, _, processor = setup

    assert (
        processor.process("e1")
        == "WAITING_RESERVATION"
    )


def test_waiting_event(setup):
    spool, lifecycle, _, _, repo, processor = setup

    seal(lifecycle)
    repo.events.clear()

    assert (
        processor.process("e1")
        == "WAITING_EVENT"
    )

    assert spool.get_reservation(
        "e1"
    )["state"] == "SEALED"


def test_waiting_writer(setup, monkeypatch):
    _, lifecycle, _, writer, _, processor = setup

    seal(lifecycle)

    monkeypatch.setattr(
        writer,
        "wait_until",
        lambda *args, **kwargs: False,
    )

    assert (
        processor.process("e1")
        == "WAITING_WRITER"
    )


@requires_ffmpeg
def test_commit_failure_preserves_reservation(setup):
    spool, lifecycle, manifest, _, repo, processor = setup

    fill(spool)
    seal(lifecycle)
    repo.fail = True

    with pytest.raises(OSError):
        processor.process("e1")

    assert spool.get_reservation(
        "e1"
    )["state"] == "SEALED"

    assert len(manifest.timestamps("e1")) == 55

    repo.fail = False

    assert processor.process("e1") == "READY"


def test_released_is_idempotent(setup):
    _, lifecycle, _, _, _, processor = setup

    seal(lifecycle)

    assert processor.process("e1") == "FAILED"

    assert (
        processor.process("e1")
        == "ALREADY_RELEASED"
    )


def test_failed_encoding_preserves_reservation(
    setup, monkeypatch
):
    spool, lifecycle, _, _, repo, processor = setup

    fill(spool)
    seal(lifecycle)

    def fail(*args, **kwargs):
        raise RuntimeError("Encoding failure")

    monkeypatch.setattr(
        "app.media.clip_processor.publish_stream",
        fail,
    )

    with pytest.raises(RuntimeError):
        processor.process("e1")

    assert spool.get_reservation(
        "e1"
    )["state"] == "SEALED"

    assert not repo.results


def test_missing_reservation(setup):
    _, _, _, _, _, processor = setup

    with pytest.raises(LookupError):
        processor.process("missing")
