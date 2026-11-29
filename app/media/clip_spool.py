"""Almacenamiento temporal durable de fotogramas comprimidos."""

from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
import os
import sqlite3
import threading
import time
import logging

import cv2
import numpy as np


class ClipSpoolFull(RuntimeError):
    pass


class ClipSpool:
    def __init__(
        self,
        directory,
        max_bytes=512 * 1024**2,
        width=960,
        height=540,
        quality=80,
    ):
        if max_bytes <= 0 or width <= 0 or height <= 0:
            raise ValueError("Configuración inválida")

        if not 1 <= quality <= 100:
            raise ValueError("Calidad JPEG inválida")

        self.directory = Path(directory)
        self.directory.mkdir(
            mode=0o700,
            parents=True,
            exist_ok=True,
        )

        if self.directory.stat().st_mode & 0o077:
            raise PermissionError(
                "El directorio debe ser privado"
            )

        self.path = self.directory / "frames.db"
        self._write_lock = threading.Lock()
        self._keeper_lock = threading.Lock()
        self._wal_keeper = None
        self.max_bytes = max_bytes
        self.width = width
        self.height = height
        self.quality = quality

        if not self.path.exists():
            self.path.touch(
                mode=0o600,
                exist_ok=False,
            )

        if self.path.stat().st_mode & 0o077:
            raise PermissionError(
                "La base debe ser privada"
            )

        with self.write_connection() as conn:
            mode = conn.execute(
                "PRAGMA journal_mode=WAL"
            ).fetchone()[0]

            if mode.lower() != "wal":
                raise RuntimeError(
                    "No se pudo activar WAL multimedia"
                )

        with self.write_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS frames (
                    camera TEXT NOT NULL,
                    session TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    captured REAL NOT NULL,
                    jpeg BLOB NOT NULL,
                    PRIMARY KEY(camera, session, sequence)
                )
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS frames_time
                ON frames(camera, session, captured)
            """)


        with self.write_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS reservations (
                    event_id TEXT PRIMARY KEY,
                    camera TEXT NOT NULL,
                    session TEXT NOT NULL,
                    start REAL NOT NULL,
                    end REAL NOT NULL,
                    state TEXT NOT NULL DEFAULT 'ACTIVE',
                    CHECK(end >= start),
                    CHECK(state IN (
                        'ACTIVE', 'SEALED', 'RELEASED'
                    ))
                )
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS reservations_window
                ON reservations(camera, session, state, start, end)
            """)


        self._migrate_reservations()
        self._migrate_storage_accounting()

    def _migrate_storage_accounting(self):
        with self.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            conn.execute("""
                CREATE INDEX IF NOT EXISTS frames_camera_time
                ON frames(camera, captured)
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS spool_accounting (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    used_bytes INTEGER NOT NULL CHECK(used_bytes >= 0),
                    frame_count INTEGER NOT NULL CHECK(frame_count >= 0)
                )
            """)

            conn.execute("""
                INSERT OR IGNORE INTO spool_accounting
                SELECT 1, COALESCE(SUM(length(jpeg)), 0), COUNT(*)
                FROM frames
            """)

            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS spool_frame_insert
                AFTER INSERT ON frames
                BEGIN
                    UPDATE spool_accounting
                    SET used_bytes = used_bytes + length(NEW.jpeg),
                        frame_count = frame_count + 1
                    WHERE id = 1;
                END
            """)

            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS spool_frame_delete
                AFTER DELETE ON frames
                BEGIN
                    UPDATE spool_accounting
                    SET used_bytes = used_bytes - length(OLD.jpeg),
                        frame_count = frame_count - 1
                    WHERE id = 1;
                END
            """)

            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS spool_frame_update
                AFTER UPDATE OF jpeg ON frames
                BEGIN
                    UPDATE spool_accounting
                    SET used_bytes = used_bytes
                        - length(OLD.jpeg) + length(NEW.jpeg)
                    WHERE id = 1;
                END
            """)

    def _migrate_reservations(self):
        with self.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            columns = {
                row[1] for row in conn.execute(
                    "PRAGMA table_info(reservations)"
                )
            }

            additions = {
                "track_id": "INTEGER",
                "direction": "TEXT",
                "anchor": "REAL",
                "seal_reason": "TEXT",
            }

            for name, definition in additions.items():
                if name not in columns:
                    conn.execute(
                        f"ALTER TABLE reservations "
                        f"ADD COLUMN {name} {definition}"
                    )

    @staticmethod
    def _is_transient_lock(exc):
        code = getattr(exc, "sqlite_errorcode", None)

        return (
            isinstance(exc, sqlite3.OperationalError)
            and isinstance(code, int)
            and (code & 0xFF) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            )
        )

    def _open_connection(self):
        started = time.monotonic()
        deadline = started + 10.0
        delay = 0.025
        attempts = 0

        while True:
            conn = None
            attempts += 1

            try:
                remaining = deadline - time.monotonic()

                conn = sqlite3.connect(
                    self.path,
                    timeout=max(0.001, min(0.25, remaining)),
                )

                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("PRAGMA secure_delete=ON")

                # Conservar el timeout normal de las transacciones.
                conn.execute("PRAGMA busy_timeout=5000")

                if attempts > 1:
                    logging.getLogger(__name__).warning(
                        "clip_connection_recovered "
                        "attempts=%d thread=%s elapsed_ms=%.2f",
                        attempts,
                        threading.current_thread().name,
                        (time.monotonic() - started) * 1000,
                    )

                return conn

            except BaseException as exc:
                if conn is not None:
                    conn.close()

                remaining = deadline - time.monotonic()

                if (
                    not self._is_transient_lock(exc)
                    or remaining <= 0
                ):
                    if self._is_transient_lock(exc):
                        logging.getLogger(__name__).exception(
                            "clip_connection_exhausted "
                            "attempts=%d thread=%s elapsed_ms=%.2f",
                            attempts,
                            threading.current_thread().name,
                            (time.monotonic() - started) * 1000,
                        )
                    raise

                time.sleep(min(delay, remaining))
                delay = min(delay * 2, 0.25)

    def start_wal_keeper(self):
        """Mantener abierto WAL durante la ejecución."""
        with self._keeper_lock:
            if self._wal_keeper is not None:
                return False

            conn = self._open_connection()

            try:
                mode = conn.execute(
                    "PRAGMA journal_mode"
                ).fetchone()[0]

                if mode.lower() != "wal":
                    raise RuntimeError(
                        "WAL multimedia no disponible"
                    )

                if conn.in_transaction:
                    raise RuntimeError(
                        "Keeper con transacción activa"
                    )

            except BaseException:
                conn.close()
                raise

            self._wal_keeper = conn

            logging.getLogger(__name__).info(
                "clip_wal_keeper_started"
            )

            return True

    def stop_wal_keeper(self):
        """Cerrar únicamente después de detener los usuarios."""
        with self._keeper_lock:
            if self._wal_keeper is None:
                return False

            self._wal_keeper.close()
            self._wal_keeper = None

            logging.getLogger(__name__).info(
                "clip_wal_keeper_stopped"
            )

            return True

    @contextmanager
    def connection(self):
        with closing(self._open_connection()) as conn, conn:
            yield conn

    @contextmanager
    def write_connection(self):
        """Serializar escrituras sin bloquear lectores WAL."""
        with self._write_lock:
            with self.connection() as conn:
                yield conn

    @staticmethod
    def _timestamp(value):
        if value.tzinfo is None:
            raise ValueError(
                "Timestamp sin zona horaria"
            )
        return value.timestamp()

    def _prepare_frame(
        self,
        camera_id,
        session_id,
        sequence,
        captured_at,
        frame,
    ):
        if not camera_id or not session_id:
            raise ValueError("Identidad incompleta")

        captured = self._timestamp(captured_at)

        if (
            not isinstance(frame, np.ndarray)
            or frame.size == 0
            or frame.ndim != 3
            or frame.shape[2] != 3
            or frame.dtype != np.uint8
        ):
            raise ValueError("Fotograma inválido")

        resized = cv2.resize(
            frame,
            (self.width, self.height),
            interpolation=cv2.INTER_AREA,
        )

        ok, encoded = cv2.imencode(
            ".jpg",
            resized,
            [cv2.IMWRITE_JPEG_QUALITY, self.quality],
        )

        if not ok:
            raise RuntimeError("Compresión JPEG fallida")

        payload = encoded.tobytes()

        return (
            camera_id,
            session_id,
            sequence,
            captured,
            payload,
        )

    def add_frame(
        self, camera_id, session_id,
        sequence, captured_at, frame,
    ):
        return self.add_frames([
            (
                camera_id,
                session_id,
                sequence,
                captured_at,
                frame,
            )
        ])[0]

    def add_frames(self, items):
        items = list(items)

        if not 1 <= len(items) <= 16:
            raise ValueError("Lote inválido")

        prepared = [
            self._prepare_frame(*item)
            for item in items
        ]

        results = []

        with self.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            used = conn.execute(
                """SELECT used_bytes
                   FROM spool_accounting
                   WHERE id=1"""
            ).fetchone()[0]

            for item in prepared:
                camera, session, sequence, captured, payload = item

                exists = conn.execute(
                    """SELECT 1 FROM frames
                       WHERE camera=? AND session=?
                         AND sequence=?""",
                    (camera, session, sequence),
                ).fetchone()

                if exists:
                    results.append(False)
                    continue

                if used + len(payload) > self.max_bytes:
                    raise ClipSpoolFull(
                        "Cuota temporal agotada"
                    )

                conn.execute(
                    """INSERT INTO frames
                       VALUES (?, ?, ?, ?, ?)""",
                    item,
                )

                used += len(payload)
                results.append(True)

        return results

    def get_frames(
        self,
        camera_id,
        session_id,
        start,
        end,
    ):
        from datetime import timezone

        start_ts = self._timestamp(start)
        end_ts = self._timestamp(end)

        if end_ts < start_ts:
            raise ValueError("Ventana inválida")

        with self.connection() as conn:
            cursor = conn.execute(
                """SELECT sequence, captured, jpeg
                   FROM frames
                   WHERE camera=? AND session=?
                   AND captured BETWEEN ? AND ?
                   ORDER BY captured, sequence""",
                (
                    camera_id,
                    session_id,
                    start_ts,
                    end_ts,
                ),
            )

            for sequence, captured, jpeg in cursor:
                frame = cv2.imdecode(
                    np.frombuffer(jpeg, dtype=np.uint8),
                    cv2.IMREAD_COLOR,
                )

                if frame is None:
                    raise RuntimeError(
                        "Fotograma almacenado inválido"
                    )

                yield {
                    "sequence": sequence,
                    "captured_at": datetime.fromtimestamp(
                        captured, tz=timezone.utc
                    ),
                    "session_id": session_id,
                    "frame": frame,
                }


    def get_timestamps(
        self, camera_id, session_id, start, end
    ):
        from datetime import timezone

        start_ts = self._timestamp(start)
        end_ts = self._timestamp(end)

        if end_ts < start_ts:
            raise ValueError("Ventana inválida")

        with self.connection() as conn:
            rows = conn.execute("""
                SELECT captured
                FROM frames
                WHERE camera=? AND session=?
                  AND captured BETWEEN ? AND ?
                ORDER BY captured, sequence
            """, (
                camera_id, session_id,
                start_ts, end_ts,
            )).fetchall()

        return [
            datetime.fromtimestamp(
                row[0], tz=timezone.utc
            )
            for row in rows
        ]

    def iter_frames(
        self,
        camera_id,
        session_id,
        start,
        end,
        batch_size=8,
    ):
        from datetime import timezone

        if not 1 <= batch_size <= 64:
            raise ValueError("Tamaño de lote inválido")

        start_ts = self._timestamp(start)
        end_ts = self._timestamp(end)

        if end_ts < start_ts:
            raise ValueError("Ventana inválida")

        last = None

        while True:
            with self.connection() as conn:
                sql = """
                    SELECT sequence, captured, jpeg
                    FROM frames
                    WHERE camera=? AND session=?
                      AND captured BETWEEN ? AND ?
                """

                params = [
                    camera_id, session_id,
                    start_ts, end_ts,
                ]

                if last is not None:
                    sql += """
                        AND (captured, sequence) > (?, ?)
                    """
                    params.extend(last)

                sql += """
                    ORDER BY captured, sequence
                    LIMIT ?
                """

                params.append(batch_size)

                rows = conn.execute(
                    sql, params
                ).fetchall()

            if not rows:
                break

            for sequence, captured, jpeg in rows:
                frame = cv2.imdecode(
                    np.frombuffer(jpeg, dtype=np.uint8),
                    cv2.IMREAD_COLOR,
                )

                if frame is None:
                    raise RuntimeError(
                        "Fotograma almacenado inválido"
                    )

                last = (captured, sequence)

                yield {
                    "sequence": sequence,
                    "captured_at": datetime.fromtimestamp(
                        captured, tz=timezone.utc
                    ),
                    "session_id": session_id,
                    "frame": frame,
                }

    def stats(self):
        with self.connection() as conn:
            count, size = conn.execute(
                """SELECT frame_count, used_bytes
                   FROM spool_accounting
                   WHERE id=1"""
            ).fetchone()

        return {
            "frames": count,
            "bytes": size,
            "max_bytes": self.max_bytes,
            "database_bytes": os.path.getsize(self.path),
        }

    def reserve(
        self,
        event_id,
        camera_id,
        session_id,
        start,
        end,
    ):
        if not all((event_id, camera_id, session_id)):
            raise ValueError("Identidad incompleta")

        start_ts = self._timestamp(start)
        end_ts = self._timestamp(end)

        if end_ts <= start_ts:
            raise ValueError("Ventana inválida")

        with self.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            existing = conn.execute(
                """SELECT camera, session, start, end, state
                   FROM reservations WHERE event_id=?""",
                (event_id,),
            ).fetchone()

            if existing:
                if existing[:3] != (
                    camera_id, session_id, start_ts
                ):
                    raise ValueError(
                        "Identidad de reserva incompatible"
                    )

                if (
                    existing[4] == "ACTIVE"
                    and existing[3] != end_ts
                ):
                    raise ValueError(
                        "Ventana de reserva incompatible"
                    )

                return False

            conn.execute(
                """INSERT INTO reservations
                   (event_id, camera, session, start, end)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    event_id,
                    camera_id,
                    session_id,
                    start_ts,
                    end_ts,
                ),
            )

        return True

    def get_reservation(self, event_id):
        with self.connection() as conn:
            conn.row_factory = sqlite3.Row

            row = conn.execute(
                """SELECT * FROM reservations
                   WHERE event_id=?""",
                (event_id,),
            ).fetchone()

            return dict(row) if row else None

    def seal(self, event_id, end):
        end_ts = self._timestamp(end)

        with self.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            row = conn.execute(
                """SELECT start, end, state
                   FROM reservations WHERE event_id=?""",
                (event_id,),
            ).fetchone()

            if not row:
                raise LookupError("Reserva inexistente")

            start_ts, original_end, state = row

            if state == "SEALED" and end_ts == original_end:
                return False

            if state != "ACTIVE":
                raise ValueError("Reserva no activa")

            if not start_ts < end_ts <= original_end:
                raise ValueError("Final fuera de ventana")

            conn.execute(
                """UPDATE reservations
                   SET end=?, state='SEALED'
                   WHERE event_id=?""",
                (end_ts, event_id),
            )

        return True

    def release(self, event_id):
        with self.write_connection() as conn:
            cursor = conn.execute(
                """UPDATE reservations
                   SET state='RELEASED'
                   WHERE event_id=? AND state='SEALED'""",
                (event_id,),
            )

            return bool(cursor.rowcount)

    def prune(self, before):
        cutoff = self._timestamp(before)

        with self.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            cursor = conn.execute(
                """DELETE FROM frames
                   WHERE captured < ?
                   AND NOT EXISTS (
                       SELECT 1 FROM reservations r
                       WHERE r.camera=frames.camera
                       AND r.session=frames.session
                       AND r.state IN ('ACTIVE', 'SEALED')
                       AND frames.captured
                           BETWEEN r.start AND r.end
                   )""",
                (cutoff,),
            )

            return cursor.rowcount
