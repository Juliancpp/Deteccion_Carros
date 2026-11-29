"""Compatibilidad del consumidor con el pipeline durable."""

import logging


logger = logging.getLogger(__name__)


class DurableClipAdapter:
    def __init__(self, spool, repository, worker):
        self.spool = spool
        self.repository = repository
        self.worker = worker

    def request_clip(self, event_id, *args, **kwargs):
        reservation = self.spool.get_reservation(
            event_id
        )

        if reservation is not None:
            return True

        # El evento existe, pero no fue posible reservar
        # sus fotogramas antes del OCR.
        logger.error(
            "clip_reservation_missing event_id=%s",
            event_id,
        )

        self.repository.commit_result(
            event_id=event_id,
            status="FAILED",
            reason="RESERVATION_MISSING",
            path=None,
            coverage={
                "coverage_ratio": 0,
                "frame_count": 0,
            },
            video=None,
        )

        return False

    def get_pending_count(self):
        return self.worker.get_pending_count()

    def is_alive(self):
        return self.worker.is_alive()
