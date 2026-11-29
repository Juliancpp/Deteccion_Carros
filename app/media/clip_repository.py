"""Persistencia transaccional de resultados multimedia."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import sqlite3


class ClipRepository:
    def __init__(self, db_path):
        self.db_path = Path(db_path)

        if not self.db_path.is_file():
            raise FileNotFoundError(self.db_path)

        with self.connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS hotel_clip_results (
                    event_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    path TEXT,
                    coverage_json TEXT NOT NULL,
                    video_json TEXT,
                    sha256 TEXT,
                    committed_at TEXT NOT NULL,
                    FOREIGN KEY(event_id)
                        REFERENCES hotel_vehicle_events(event_id)
                )
            """)

    @contextmanager
    def connection(self):
        with closing(
            sqlite3.connect(self.db_path, timeout=10)
        ) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            yield conn

    def get_event(self, event_id):
        with self.connection() as conn:
            row = conn.execute("""
                SELECT *
                FROM hotel_vehicle_events
                WHERE event_id=?
            """, (event_id,)).fetchone()

            return dict(row) if row else None

    def get_result(self, event_id):
        with self.connection() as conn:
            row = conn.execute("""
                SELECT *
                FROM hotel_clip_results
                WHERE event_id=?
            """, (event_id,)).fetchone()

            if row is None:
                return None

            result = dict(row)

            result["coverage"] = json.loads(
                result.pop("coverage_json")
            )

            video = result.pop("video_json")

            result["video"] = (
                json.loads(video) if video else None
            )

            return result

    @staticmethod
    def file_hash(path):
        digest = hashlib.sha256()

        with Path(path).open("rb") as file:
            for chunk in iter(
                lambda: file.read(1024 * 1024), b""
            ):
                digest.update(chunk)

        return digest.hexdigest()

    def commit_result(
        self,
        event_id,
        status,
        reason,
        path,
        coverage,
        video,
    ):
        if status not in {
            "READY", "PARTIAL", "FAILED"
        }:
            raise ValueError("Estado inválido")

        if status == "FAILED":
            if path is not None or video is not None:
                raise ValueError("Resultado incompatible")

            sha256 = None

        else:
            if not path or not video:
                raise ValueError("Evidencia incompleta")

            if not Path(path).is_file():
                raise FileNotFoundError(path)

            if Path(path).stat().st_size == 0:
                raise ValueError("Video vacío")

            sha256 = self.file_hash(path)

        coverage_json = json.dumps(
            coverage,
            sort_keys=True,
            allow_nan=False,
        )

        video_json = (
            json.dumps(
                video,
                sort_keys=True,
                allow_nan=False,
            )
            if video is not None
            else None
        )

        now = datetime.now(
            timezone.utc
        ).isoformat()

        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            event = conn.execute("""
                SELECT clip_status, clip_path,
                       review_required
                FROM hotel_vehicle_events
                WHERE event_id=?
            """, (event_id,)).fetchone()

            if event is None:
                raise LookupError("Evento inexistente")

            existing = conn.execute("""
                SELECT status, reason, path,
                       coverage_json, video_json, sha256
                FROM hotel_clip_results
                WHERE event_id=?
            """, (event_id,)).fetchone()

            identity = (
                status, reason, path,
                coverage_json, video_json, sha256,
            )

            if existing is not None:
                if tuple(existing) != identity:
                    raise ValueError(
                        "Resultado previo incompatible"
                    )

                if (
                    event["clip_status"] != status
                    or event["clip_path"] != path
                ):
                    raise RuntimeError(
                        "Resultado y evento inconsistentes"
                    )

                return False

            if event["clip_status"] != "PENDING":
                raise ValueError(
                    "El evento no espera evidencia"
                )

            conn.execute("""
                INSERT INTO hotel_clip_results (
                    event_id, status, reason, path,
                    coverage_json, video_json,
                    sha256, committed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event_id,
                *identity,
                now,
            ))

            cursor = conn.execute("""
                UPDATE hotel_vehicle_events
                SET clip_status=?,
                    clip_path=?,
                    clip_error=?,
                    review_required=CASE
                        WHEN ? IN ('PARTIAL', 'FAILED')
                        THEN 1
                        ELSE review_required
                    END
                WHERE event_id=?
                  AND clip_status='PENDING'
            """, (
                status,
                path,
                None if status == "READY" else reason,
                status,
                event_id,
            ))

            if cursor.rowcount != 1:
                raise RuntimeError(
                    "Actualización no confirmada"
                )

            if status in {"PARTIAL", "FAILED"}:
                case = conn.execute(
                    "SELECT id FROM visit_cases WHERE id=?",
                    (event_id,),
                ).fetchone()

                if case is not None:
                    conn.execute(
                        "UPDATE visit_cases SET review=1 WHERE id=?",
                        (event_id,),
                    )

                    owner = conn.execute(
                        """
                        SELECT entry_event_id
                        FROM visit_links
                        WHERE exit_event_id=?
                          AND revoked_at IS NULL
                        """,
                        (event_id,),
                    ).fetchone()

                    visit_id = (
                        owner["entry_event_id"]
                        if owner else event_id
                    )

                    from app.hotel import visits

                    visits.record(
                        conn,
                        visit_id,
                        "EVIDENCIA_VIDEO_INCOMPLETA",
                        "system:durable_clip",
                        event_id=event_id,
                        status=status,
                        reason=reason,
                    )

            conn.execute("""
                INSERT INTO hotel_event_audit (
                    event_id, changed_at, changed_by,
                    field_name, old_value,
                    new_value, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                event_id,
                now,
                "system:durable_clip",
                "clip_status",
                event["clip_status"],
                status,
                reason,
            ))

        return True
