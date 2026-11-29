"""Worker de procesamiento durable de evidencia multimedia."""

import logging
import threading
import time


logger = logging.getLogger(__name__)


class DurableClipWorker:
    def __init__(
        self,
        lifecycle,
        processor,
        poll_seconds=1.0,
        max_retry_seconds=60.0,
    ):
        if not 0 < poll_seconds <= max_retry_seconds:
            raise ValueError("Intervalos inválidos")

        self.lifecycle = lifecycle
        self.processor = processor
        self.poll_seconds = poll_seconds
        self.max_retry_seconds = max_retry_seconds

        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.retry = {}

        self.counters = {
            "ready": 0,
            "partial": 0,
            "failed": 0,
            "errors": 0,
            "waiting": 0,
            "recovered": 0,
            "scan_errors": 0,
        }

    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return False

            self.stop_event.clear()

            self.thread = threading.Thread(
                target=self._run,
                name="durable-clip-worker",
                daemon=True,
            )

            self.thread.start()

        return True

    def is_alive(self):
        return bool(
            self.thread and self.thread.is_alive()
        )

    def get_pending_count(self):
        return len(self.lifecycle.list_sealed())

    def _increment(self, key):
        with self.lock:
            self.counters[key] += 1

    def _defer(self, event_id):
        with self.lock:
            attempts, _ = self.retry.get(
                event_id, (0, 0)
            )

            attempts += 1

            delay = min(
                self.max_retry_seconds,
                self.poll_seconds
                * (2 ** min(attempts - 1, 16)),
            )

            self.retry[event_id] = (
                attempts,
                time.monotonic() + delay,
            )

    def _clear_retry(self, event_id):
        with self.lock:
            self.retry.pop(event_id, None)

    def run_once(self):
        reservations = self.lifecycle.list_sealed()

        current_ids = {
            row["event_id"]
            for row in reservations
        }

        with self.lock:
            for event_id in list(self.retry):
                if event_id not in current_ids:
                    self.retry.pop(event_id, None)

        for reservation in reservations:
            if self.stop_event.is_set():
                break

            event_id = reservation["event_id"]

            with self.lock:
                _, next_attempt = self.retry.get(
                    event_id, (0, 0)
                )

            if time.monotonic() < next_attempt:
                continue

            try:
                status = self.processor.process(
                    event_id
                )

                if status in {
                    "READY", "PARTIAL", "FAILED"
                }:
                    self._increment(status.lower())
                    self._clear_retry(event_id)

                elif status == "ALREADY_RELEASED":
                    self._increment("recovered")
                    self._clear_retry(event_id)

                elif status.startswith("WAITING_"):
                    self._increment("waiting")
                    self._defer(event_id)

                else:
                    raise RuntimeError(
                        "Resultado desconocido"
                    )

            except Exception:
                self._increment("errors")
                self._defer(event_id)

                logger.exception(
                    "clip_processing_failed event_id=%s",
                    event_id,
                )

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.run_once()

            except Exception:
                self._increment("scan_errors")
                logger.exception("clip_scan_failed")

            self.stop_event.wait(self.poll_seconds)

    def drain(self, timeout=180):
        """Esperar reservas selladas sin detener el worker."""
        if timeout < 0:
            raise ValueError("Timeout inválido")

        deadline = time.monotonic() + timeout

        # Permitir un reintento inmediato al iniciar el cierre.
        with self.lock:
            self.retry.clear()

        while True:
            try:
                pending = self.get_pending_count()
            except Exception:
                logger.exception("clip_drain_scan_failed")
                return False

            if pending == 0:
                return True

            if not self.is_alive():
                return False

            remaining = deadline - time.monotonic()

            if remaining <= 0:
                logger.error(
                    "clip_drain_timeout pending=%s",
                    pending,
                )
                return False

            time.sleep(min(0.1, remaining))

    def stop(self, timeout=30):
        self.stop_event.set()

        with self.lock:
            thread = self.thread

        if thread is None:
            return True

        thread.join(timeout=timeout)

        return not thread.is_alive()

    def stats(self):
        with self.lock:
            result = {
                **self.counters,
                "retrying": len(self.retry),
            }

        result["alive"] = self.is_alive()

        return result
