"""Validación temporal de evidencias de video."""

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable
import math


@dataclass(frozen=True)
class ClipCoverage:
    status: str
    expected_seconds: float
    captured_seconds: float
    missing_start_seconds: float
    missing_end_seconds: float
    max_gap_seconds: float
    frame_count: int
    expected_frames: int = 0
    occupied_slots: int = 0
    coverage_ratio: float = 0.0


def assess_coverage(
    timestamps: Iterable[datetime],
    start: datetime,
    end: datetime,
    fps: float = 5.0,
    max_gap: float = 1.0,
    min_coverage: float = 0.90,
) -> ClipCoverage:
    if (
        start.utcoffset() is None
        or end.utcoffset() is None
        or end <= start
        or not math.isfinite(fps)
        or not 0 < fps <= 30
        or not math.isfinite(max_gap)
        or max_gap <= 0
        or not 0 < min_coverage <= 1
    ):
        raise ValueError("Ventana o frecuencia inválida")

    expected = (end - start).total_seconds()
    tolerance = 2.0 / fps
    expected_frames = math.ceil(expected * fps)

    frames = sorted({
        ts for ts in timestamps
        if start <= ts <= end
    })

    if not frames:
        return ClipCoverage(
            "FAILED", expected, 0.0,
            expected, expected, 0.0, 0,
            expected_frames, 0, 0.0
        )

    missing_start = (frames[0] - start).total_seconds()
    missing_end = (end - frames[-1]).total_seconds()

    gaps = [
        (right - left).total_seconds()
        for left, right in zip(frames, frames[1:])
    ]

    largest_gap = max(gaps, default=0.0)
    captured = sum(gap for gap in gaps if gap <= max_gap)

    slots = {
        min(
            expected_frames - 1,
            int(
                (ts - start).total_seconds()
                * fps + 0.5
            ),
        )
        for ts in frames
    }

    ratio = len(slots) / expected_frames

    complete = (
        ratio >= min_coverage
        and
        len(frames) >= 2
        and missing_start <= tolerance
        and missing_end <= tolerance
        and largest_gap <= max_gap
    )

    return ClipCoverage(
        "READY" if complete else "PARTIAL",
        expected,
        captured,
        missing_start,
        missing_end,
        largest_gap,
        len(frames),
        expected_frames,
        len(slots),
        ratio,
    )
