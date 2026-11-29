"""Instantánea persistente de los fotogramas de una reserva."""

from contextlib import closing
from datetime import datetime, timezone

import cv2
import numpy as np


class ClipManifest:
    def __init__(self, spool):
        self.spool = spool

        with spool.connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS clip_manifests (
                    event_id TEXT PRIMARY KEY,
                    camera TEXT NOT NULL,
                    session TEXT NOT NULL,
                    start REAL NOT NULL,
                    end REAL NOT NULL
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS clip_manifest_frames (
                    event_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    captured REAL NOT NULL,
                    PRIMARY KEY(event_id, sequence)
                )
            """)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS
                    clip_manifest_order
                ON clip_manifest_frames(
                    event_id, captured, sequence
                )
            """)

    def freeze(self, event_id):
        """Congelar los frames disponibles de una reserva cerrada."""

        with self.spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            row = conn.execute("""
                SELECT camera, session, start, end, state
                FROM reservations
                WHERE event_id=?
            """, (event_id,)).fetchone()

            if row is None:
                raise LookupError("Reserva inexistente")

            camera, session, start, end, state = row

            if state != "SEALED":
                raise ValueError("Reserva no cerrada")

            exists = conn.execute("""
                SELECT 1 FROM clip_manifests
                WHERE event_id=?
            """, (event_id,)).fetchone()

            if exists:
                return False

            conn.execute("""
                INSERT INTO clip_manifests
                VALUES (?, ?, ?, ?, ?)
            """, (
                event_id, camera, session, start, end,
            ))

            conn.execute("""
                INSERT INTO clip_manifest_frames
                    (event_id, sequence, captured)
                SELECT ?, sequence, captured
                FROM frames
                WHERE camera=? AND session=?
                  AND captured BETWEEN ? AND ?
            """, (
                event_id, camera, session, start, end,
            ))

        return True

    def timestamps(self, event_id):
        with self.spool.connection() as conn:
            exists = conn.execute("""
                SELECT 1 FROM clip_manifests
                WHERE event_id=?
            """, (event_id,)).fetchone()

            if not exists:
                raise LookupError("Manifiesto inexistente")

            rows = conn.execute("""
                SELECT captured
                FROM clip_manifest_frames
                WHERE event_id=?
                ORDER BY captured, sequence
            """, (event_id,)).fetchall()

        return [
            datetime.fromtimestamp(
                row[0], tz=timezone.utc
            )
            for row in rows
        ]

    def iter_frames(self, event_id, batch_size=8):
        if not 1 <= batch_size <= 64:
            raise ValueError("Tamaño de lote inválido")

        with self.spool.connection() as conn:
            manifest = conn.execute("""
                SELECT camera, session
                FROM clip_manifests
                WHERE event_id=?
            """, (event_id,)).fetchone()

        if not manifest:
            raise LookupError("Manifiesto inexistente")

        camera, session = manifest
        last = None

        while True:
            with self.spool.connection() as conn:
                sql = """
                    SELECT m.sequence, m.captured, f.jpeg
                    FROM clip_manifest_frames m
                    LEFT JOIN frames f
                      ON f.camera=?
                     AND f.session=?
                     AND f.sequence=m.sequence
                     AND f.captured=m.captured
                    WHERE m.event_id=?
                """

                params = [camera, session, event_id]

                if last is not None:
                    sql += """
                        AND (m.captured, m.sequence) > (?, ?)
                    """
                    params.extend(last)

                sql += """
                    ORDER BY m.captured, m.sequence
                    LIMIT ?
                """

                params.append(batch_size)

                rows = conn.execute(
                    sql, params
                ).fetchall()

            if not rows:
                break

            for sequence, captured, jpeg in rows:
                if jpeg is None:
                    raise RuntimeError(
                        "Fotograma del manifiesto perdido"
                    )

                frame = cv2.imdecode(
                    np.frombuffer(jpeg, dtype=np.uint8),
                    cv2.IMREAD_COLOR,
                )

                if frame is None:
                    raise RuntimeError("JPEG inválido")

                last = (captured, sequence)

                yield {
                    "sequence": sequence,
                    "captured_at": datetime.fromtimestamp(
                        captured, tz=timezone.utc
                    ),
                    "session_id": session,
                    "frame": frame,
                    "synthetic": False,
                }
