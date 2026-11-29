import sqlite3
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor

from app.media.clip_spool import ClipSpool


def test_keeper_lifecycle(tmp_path):
    spool = ClipSpool(tmp_path / "spool")

    assert spool.start_wal_keeper() is True
    assert spool.start_wal_keeper() is False
    assert spool._wal_keeper is not None
    assert not spool._wal_keeper.in_transaction

    assert spool.stop_wal_keeper() is True
    assert spool.stop_wal_keeper() is False
    assert spool._wal_keeper is None

    assert spool.start_wal_keeper() is True
    assert spool.stop_wal_keeper() is True


def test_keeper_preserves_wal(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    spool.start_wal_keeper()

    try:
        for _ in range(30):
            with spool.write_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""
                    UPDATE spool_accounting
                    SET used_bytes=used_bytes
                    WHERE id=1
                """)

            with spool.connection() as conn:
                assert conn.execute(
                    "PRAGMA journal_mode"
                ).fetchone()[0] == "wal"

                assert conn.execute(
                    "PRAGMA synchronous"
                ).fetchone()[0] == 2

                assert conn.execute(
                    "PRAGMA secure_delete"
                ).fetchone()[0] == 1

            assert spool.path.with_name(
                "frames.db-wal"
            ).exists()

    finally:
        spool.stop_wal_keeper()

    with closing(sqlite3.connect(spool.path)) as conn:
        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"


def test_keeper_concurrent_access(tmp_path):
    spool = ClipSpool(tmp_path / "spool")
    spool.start_wal_keeper()

    def reader():
        for _ in range(100):
            assert spool.stats()["frames"] == 0

    def writer():
        for _ in range(50):
            with spool.write_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""
                    UPDATE spool_accounting
                    SET used_bytes=used_bytes
                    WHERE id=1
                """)

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [
                pool.submit(reader)
                for _ in range(5)
            ] + [
                pool.submit(writer)
                for _ in range(3)
            ]

            for future in futures:
                future.result(timeout=60)

        assert not spool._wal_keeper.in_transaction

    finally:
        spool.stop_wal_keeper()
