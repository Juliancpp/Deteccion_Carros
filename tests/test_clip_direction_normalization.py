from datetime import datetime, timezone

import pytest

from app.media.clip_spool import ClipSpool
from app.media.clip_lifecycle import ClipLifecycle


@pytest.mark.parametrize(
    "direction,expected,duration",
    [
        ("ENTRADA", "INWARD", 66),
        ("SALIDA", "OUTWARD", 11),
        ("INWARD", "INWARD", 66),
        ("OUTWARD", "OUTWARD", 11),
    ],
)
def test_direction_normalization(
    tmp_path, direction, expected, duration
):
    spool = ClipSpool(tmp_path / "spool")
    lifecycle = ClipLifecycle(spool)

    now = datetime.now(timezone.utc)

    assert lifecycle.on_crossing(
        "event-1",
        "A1",
        "session-1",
        10,
        direction,
        now,
    )

    reservation = spool.get_reservation("event-1")

    assert reservation["direction"] == expected
    assert reservation["state"] == "ACTIVE"
    assert reservation["end"] - reservation["start"] == duration


def test_unknown_direction_rejected(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    lifecycle = ClipLifecycle(spool)

    with pytest.raises(ValueError):
        lifecycle.on_crossing(
            "event-1",
            "A1",
            "session-1",
            10,
            "UNKNOWN",
            datetime.now(timezone.utc),
        )

    assert spool.get_reservation("event-1") is None


def test_direction_alias_idempotence(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    lifecycle = ClipLifecycle(spool)

    now = datetime.now(timezone.utc)

    assert lifecycle.on_crossing(
        "event-1", "A1", "session-1",
        10, "ENTRADA", now,
    )

    assert not lifecycle.on_crossing(
        "event-1", "A1", "session-1",
        10, "INWARD", now,
    )

    assert spool.get_reservation(
        "event-1"
    )["direction"] == "INWARD"
