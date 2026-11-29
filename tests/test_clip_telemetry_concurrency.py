"""Tests for cumulative and concurrent telemetry."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

from app.media.clip_telemetry import ClipTelemetry


def locked():
    exc = sqlite3.OperationalError("database is locked")
    exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
    raise exc


def test_clip_telemetry_accumulated_errors():
    telemetry = ClipTelemetry()

    assert telemetry.read("pending", lambda: 5) == 5

    for _ in range(3):
        assert telemetry.read("pending", locked) == 5

    status = telemetry.status()["pending"]

    assert status["stale"] is True
    assert status["consecutive_errors"] == 3
    assert status["total_errors"] == 3

    assert telemetry.read("pending", lambda: 0) == 0

    status = telemetry.status()["pending"]

    assert status["stale"] is False
    assert status["consecutive_errors"] == 0
    assert status["total_errors"] == 3
    assert status["age_seconds"] is not None

    telemetry.read("pending", locked)

    status = telemetry.status()["pending"]

    assert status["consecutive_errors"] == 1
    assert status["total_errors"] == 4


def test_clip_telemetry_concurrent_errors():
    telemetry = ClipTelemetry()

    telemetry.read("pending", lambda: 10)

    def task():
        for _ in range(25):
            assert telemetry.read("pending", locked) == 10
            assert telemetry.status()["pending"]["stale"]

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [
            executor.submit(task)
            for _ in range(8)
        ]

        for future in futures:
            future.result(timeout=15)

    status = telemetry.status()["pending"]

    assert status["total_errors"] == 200
    assert status["consecutive_errors"] == 200

    telemetry.read("pending", lambda: 0)

    status = telemetry.status()["pending"]

    assert status["total_errors"] == 200
    assert status["consecutive_errors"] == 0
    assert status["stale"] is False
