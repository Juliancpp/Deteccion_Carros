import threading

import pytest

from app.media.clip_worker import DurableClipWorker


class Lifecycle:
    def __init__(self):
        self.ids = ["e1", "e2"]

    def list_sealed(self):
        return [
            {"event_id": event_id}
            for event_id in self.ids
        ]


class Processor:
    def __init__(self, lifecycle):
        self.lifecycle = lifecycle
        self.results = {}
        self.calls = []

    def process(self, event_id):
        self.calls.append(event_id)

        result = self.results.get(
            event_id, "READY"
        )

        if isinstance(result, Exception):
            raise result

        if result in {
            "READY", "PARTIAL", "FAILED",
            "ALREADY_RELEASED",
        }:
            self.lifecycle.ids.remove(event_id)

        return result


@pytest.fixture
def setup():
    lifecycle = Lifecycle()
    processor = Processor(lifecycle)

    worker = DurableClipWorker(
        lifecycle,
        processor,
        poll_seconds=0.01,
    )

    return lifecycle, processor, worker


def test_process_pending_reservations(setup):
    lifecycle, processor, worker = setup

    worker.run_once()

    assert processor.calls == ["e1", "e2"]
    assert worker.stats()["ready"] == 2
    assert not lifecycle.ids


def test_partial_result(setup):
    _, processor, worker = setup

    processor.results["e1"] = "PARTIAL"

    worker.run_once()

    assert worker.stats()["partial"] == 1


def test_failed_result(setup):
    _, processor, worker = setup

    processor.results["e1"] = "FAILED"

    worker.run_once()

    assert worker.stats()["failed"] == 1


def test_exception_isolated(setup):
    lifecycle, processor, worker = setup

    processor.results["e1"] = OSError(
        "Simulated failure"
    )

    worker.run_once()

    assert lifecycle.ids == ["e1"]
    assert worker.stats()["errors"] == 1
    assert worker.stats()["ready"] == 1
    assert worker.stats()["retrying"] == 1


def test_waiting_event(setup):
    lifecycle, processor, worker = setup

    processor.results["e1"] = "WAITING_EVENT"

    worker.run_once()

    assert lifecycle.ids == ["e1"]
    assert worker.stats()["waiting"] == 1


def test_retry_backoff(setup, monkeypatch):
    _, processor, worker = setup

    clock = [100.0]

    monkeypatch.setattr(
        "app.media.clip_worker.time.monotonic",
        lambda: clock[0],
    )

    processor.results["e1"] = OSError("failure")

    worker.run_once()
    worker.run_once()

    assert processor.calls.count("e1") == 1

    clock[0] += 1

    worker.run_once()

    assert processor.calls.count("e1") == 2


def test_retry_recovers(setup, monkeypatch):
    lifecycle, processor, worker = setup

    clock = [100.0]

    monkeypatch.setattr(
        "app.media.clip_worker.time.monotonic",
        lambda: clock[0],
    )

    processor.results["e1"] = OSError("failure")

    worker.run_once()

    processor.results["e1"] = "READY"

    clock[0] += 1

    worker.run_once()

    assert not lifecycle.ids
    assert worker.stats()["retrying"] == 0


def test_already_released(setup):
    _, processor, worker = setup

    processor.results["e1"] = "ALREADY_RELEASED"

    worker.run_once()

    assert worker.stats()["recovered"] == 1


def test_stop_prevents_new_processing(setup):
    _, processor, worker = setup

    worker.stop()

    worker.run_once()

    assert not processor.calls


def test_thread_start_stop(setup, monkeypatch):
    _, _, worker = setup

    executed = threading.Event()

    monkeypatch.setattr(
        worker,
        "run_once",
        executed.set,
    )

    try:
        assert worker.start()
        assert executed.wait(timeout=2)
        assert worker.is_alive()
        assert not worker.start()

    finally:
        assert worker.stop(timeout=2)

    assert not worker.is_alive()


def test_pending_count(setup):
    _, _, worker = setup

    assert worker.get_pending_count() == 2


def test_scan_failure_does_not_kill_worker(
    setup, monkeypatch
):
    lifecycle, _, worker = setup

    attempted = threading.Event()

    def fail():
        attempted.set()
        raise OSError("Database unavailable")

    monkeypatch.setattr(
        lifecycle, "list_sealed", fail
    )

    try:
        worker.start()
        assert attempted.wait(timeout=2)
        assert worker.is_alive()

    finally:
        assert worker.stop(timeout=2)

    assert worker.stats()["scan_errors"] >= 1
