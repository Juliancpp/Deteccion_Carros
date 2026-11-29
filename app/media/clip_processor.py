"""Procesamiento recuperable de reservas de video."""

from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import math
import threading
import uuid

from app.media.clip_result import evaluate_clip
from app.media.clip_timeline import stream_timeline
from app.media.clip_publish import publish_stream


class DurableClipProcessor:
    def __init__(
        self,
        spool,
        manifest,
        writer,
        repository,
        clips_dir,
        fps=5,
        width=960,
        height=540,
    ):
        self.spool = spool
        self.manifest = manifest
        self.writer = writer
        self.repository = repository
        self.clips_dir = Path(clips_dir)
        self.fps = fps
        self.width = width
        self.height = height
        self.lock = threading.Lock()

    def output_path(self, reservation):
        camera = reservation["camera"]

        if camera not in {"A1", "A5"}:
            raise ValueError("Cámara inválida")

        anchor = datetime.fromtimestamp(
            reservation["anchor"],
            tz=timezone.utc,
        )

        name = uuid.uuid5(
            uuid.NAMESPACE_URL,
            "hotel-durable-clip:" + reservation["event_id"],
        ).hex + ".mp4"

        return (
            self.clips_dir
            / camera
            / anchor.date().isoformat()
            / name
        )

    def process(self, event_id):
        with self.lock:
            return self._process(event_id)

    def _process(self, event_id):
        reservation = self.spool.get_reservation(
            event_id
        )

        if reservation is None:
            raise LookupError("Reserva inexistente")

        if reservation["state"] == "RELEASED":
            return "ALREADY_RELEASED"

        if reservation["state"] != "SEALED":
            return "WAITING_RESERVATION"

        event = self.repository.get_event(event_id)

        if event is None:
            return "WAITING_EVENT"

        get_result = getattr(
            self.repository, "get_result", None
        )

        committed = (
            get_result(event_id)
            if get_result is not None
            else None
        )

        if committed is not None:
            if committed["status"] != event["clip_status"]:
                raise RuntimeError(
                    "Estado confirmado inconsistente"
                )

            if committed["path"] != event["clip_path"]:
                raise RuntimeError(
                    "Ruta confirmada inconsistente"
                )

            if committed["status"] != "FAILED":
                target = Path(committed["path"])

                if not target.is_file():
                    raise RuntimeError(
                        "Evidencia confirmada inexistente"
                    )

                actual_hash = self.repository.file_hash(
                    target
                )

                if actual_hash != committed["sha256"]:
                    raise RuntimeError(
                        "Integridad de evidencia comprometida"
                    )

            if not self.spool.release(event_id):
                raise RuntimeError(
                    "No se pudo liberar la reserva"
                )

            return committed["status"]

        checkpoint = self.writer.checkpoint()

        if not self.writer.wait_until(
            checkpoint, timeout=10
        ):
            return "WAITING_WRITER"

        self.manifest.freeze(event_id)

        timestamps = self.manifest.timestamps(
            event_id
        )

        result = evaluate_clip(
            reservation,
            (
                {"captured_at": timestamp}
                for timestamp in timestamps
            ),
            fps=self.fps,
        )

        coverage = asdict(result.coverage)

        if result.status == "FAILED":
            self.repository.commit_result(
                event_id=event_id,
                status="FAILED",
                reason=result.reason,
                path=None,
                coverage=coverage,
                video=None,
            )

            if not self.spool.release(event_id):
                raise RuntimeError(
                    "No se pudo liberar la reserva"
                )

            return "FAILED"

        start = datetime.fromtimestamp(
            reservation["start"],
            tz=timezone.utc,
        )

        end = datetime.fromtimestamp(
            reservation["end"],
            tz=timezone.utc,
        )

        expected = math.ceil(
            (end - start).total_seconds()
            * self.fps
        )

        target = self.output_path(reservation)

        frames = stream_timeline(
            self.manifest.iter_frames(event_id),
            start,
            end,
            fps=self.fps,
            width=self.width,
            height=self.height,
        )

        metadata = {
            "camera_id": reservation["camera"],
            "event_type": event.get("event_type"),
            "plate": event.get("plate"),
            "room_number": event.get("room_number"),
            "track_id": reservation["track_id"],
        }

        verified, stats = publish_stream(
            frames,
            metadata,
            target,
            expected_frames=expected,
            fps=self.fps,
            width=self.width,
            height=self.height,
        )

        if (
            stats["real_frames"]
            != result.coverage.occupied_slots
        ):
            raise RuntimeError(
                "Inconsistencia entre cobertura y video"
            )

        self.repository.commit_result(
            event_id=event_id,
            status=result.status,
            reason=result.reason,
            path=str(target),
            coverage=coverage,
            video={
                **asdict(verified),
                **stats,
            },
        )

        if not self.spool.release(event_id):
            raise RuntimeError(
                "No se pudo liberar la reserva"
            )

        return result.status
