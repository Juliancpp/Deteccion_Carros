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
import time

import numpy as np

from .event_candidate import EventCandidate


class DurableEventQueue:
    def __init__(self, directory, buffer, max_bytes=512 * 1024**2, max_jobs=128):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.stat().st_mode & 0o077:
            raise PermissionError("El directorio de la cola debe ser privado")
        self.buffer = buffer
        self.max_bytes = max_bytes
        self.max_jobs = max_jobs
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

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as c, c:
            c.execute("PRAGMA synchronous=FULL")
            c.execute("PRAGMA secure_delete=ON")
            yield c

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
        with self.connection() as c:
            return c.execute("SELECT count(*) FROM jobs WHERE state='pending'").fetchone()[0]

    def empty(self):
        return self.qsize() == 0

    def retry_failed(self):
        with self.connection() as c:
            return c.execute(
                "UPDATE jobs SET state='pending',attempts=0,ready=0 WHERE state='failed' AND payload IS NOT NULL"
            ).rowcount

    def stats(self):
        with self.connection() as c:
            return dict(c.execute("SELECT state,count(*) FROM jobs GROUP BY state"))
