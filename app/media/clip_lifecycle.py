"""Ciclo de vida durable de las reservas de video."""

from datetime import timedelta


class ClipLifecycle:
    def __init__(
        self,
        spool,
        pre_seconds=6,
        entry_seconds=60,
        exit_seconds=5,
    ):
        if min(
            pre_seconds,
            entry_seconds,
            exit_seconds,
        ) <= 0:
            raise ValueError("Ventanas inválidas")

        self.spool = spool
        self.pre_seconds = pre_seconds
        self.entry_seconds = entry_seconds
        self.exit_seconds = exit_seconds

    def on_crossing(
        self,
        event_id,
        camera_id,
        session_id,
        track_id,
        direction,
        captured_at,
    ):
        direction = {
            "ENTRADA": "INWARD",
            "SALIDA": "OUTWARD",
        }.get(direction, direction)

        if direction not in ("INWARD", "OUTWARD"):
            raise ValueError("Dirección inválida")

        if not all((event_id, camera_id, session_id)):
            raise ValueError("Identidad incompleta")

        if track_id is None:
            raise ValueError("Track inexistente")

        duration = (
            self.entry_seconds
            if direction == "INWARD"
            else self.exit_seconds
        )

        start = captured_at - timedelta(
            seconds=self.pre_seconds
        )

        end = captured_at + timedelta(
            seconds=duration
        )

        anchor = self.spool._timestamp(captured_at)
        start_ts = self.spool._timestamp(start)
        end_ts = self.spool._timestamp(end)

        with self.spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            existing = conn.execute("""
                SELECT camera, session, track_id,
                       direction, anchor
                FROM reservations
                WHERE event_id=?
            """, (event_id,)).fetchone()

            identity = (
                camera_id,
                session_id,
                int(track_id),
                direction,
                anchor,
            )

            if existing:
                if existing != identity:
                    raise ValueError(
                        "Evento incompatible con reserva"
                    )

                return False

            conn.execute("""
                INSERT INTO reservations (
                    event_id, camera, session,
                    start, end, track_id,
                    direction, anchor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event_id,
                camera_id,
                session_id,
                start_ts,
                end_ts,
                int(track_id),
                direction,
                anchor,
            ))

        return True

    def on_room_entry(
        self,
        camera_id,
        session_id,
        track_id,
        captured_at,
    ):
        instant = self.spool._timestamp(captured_at)

        with self.spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            matches = conn.execute("""
                SELECT event_id
                FROM reservations
                WHERE camera=?
                  AND session=?
                  AND track_id=?
                  AND direction='INWARD'
                  AND state='ACTIVE'
                  AND anchor <= ?
                  AND end >= ?
            """, (
                camera_id,
                session_id,
                int(track_id),
                instant,
                instant,
            )).fetchall()

            # Nunca elegir arbitrariamente entre
            # múltiples candidatos.
            if len(matches) != 1:
                return None

            event_id = matches[0][0]

            conn.execute("""
                UPDATE reservations
                SET end=?,
                    state='SEALED',
                    seal_reason='ROOM_ENTRY'
                WHERE event_id=?
            """, (instant, event_id))

        return event_id

    def advance(self, camera_id, session_id, captured_at):
        instant = self.spool._timestamp(captured_at)

        with self.spool.connection() as conn:
            due = conn.execute("""
                SELECT 1
                FROM reservations
                WHERE state='ACTIVE'
                  AND direction IS NOT NULL
                  AND camera=?
                  AND session=?
                  AND end <= ?
                LIMIT 1
            """, (
                camera_id,
                session_id,
                instant,
            )).fetchone()

        if due is None:
            return 0

        with self.spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            cursor = conn.execute("""
                UPDATE reservations
                SET state='SEALED',
                    seal_reason=CASE
                        WHEN direction='INWARD'
                        THEN 'ROOM_TIMEOUT'
                        ELSE 'EXIT_WINDOW'
                    END
                WHERE state='ACTIVE'
                  AND direction IS NOT NULL
                  AND camera=?
                  AND session=?
                  AND end <= ?
            """, (camera_id, session_id, instant))

            return cursor.rowcount

    def interrupt_session(self, camera_id, session_id):
        """Cerrar reservas de una sesión que no continuará."""
        with self.spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            cursor = conn.execute("""
                UPDATE reservations
                SET state='SEALED',
                    seal_reason='SESSION_INTERRUPTED'
                WHERE camera=?
                  AND session=?
                  AND state='ACTIVE'
            """, (camera_id, session_id))

            return cursor.rowcount

    def recover_interrupted(self):
        """Ejecutar al iniciar, antes de aceptar nuevos frames."""
        with self.spool.write_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")

            cursor = conn.execute("""
                UPDATE reservations
                SET state='SEALED',
                    seal_reason='PROCESS_INTERRUPTED'
                WHERE state='ACTIVE'
            """)

            return cursor.rowcount

    def list_sealed(self):
        """Reservas cerradas pendientes de procesamiento."""
        import sqlite3

        with self.spool.connection() as conn:
            conn.row_factory = sqlite3.Row

            rows = conn.execute("""
                SELECT *
                FROM reservations
                WHERE state='SEALED'
                ORDER BY anchor, event_id
            """).fetchall()

            return [dict(row) for row in rows]


    def reconcile_orphans(self, job_state, event_exists):
        """Ejecutar sin productores ni consumidores activos."""

        result = {
            "preserved": 0,
            "released": 0,
            "errors": 0,
        }

        with self.spool.connection() as conn:
            rows = conn.execute("""
                SELECT event_id
                FROM reservations
                WHERE state IN ('ACTIVE', 'SEALED')
            """).fetchall()

        for (event_id,) in rows:
            try:
                state = job_state(event_id)

                if state is not None:
                    result["preserved"] += 1
                    continue

                exists = event_exists(event_id)

                if exists is True:
                    result["preserved"] += 1
                    continue

                if exists is not False:
                    raise ValueError(
                        "Existencia del evento indeterminada"
                    )

                with self.spool.write_connection() as conn:
                    conn.execute("BEGIN IMMEDIATE")

                    cursor = conn.execute("""
                        UPDATE reservations
                        SET state='RELEASED',
                            seal_reason='ORPHAN_NOT_ADMITTED'
                        WHERE event_id=?
                          AND state IN ('ACTIVE', 'SEALED')
                    """, (event_id,))

                    result["released"] += cursor.rowcount

            except Exception:
                result["errors"] += 1

        return result
