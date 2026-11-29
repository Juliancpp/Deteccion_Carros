"""Muestreo multimedia independiente de la inferencia."""

import math
import threading
import time


class ClipFrameSampler:
    def __init__(self, camera_id, writer, fps=5):
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError("FPS inválidos")

        self.camera_id = camera_id
        self.writer = writer
        self.interval = 1.0 / fps
        self.lock = threading.Lock()

        self.generation = None
        self.session_id = None
        self.next_due = None
        self.last_sequence = None
        self.enabled = True

        self.accepted = 0
        self.rejected = 0
        self.unmapped = 0
        self.errors = 0

    def bind(self, generation, session_id):
        with self.lock:
            if (generation, session_id) == (
                self.generation, self.session_id
            ):
                return

            self.generation = generation
            self.session_id = session_id
            self.next_due = None
            self.last_sequence = None

    def submit(self, latest, now=None):
        now = time.monotonic() if now is None else now

        with self.lock:
            if not self.enabled:
                return False

            if (
                self.session_id is None
                or latest.generation != self.generation
            ):
                self.unmapped += 1
                return False

            if (
                self.last_sequence is not None
                and latest.sequence <= self.last_sequence
            ):
                return False

            if self.next_due is None:
                self.next_due = now

            if now + 0.000001 < self.next_due:
                return False

            missed = max(
                0,
                int((now - self.next_due) / self.interval)
            )

            self.next_due += (missed + 1) * self.interval
            self.last_sequence = latest.sequence

            try:
                accepted = self.writer.submit(
                    self.camera_id,
                    self.session_id,
                    latest.sequence,
                    latest.captured_at,
                    latest.frame,
                )
            except Exception:
                self.errors += 1
                return False

            if accepted:
                self.accepted += 1
            else:
                self.rejected += 1

            return accepted

    def stop(self):
        with self.lock:
            self.enabled = False

    def stats(self):
        with self.lock:
            return {
                "accepted": self.accepted,
                "rejected": self.rejected,
                "unmapped": self.unmapped,
                "errors": self.errors,
                "enabled": self.enabled,
            }
