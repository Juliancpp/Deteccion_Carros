"""Evaluación semántica y temporal de evidencia de video."""

from dataclasses import dataclass
from datetime import datetime, timezone

from app.media.clip_coverage import assess_coverage


@dataclass(frozen=True)
class ClipResult:
    status: str
    reason: str
    coverage: object


def evaluate_clip(reservation, frames, fps=5.0):
    if reservation["state"] != "SEALED":
        raise ValueError("La reserva todavía no está cerrada")

    start = datetime.fromtimestamp(
        reservation["start"], tz=timezone.utc
    )

    end = datetime.fromtimestamp(
        reservation["end"], tz=timezone.utc
    )

    coverage = assess_coverage(
        (
            frame["captured_at"]
            for frame in frames
            if not frame.get("synthetic", False)
        ),
        start,
        end,
        fps=fps,
    )

    reason = reservation.get("seal_reason")

    if coverage.status == "FAILED":
        return ClipResult(
            "FAILED", "NO_FRAMES", coverage
        )

    if reason in {
        "SESSION_INTERRUPTED",
        "PROCESS_INTERRUPTED",
        "ROOM_TIMEOUT",
    }:
        return ClipResult(
            "PARTIAL", reason, coverage
        )

    expected_reason = {
        "INWARD": "ROOM_ENTRY",
        "OUTWARD": "EXIT_WINDOW",
    }.get(reservation.get("direction"))

    if expected_reason is None or reason != expected_reason:
        return ClipResult(
            "PARTIAL", "UNCONFIRMED_END", coverage
        )

    if coverage.status != "READY":
        return ClipResult(
            "PARTIAL", "INCOMPLETE_COVERAGE", coverage
        )

    return ClipResult(
        "READY", "COMPLETE", coverage
    )
