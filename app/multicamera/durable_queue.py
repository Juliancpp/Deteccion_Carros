"""Single-runner SQLite inbox. Commit is the durability boundary."""

from contextlib import closing, contextmanager
from dataclasses import fields
from datetime import datetime
import fcntl
import io
import json
import os
from pathlib import Path
import queue
import sqlite3
import threading
import logging
import time

import numpy as np

from .event_candidate import EventCandidate


logger = logging.getLogger(__name__)


class DurableEventQueue:
    def __init__(self, directory, buffer, max_bytes=512 * 1024**2, max_jobs=128):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.stat().st_mode & 0o077:
            raise PermissionError("El directorio de la cola debe ser privado")
        self.buffer = buffer
        self.max_bytes = max_bytes
        self.max_jobs = max_jobs
        self._write_lock = threading.Lock()
        self.path = self.directory / "crossings.db"
        self.lock = (self.directory / "runner.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not self.path.exists():
                self.path.touch(mode=0o600, exist_ok=False)
            with self.connection() as c:
                c.execute("""CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, state TEXT NOT NULL, ready REAL NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0, error TEXT, payload BLOB)""")
                c.execute("CREATE INDEX IF NOT EXISTS ready_jobs ON jobs(state,ready)")
                c.execute("CREATE INDEX IF NOT EXISTS unfinished_jobs ON jobs(id) WHERE payload IS NOT NULL")
                c.execute("UPDATE jobs SET state='pending' WHERE state='processing'")
        except BaseException:
            self.lock.close()
            raise

    @staticmethod
    def _is_transient_lock(exc):
        code = getattr(exc, "sqlite_errorcode", None)
        return (
            isinstance(exc, sqlite3.OperationalError)
            and isinstance(code, int)
            and (code & 0xff) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            )
        )

    def _open_connection(self, *, readonly=False):
        started = time.monotonic()
        deadline = started + 10.0
        delay = 0.025
        attempts = 0

        while True:
            attempts += 1
            conn = None

            try:
                remaining = deadline - time.monotonic()
                timeout = max(0.001, min(0.25, remaining))

                if readonly:
                    conn = sqlite3.connect(
                        self.path.resolve().as_uri() + "?mode=ro",
                        uri=True,
                        timeout=timeout,
                    )
                    conn.execute("PRAGMA query_only=ON")
                else:
                    conn = sqlite3.connect(
                        self.path,
                        timeout=timeout,
                    )
                    conn.execute("PRAGMA synchronous=FULL")
                    conn.execute("PRAGMA secure_delete=ON")

                conn.execute("PRAGMA busy_timeout=5000")

                if attempts > 1:
                    logger.warning(
                        "durable_queue_connection_recovered "
                        "readonly=%s attempts=%s elapsed_ms=%.2f",
                        readonly,
                        attempts,
                        (time.monotonic() - started) * 1000,
                    )

                return conn

            except BaseException as exc:
                if conn is not None:
                    conn.close()

                if not self._is_transient_lock(exc):
                    raise

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    logger.error(
                        "durable_queue_connection_exhausted "
                        "readonly=%s attempts=%s",
                        readonly,
                        attempts,
                    )
                    raise

                time.sleep(min(delay, remaining))
                delay = min(delay * 2, 0.25)

    @contextmanager
    def connection(self):
        # Serialize local writers through transaction commit/rollback.
        with self._write_lock:
            with closing(self._open_connection()) as c, c:
                yield c

    @contextmanager
    def read_connection(self):
        # Monitoring cannot modify the durable inbox.
        with closing(self._open_connection(readonly=True)) as c:
            yield c

    def completed_ids(self):
        with self.read_connection() as c:
            return tuple(
                row[0] for row in c.execute(
                    "SELECT id FROM jobs WHERE state='completed'"
                )
            )

    def close(self):
        self.lock.close()

    def put_nowait(self, event):
        with self.connection() as c:
            if c.execute("SELECT 1 FROM jobs WHERE id=?", (event.event_id,)).fetchone():
                return
        if event.frame is None:
            raise ValueError("Cruce sin fotograma")
        meta = {
            f.name: getattr(event, f.name) for f in fields(event) if f.name not in ("frame", "saved_frames")
        }
        meta.update(occurred_at=event.occurred_at.isoformat(), captured_at=event.captured_at.isoformat())
        arrays = {"crossing": event.frame}
        frames = []
        for i, item in enumerate(
            self.buffer.best(event.camera_id, event.track_id, limit=5, session_id=event.session_id)
        ):
            arrays[f"f{i}"] = item.frame
            frames.append(
                dict(
                    bbox=item.bbox,
                    frame_score=item.score,
                    source_sequence=item.source_sequence,
                    captured_at=item.captured_at.isoformat(),
                )
            )
        stream = io.BytesIO()
        np.savez(stream, metadata=json.dumps([meta, frames]), **arrays)
        payload = stream.getvalue()
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM jobs WHERE id=?", (event.event_id,)).fetchone():
                return
            count, size = c.execute(
                "SELECT count(*),coalesce(sum(length(payload)),0) FROM jobs WHERE payload IS NOT NULL"
            ).fetchone()
            if count >= self.max_jobs or size + len(payload) > self.max_bytes:
                raise queue.Full
            c.execute("INSERT INTO jobs(id,state,payload) VALUES(?,'pending',?)", (event.event_id, payload))

    def get(self, timeout=None):
        deadline = time.monotonic() + (timeout or 0)
        while True:
            with self.connection() as c:
                row = c.execute(
                    "SELECT id,payload FROM jobs WHERE state='pending' AND ready<=? ORDER BY ready,rowid LIMIT 1",
                    (time.time(),),
                ).fetchone()
                if row:
                    if not c.execute(
                        "UPDATE jobs SET state='processing',attempts=attempts+1 WHERE id=? AND state='pending'",
                        (row[0],),
                    ).rowcount:
                        row = None
            if row:
                try:
                    with np.load(io.BytesIO(row[1]), allow_pickle=False) as data:
                        meta, frames = json.loads(str(data["metadata"]))
                        for key in ("captured_at", "occurred_at"):
                            meta[key] = datetime.fromisoformat(meta[key])
                        for i, frame in enumerate(frames):
                            frame.update(
                                frame=data[f"f{i}"], captured_at=datetime.fromisoformat(frame["captured_at"])
                            )
                        return EventCandidate(**meta, frame=data["crossing"], saved_frames=tuple(frames))
                except Exception as exc:
                    self.finish(row[0], type(exc).__name__)
                    raise
            if time.monotonic() >= deadline:
                raise queue.Empty
            time.sleep(min(0.025, max(0, deadline - time.monotonic())))

    def finish(self, key, error=None):
        with self.connection() as c:
            if error is None:
                c.execute("UPDATE jobs SET state='completed',payload=NULL,error=NULL WHERE id=?", (key,))
            else:
                c.execute(
                    """UPDATE jobs SET state=CASE WHEN attempts>=4 THEN 'failed' ELSE 'pending' END,
                          ready=?+attempts,error=? WHERE id=?""",
                    (time.time(), error, key),
                )

    def qsize(self):
        with self.read_connection() as c:
            return c.execute("SELECT count(*) FROM jobs WHERE state='pending'").fetchone()[0]

    def empty(self):
        return self.qsize() == 0

    def retry_failed(self):
        with self.connection() as c:
            return c.execute(
                "UPDATE jobs SET state='pending',attempts=0,ready=0 WHERE state='failed' AND payload IS NOT NULL"
            ).rowcount

    def stats(self):
        with self.read_connection() as c:
            return dict(c.execute("SELECT state,count(*) FROM jobs GROUP BY state"))

    def get_job_state(self, event_id):
        """Consultar admisión sin cargar imágenes ni modificar el evento."""
        with self.read_connection() as c:
            row = c.execute(
                "SELECT state FROM jobs WHERE id=?",
                (event_id,),
            ).fetchone()

            return row[0] if row else None
