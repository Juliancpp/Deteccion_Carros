"""Monitorización tolerante a contención temporal de SQLite."""

import copy
import logging
import sqlite3
import threading
import time

logger = logging.getLogger(__name__)


class ClipTelemetry:
    def __init__(self):
        self._lock = threading.Lock()
        self._last_valid = {}
        self._last_success = {}
        self._errors = {}
        self._total_errors = {}

    def read(self, name, getter, default=None):
        try:
            value = getter()

        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", None)

            if not isinstance(code, int) or (code & 0xFF) not in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                raise

            with self._lock:
                self._errors[name] = (
                    self._errors.get(name, 0) + 1
                )

                self._total_errors[name] = (
                    self._total_errors.get(name, 0) + 1
                )

                consecutive = self._errors[name]
                total = self._total_errors[name]

                cached = copy.deepcopy(
                    self._last_valid.get(name, default)
                )

            logger.warning(
                "clip_telemetry_stale metric=%s errors=%d total=%d",
                name,
                consecutive,
                total,
                exc_info=True,
            )

            return cached

        with self._lock:
            self._last_valid[name] = copy.deepcopy(value)
            self._last_success[name] = time.monotonic()
            self._errors[name] = 0

        return value

    def status(self):
        with self._lock:
            now = time.monotonic()

            return {
                name: {
                    "stale": self._errors.get(name, 0) > 0,
                    "consecutive_errors": self._errors.get(name, 0),
                    "total_errors": self._total_errors.get(name, 0),
                    "age_seconds": (
                        round(now - self._last_success[name], 3)
                        if name in self._last_success
                        else None
                    ),
                }
                for name in sorted(
                    self._errors.keys() | self._last_success.keys()
                )
            }
