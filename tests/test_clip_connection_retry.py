import sqlite3
from unittest.mock import Mock

import pytest

from app.media import clip_spool
from app.media.clip_spool import ClipSpool


def sqlite_error(code):
    exc = sqlite3.OperationalError("injected error")
    exc.sqlite_errorcode = code
    return exc


@pytest.fixture
def spool(tmp_path):
    return ClipSpool(tmp_path / "spool")


def test_connection_recovers_from_busy(spool, monkeypatch):
    original = sqlite3.connect
    attempts = []

    def connect(*args, **kwargs):
        attempts.append(1)

        if len(attempts) <= 3:
            raise sqlite_error(sqlite3.SQLITE_BUSY)

        return original(*args, **kwargs)

    monkeypatch.setattr(clip_spool.sqlite3, "connect", connect)

    with spool.connection() as conn:
        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone() == ("ok",)

        assert conn.execute(
            "PRAGMA synchronous"
        ).fetchone() == (2,)

        assert conn.execute(
            "PRAGMA secure_delete"
        ).fetchone() == (1,)

        assert conn.execute(
            "PRAGMA busy_timeout"
        ).fetchone() == (5000,)

    assert len(attempts) == 4


def test_connection_retry_exhausted(spool, monkeypatch):
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds

    connect = Mock(
        side_effect=sqlite_error(sqlite3.SQLITE_BUSY)
    )

    monkeypatch.setattr(
        clip_spool.time, "monotonic", lambda: clock[0]
    )
    monkeypatch.setattr(clip_spool.time, "sleep", sleep)
    monkeypatch.setattr(clip_spool.sqlite3, "connect", connect)

    with pytest.raises(sqlite3.OperationalError):
        with spool.connection():
            pytest.fail("Connection should not succeed")

    assert 10.0 <= clock[0] <= 10.1
    assert 1 < connect.call_count < 100


def test_non_lock_error_not_retried(spool, monkeypatch):
    connect = Mock(
        side_effect=sqlite_error(sqlite3.SQLITE_IOERR)
    )

    monkeypatch.setattr(clip_spool.sqlite3, "connect", connect)

    with pytest.raises(sqlite3.OperationalError):
        with spool.connection():
            pytest.fail("Connection should not succeed")

    assert connect.call_count == 1


def test_transaction_not_replayed(spool):
    executions = []

    with pytest.raises(sqlite3.OperationalError):
        with spool.write_connection() as conn:
            executions.append(1)

            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                UPDATE spool_accounting
                SET used_bytes = 123
                WHERE id = 1
            """)

            raise sqlite_error(sqlite3.SQLITE_BUSY)

    assert len(executions) == 1

    with spool.connection() as conn:
        assert conn.execute("""
            SELECT used_bytes
            FROM spool_accounting
            WHERE id = 1
        """).fetchone() == (0,)

        assert conn.execute(
            "PRAGMA integrity_check"
        ).fetchone() == ("ok",)
