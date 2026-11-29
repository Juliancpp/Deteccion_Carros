import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.multicamera.durable_queue import DurableEventQueue


@pytest.fixture
def inbox(tmp_path):
    q = DurableEventQueue(tmp_path / "queue", None)
    try:
        yield q
    finally:
        q.close()


def test_read_connection_is_readonly(inbox):
    with inbox.read_connection() as db:
        assert db.execute(
            "PRAGMA query_only"
        ).fetchone()[0] == 1

        with pytest.raises(sqlite3.OperationalError):
            db.execute(
                "INSERT INTO jobs(id,state) VALUES('x','pending')"
            )

    assert inbox.stats() == {}


def test_writer_preserves_durability(inbox):
    with inbox.connection() as db:
        assert db.execute(
            "PRAGMA synchronous"
        ).fetchone()[0] == 2

        assert db.execute(
            "PRAGMA secure_delete"
        ).fetchone()[0] == 1


def test_concurrent_readers_and_writers(inbox):
    def writer(worker):
        for i in range(50):
            key = f"{worker}-{i}"

            with inbox.connection() as db:
                db.execute(
                    "INSERT INTO jobs(id,state) VALUES(?,'pending')",
                    (key,),
                )

            inbox.finish(key)

    def reader():
        for _ in range(100):
            stats = inbox.stats()
            assert all(v >= 0 for v in stats.values())
            assert inbox.qsize() >= 0
            inbox.completed_ids()

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [
            pool.submit(writer, i)
            for i in range(3)
        ]

        futures += [
            pool.submit(reader)
            for _ in range(5)
        ]

        for future in futures:
            future.result(timeout=120)

    assert inbox.stats() == {"completed": 150}
    assert len(inbox.completed_ids()) == 150

    with inbox.read_connection() as db:
        assert db.execute(
            "PRAGMA integrity_check"
        ).fetchall() == [("ok",)]


def test_recovers_external_exclusive_lock(inbox):
    locked = threading.Event()
    failures = []

    def hold_lock():
        try:
            with sqlite3.connect(inbox.path) as db:
                db.execute("BEGIN EXCLUSIVE")
                locked.set()
                time.sleep(3)
                db.commit()
        except BaseException as exc:
            failures.append(exc)
            locked.set()

    thread = threading.Thread(target=hold_lock)
    thread.start()

    try:
        assert locked.wait(timeout=5)
        assert not failures

        started = time.monotonic()

        with inbox.connection() as db:
            db.execute(
                "INSERT INTO jobs(id,state) VALUES('x','pending')"
            )

        assert time.monotonic() - started >= 2
        assert inbox.get_job_state("x") == "pending"

    finally:
        thread.join(timeout=15)

    assert not thread.is_alive()
    assert not failures


def test_failed_transaction_rolls_back(inbox):
    with pytest.raises(RuntimeError):
        with inbox.connection() as db:
            db.execute(
                "INSERT INTO jobs(id,state) VALUES('x','pending')"
            )
            raise RuntimeError("forced rollback")

    assert inbox.get_job_state("x") is None

    with inbox.connection() as db:
        db.execute(
            "INSERT INTO jobs(id,state) VALUES('y','pending')"
        )

    assert inbox.get_job_state("y") == "pending"


def test_non_lock_errors_are_not_retryable():
    assert not DurableEventQueue._is_transient_lock(
        sqlite3.OperationalError("unrelated failure")
    )

    assert not DurableEventQueue._is_transient_lock(
        ValueError("invalid data")
    )
