import sqlite3

import pytest

from app.media.clip_telemetry import ClipTelemetry


def sqlite_error(code):
    exc = sqlite3.OperationalError("forced test error")
    exc.sqlite_errorcode = code
    raise exc


@pytest.mark.parametrize(
    "code",
    [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED],
)
def test_telemetry_preserves_last_valid(code):
    telemetry = ClipTelemetry()

    assert telemetry.read(
        "storage",
        lambda: {"frames": 100},
    ) == {"frames": 100}

    assert telemetry.read(
        "storage",
        lambda: sqlite_error(code),
    ) == {"frames": 100}

    status = telemetry.status()["storage"]

    assert status["stale"] is True
    assert status["consecutive_errors"] == 1
    assert status["age_seconds"] is not None


def test_telemetry_without_previous_sample():
    telemetry = ClipTelemetry()

    result = telemetry.read(
        "pending",
        lambda: sqlite_error(sqlite3.SQLITE_BUSY),
        default=-1,
    )

    assert result == -1
    assert telemetry.status()["pending"]["stale"]
    assert telemetry.status()["pending"]["age_seconds"] is None


def test_telemetry_recovers():
    telemetry = ClipTelemetry()

    telemetry.read("pending", lambda: 5)

    for _ in range(3):
        telemetry.read(
            "pending",
            lambda: sqlite_error(sqlite3.SQLITE_BUSY),
        )

    assert telemetry.status()["pending"]["consecutive_errors"] == 3

    assert telemetry.read("pending", lambda: 2) == 2
    assert not telemetry.status()["pending"]["stale"]
    assert telemetry.status()["pending"]["consecutive_errors"] == 0


def test_telemetry_does_not_hide_corruption():
    telemetry = ClipTelemetry()

    with pytest.raises(sqlite3.OperationalError):
        telemetry.read(
            "storage",
            lambda: sqlite_error(sqlite3.SQLITE_CORRUPT),
        )


def test_telemetry_cache_is_independent():
    telemetry = ClipTelemetry()

    original = {"frames": 100}

    telemetry.read("storage", lambda: original)

    original["frames"] = 999

    result = telemetry.read(
        "storage",
        lambda: sqlite_error(sqlite3.SQLITE_BUSY),
    )

    assert result["frames"] == 100
