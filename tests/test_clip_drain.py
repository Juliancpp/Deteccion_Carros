import threading
import time

from app.media.clip_worker import DurableClipWorker


class Lifecycle:
    def __init__(self, count):
        self.lock = threading.Lock()
        self.pending = [
            {"event_id": str(i)}
            for i in range(count)
        ]

    def list_sealed(self):
        with self.lock:
            return list(self.pending)

    def release(self, event_id):
        with self.lock:
            self.pending = [
                row for row in self.pending
                if row["event_id"] != event_id
            ]


class Processor:
    def __init__(self, lifecycle, waiting=False):
        self.lifecycle = lifecycle
        self.waiting = waiting
        self.processed = []

    def process(self, event_id):
        if self.waiting:
            return "WAITING_EVENT"

        time.sleep(0.02)
        self.lifecycle.release(event_id)
        self.processed.append(event_id)
        return "READY"


def make_worker(count, waiting=False):
    lifecycle = Lifecycle(count)
    processor = Processor(lifecycle, waiting)

    worker = DurableClipWorker(
        lifecycle,
        processor,
        poll_seconds=0.01,
        max_retry_seconds=0.1,
    )

    return worker, processor


def test_drain_all_reservations():
    worker, processor = make_worker(5)
    worker.start()

    try:
        assert worker.drain(timeout=3)
        assert worker.get_pending_count() == 0
        assert len(processor.processed) == 5
        assert len(set(processor.processed)) == 5
    finally:
        assert worker.stop()


def test_drain_timeout_preserves_reservations():
    worker, processor = make_worker(2, waiting=True)
    worker.start()

    try:
        assert not worker.drain(timeout=0.2)
        assert worker.get_pending_count() == 2
        assert not processor.processed
    finally:
        assert worker.stop()


def test_drain_empty_worker():
    worker, _ = make_worker(0)
    assert worker.drain(timeout=0)


def test_drain_stopped_worker():
    worker, _ = make_worker(1)
    assert not worker.drain(timeout=1)
    assert worker.get_pending_count() == 1
