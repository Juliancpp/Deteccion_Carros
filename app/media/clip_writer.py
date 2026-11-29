"""Escritura asíncrona y acotada de fotogramas."""

import logging
import queue
import threading
import time

logger = logging.getLogger(__name__)


class AsyncClipWriter:
    def __init__(self, spool, max_pending=32,
                 max_pending_bytes=64 * 1024**2):
        if max_pending <= 0 or max_pending_bytes <= 0:
            raise ValueError("Límites inválidos")

        self.spool = spool
        self.queue = queue.Queue(maxsize=max_pending)
        self.max_pending_bytes = max_pending_bytes
        self.lock = threading.Lock()
        self.condition = threading.Condition(self.lock)
        self.finished = 0
        self.stop_event = threading.Event()
        self.thread = None
        self.accepting = False

        self.accepted = 0
        self.written = 0
        self.duplicates = 0
        self.dropped = 0
        self.drop_not_accepting = 0
        self.drop_queue_full = 0
        self.drop_bytes_limit = 0
        self.pending_high_water = 0
        self.bytes_high_water = 0
        self.errors = 0
        self.pending_bytes = 0
        self.write_count = 0
        self.write_total_ms = 0.0
        self.write_max_ms = 0.0
        self.write_slow_count = 0
        self.batch_count = 0
        self.batch_max_size = 0

    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return

            self.stop_event.clear()
            self.accepting = True

            self.thread = threading.Thread(
                target=self._run,
                name="clip-spool-writer",
                daemon=True,
            )

            self.thread.start()

    def submit(
        self,
        camera_id,
        session_id,
        sequence,
        captured_at,
        frame,
    ):
        with self.lock:
            size = frame.nbytes

            if not self.accepting:
                self.dropped += 1
                self.drop_not_accepting += 1
                return False

            if self.queue.full():
                self.dropped += 1
                self.drop_queue_full += 1
                return False

            if self.pending_bytes + size > self.max_pending_bytes:
                self.dropped += 1
                self.drop_bytes_limit += 1
                return False

            item = (
                camera_id,
                session_id,
                sequence,
                captured_at,
                frame.copy(),
            )

            self.queue.put_nowait(item)
            self.pending_bytes += size
            self.accepted += 1
            self.pending_high_water = max(
                self.pending_high_water,
                self.accepted - self.finished,
            )

            self.bytes_high_water = max(
                self.bytes_high_water,
                self.pending_bytes,
            )

            return True

    def _run(self):
        while (
            not self.stop_event.is_set()
            or not self.queue.empty()
        ):
            try:
                first = self.queue.get(timeout=0.1)
            except queue.Empty:
                continue

            batch = [first]
            deadline = time.monotonic() + 0.1

            # Drenar acumulaciones con menos transacciones.
            batch_limit = (
                16 if self.queue.qsize() >= 8 else 4
            )

            while len(batch) < batch_limit:
                try:
                    if self.stop_event.is_set():
                        item = self.queue.get_nowait()
                    else:
                        remaining = deadline - time.monotonic()

                        if remaining <= 0:
                            break

                        item = self.queue.get(
                            timeout=remaining
                        )

                    batch.append(item)

                except queue.Empty:
                    break

            started = time.perf_counter()

            written = 0
            duplicates = 0
            errors = 0

            try:
                add_frames = getattr(
                    self.spool, "add_frames", None
                )

                if callable(add_frames):
                    try:
                        results = add_frames(batch)

                        written = sum(
                            bool(value)
                            for value in results
                        )

                        duplicates = len(results) - written

                    except Exception:
                        logger.warning(
                            "clip_batch_failed_retry_individual",
                            exc_info=True,
                        )

                        for item in batch:
                            try:
                                if self.spool.add_frame(*item):
                                    written += 1
                                else:
                                    duplicates += 1
                            except Exception:
                                errors += 1
                                logger.exception(
                                    "clip_spool_write_failed"
                                )
                else:
                    for item in batch:
                        try:
                            if self.spool.add_frame(*item):
                                written += 1
                            else:
                                duplicates += 1
                        except Exception:
                            errors += 1
                            logger.exception(
                                "clip_spool_write_failed"
                            )

            finally:
                elapsed_ms = (
                    time.perf_counter() - started
                ) * 1000

                with self.condition:
                    self.written += written
                    self.duplicates += duplicates
                    self.errors += errors

                    self.write_count += len(batch)
                    self.write_total_ms += elapsed_ms * len(batch)

                    self.write_max_ms = max(
                        self.write_max_ms, elapsed_ms
                    )

                    if elapsed_ms > 100:
                        self.write_slow_count += len(batch)

                    self.batch_count += 1
                    self.batch_max_size = max(
                        self.batch_max_size, len(batch)
                    )

                    self.pending_bytes -= sum(
                        item[-1].nbytes for item in batch
                    )

                    self.finished += len(batch)
                    self.condition.notify_all()

                for item in batch:
                    self.queue.task_done()

    def checkpoint(self):
        """Identificar todas las escrituras admitidas hasta ahora."""
        with self.lock:
            return self.accepted

    def wait_until(self, checkpoint, timeout=10):
        """Esperar escrituras previas sin detener nuevas capturas."""
        with self.condition:
            if not 0 <= checkpoint <= self.accepted:
                raise ValueError("Checkpoint inválido")

            return self.condition.wait_for(
                lambda: self.finished >= checkpoint,
                timeout=timeout,
            )

    def stop(self, timeout=30):
        with self.lock:
            self.accepting = False
            self.stop_event.set()
            thread = self.thread

        if thread:
            thread.join(timeout=timeout)

        return not (
            thread and thread.is_alive()
        )

    def stats(self):
        with self.lock:
            return {
                "accepted": self.accepted,
                "finished": self.finished,
                "written": self.written,
                "duplicates": self.duplicates,
                "dropped": self.dropped,
                "drop_not_accepting": self.drop_not_accepting,
                "drop_queue_full": self.drop_queue_full,
                "drop_bytes_limit": self.drop_bytes_limit,
                "pending_high_water": self.pending_high_water,
                "bytes_high_water": self.bytes_high_water,
                "queue_capacity": self.queue.maxsize,
                "inflight_total": self.accepted - self.finished,
                "errors": self.errors,
                "pending": self.queue.qsize(),
                "pending_bytes": self.pending_bytes,
                "write_count": self.write_count,
                "batch_count": self.batch_count,
                "batch_max_size": self.batch_max_size,
                "batch_avg_size": round(
                    self.write_count / max(1, self.batch_count),
                    3,
                ),
                "write_avg_ms": round(
                    self.write_total_ms / max(1, self.write_count),
                    3,
                ),
                "write_max_ms": round(self.write_max_ms, 3),
                "write_slow_count": self.write_slow_count,
                "running": bool(
                    self.thread and self.thread.is_alive()
                ),
            }
