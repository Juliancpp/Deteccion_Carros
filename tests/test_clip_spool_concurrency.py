import threading
from concurrent.futures import ThreadPoolExecutor

from app.media.clip_spool import ClipSpool


def test_writes_serialized_reads_concurrent(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    first_entered = threading.Event()
    second_attempted = threading.Event()
    second_entered = threading.Event()
    release_first = threading.Event()

    def first_writer():
        with spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            first_entered.set()

            assert release_first.wait(5)

    def second_writer():
        second_attempted.set()

        with spool.write_connection() as conn:
            second_entered.set()
            conn.execute("BEGIN IMMEDIATE")

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(first_writer)

        try:
            assert first_entered.wait(3)

            second = executor.submit(second_writer)

            assert second_attempted.wait(3)
            assert not second_entered.wait(0.2)

            # WAL debe permitir lecturas concurrentes.
            assert spool.stats()["frames"] == 0

        finally:
            release_first.set()

        first.result(timeout=5)
        second.result(timeout=5)

    assert second_entered.is_set()

    with spool.connection() as conn:
        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"


def test_write_lock_released_after_rollback(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    try:
        with spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            raise ValueError("Rollback intencional")
    except ValueError:
        pass

    with ThreadPoolExecutor(max_workers=1) as executor:
        def next_writer():
            with spool.write_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                return True

        assert executor.submit(next_writer).result(timeout=3)
