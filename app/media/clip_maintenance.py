"""Mantenimiento periódico del almacenamiento multimedia."""

import logging
import shutil
import threading
from datetime import datetime, timezone


logger = logging.getLogger(__name__)


class ClipMaintenance:
    def __init__(
        self,
        spool,
        retention_seconds=120,
        interval_seconds=5,
        min_free_bytes=1024**3,
    ):
        if retention_seconds < 90:
            raise ValueError("Retención insuficiente")

        if interval_seconds <= 0 or min_free_bytes <= 0:
            raise ValueError("Configuración inválida")

        self.spool = spool
        self.retention_seconds = retention_seconds
        self.interval_seconds = interval_seconds
        self.min_free_bytes = min_free_bytes

        self.stop_event = threading.Event()
        self.thread = None

        self.deleted_frames = 0
        self.errors = 0
        self.low_disk = False

    def run_once(self):
        with self.spool.connection() as conn:
            watermarks = conn.execute("""
                SELECT camera, MAX(captured)
                FROM frames
                GROUP BY camera
            """).fetchall()

        deleted = 0

        for _ in range(8):
            if self.stop_event.is_set() or not watermarks:
                break

            batch_deleted = 0

            with self.spool.write_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")

                for camera, latest in watermarks:
                    cutoff = latest - self.retention_seconds

                    cursor = conn.execute("""
                        DELETE FROM frames
                        WHERE rowid IN (
                            SELECT f.rowid
                            FROM frames f
                            WHERE f.camera=?
                              AND f.captured < ?
                              AND NOT EXISTS (
                                  SELECT 1
                                  FROM reservations r
                                  WHERE r.camera=f.camera
                                    AND r.session=f.session
                                    AND r.state IN (
                                        'ACTIVE', 'SEALED'
                                    )
                                    AND f.captured
                                        BETWEEN r.start AND r.end
                              )
                            ORDER BY f.captured
                            LIMIT 16
                        )
                    """, (camera, cutoff))

                    batch_deleted += cursor.rowcount

            # Contabilizar únicamente transacciones confirmadas.
            deleted += batch_deleted
            self.deleted_frames += batch_deleted

            if batch_deleted == 0:
                break

            if self.stop_event.wait(0.02):
                break

        free = shutil.disk_usage(
            self.spool.directory
        ).free

        self.low_disk = free < self.min_free_bytes

        if self.low_disk:
            logger.error(
                "clip_storage_low_disk free_bytes=%s",
                free,
            )

        return deleted

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                self.errors += 1
                logger.exception("clip_maintenance_failed")

            self.stop_event.wait(self.interval_seconds)

    def start(self):
        if self.thread and self.thread.is_alive():
            return False

        self.stop_event.clear()

        self.thread = threading.Thread(
            target=self._run,
            name="clip-maintenance",
            daemon=True,
        )

        self.thread.start()
        return True

    def stop(self, timeout=15):
        self.stop_event.set()

        if self.thread:
            self.thread.join(timeout)

        return not (
            self.thread and self.thread.is_alive()
        )

    def stats(self):
        return {
            "deleted_frames": self.deleted_frames,
            "errors": self.errors,
            "low_disk": self.low_disk,
            "free_bytes": shutil.disk_usage(
                self.spool.directory
            ).free,
            **self.spool.stats(),
        }

    def prune_closed_session(self, camera_id, session_id):
        """Eliminar frames libres de una sesión finalizada."""

        with self.spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            cursor = conn.execute("""
                DELETE FROM frames
                WHERE camera=?
                  AND session=?
                  AND NOT EXISTS (
                    SELECT 1 FROM reservations r
                    WHERE r.camera=frames.camera
                      AND r.session=frames.session
                      AND r.state IN ('ACTIVE', 'SEALED')
                      AND frames.captured
                          BETWEEN r.start AND r.end
                  )
            """, (camera_id, session_id))

            return cursor.rowcount
