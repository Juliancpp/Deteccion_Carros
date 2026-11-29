from __future__ import annotations

import os
from pathlib import Path
import queue
import time
import uuid
import logging
import threading
import sqlite3
from datetime import datetime, timezone, timedelta
import numpy as np
import cv2

from app.media.clip_buffer import CameraClipBuffer
from app.media.clip_encoder import encode_clip, is_ffmpeg_available

logger = logging.getLogger(__name__)


class ClipManager:
    def __init__(
        self,
        db_path: str,
        clips_dir: str = "data/clips",
        sample_fps: int = 5,
        buffer_seconds: int = 15,
        pre_seconds: float = 6.0,
        post_seconds: float = 5.0,
        crf: int = 28,
        width: int = 960,
        height: int = 540,
        max_queue_size: int = 8,
        entry_room_seconds: float | None = None,
    ) -> None:
        self.db_path = db_path
        self.clips_dir = clips_dir
        self.sample_fps = sample_fps
        self.buffer_seconds = buffer_seconds
        self.pre_seconds = pre_seconds
        self.post_seconds = post_seconds
        self.crf = crf
        self.entry_room_seconds = min(max(0,buffer_seconds-pre_seconds),entry_room_seconds if entry_room_seconds is not None else post_seconds)
        self.width = width
        self.height = height
        self.max_queue_size = max_queue_size

        self.buffers: dict[str, CameraClipBuffer] = {}
        self.buffers_lock = threading.Lock()

        # Thread-safe queue for encoding jobs
        self.queue: queue.Queue[dict] = queue.Queue(maxsize=max_queue_size)
        self.pending_jobs_count = 0
        self.stats_lock = threading.Lock()

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False

    def get_buffer(self, camera_id: str) -> CameraClipBuffer:
        """Retrieves or instantiates a camera circular buffer thread-safely."""
        with self.buffers_lock:
            if camera_id not in self.buffers:
                self.buffers[camera_id] = CameraClipBuffer(
                    sample_fps=self.sample_fps,
                    buffer_seconds=self.buffer_seconds
                )
            return self.buffers[camera_id]

    def add_frame(self, camera_id: str, captured_at: datetime, sequence: int, frame: np.ndarray, session_id: str = "") -> bool:
        """Pushes a frame to the corresponding camera circular buffer."""
        buf = self.get_buffer(camera_id)
        return buf.add_frame(captured_at, sequence, frame, session_id)

    def start(self) -> None:
        """Starts the background worker thread."""
        with self.stats_lock:
            if self._running:
                return
            self.recover_interrupted()
            self._running = True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._worker_loop, name="ClipManagerWorker", daemon=True)
            self._thread.start()
            logger.info("ClipManager worker thread started.")

    def stop(self, drain: bool = True) -> None:
        """Stops the background worker thread, optionally draining queue."""
        with self.stats_lock:
            if not self._running:
                return
            self._stop_event.set()

        if self._thread:
            # Wait for thread termination
            self._thread.join(timeout=15.0 if drain else 2.0)
            self._running = self._thread.is_alive()
            if self._running:
                logger.warning("clip_shutdown_timeout")
            else:
                logger.info("ClipManager worker thread stopped.")

    def request_clip(
        self,
        event_id: str,
        camera_id: str,
        anchor_at: datetime,
        event_type: str,
        plate: str | None,
        room_number: int | None,
        track_id: int,
        session_id: str = "",
    ) -> bool:
        """
        Submits a clip compilation request.
        If the queue is full, fails immediately, updating SQLite state.
        """
        job = {
            "event_id": event_id,
            "camera_id": camera_id,
            "anchor_at": anchor_at,
            "event_type": event_type,
            "plate": plate,
            "room_number": room_number,
            "track_id": track_id,
            "session_id": session_id,
            "requested_at": time.monotonic()
        }

        # Check if FFmpeg is available; if not, fail early
        if not is_ffmpeg_available():
            self._update_db_failed(event_id, "FFmpeg utility is missing from the system path.")
            return False

        try:
            self._update_db_status(event_id, "PENDING")
            with self.stats_lock:
                self.queue.put(job, block=False)
                self.pending_jobs_count += 1
            

            return True
        except queue.Full:
            logger.warning("ClipManager queue full. Drop request for event_id: %s", event_id)
            self._update_db_failed(event_id, "ClipManager queue overflow error.")
            return False

    def get_pending_count(self) -> int:
        with self.stats_lock:
            return self.pending_jobs_count

    def is_alive(self) -> bool:
        with self.stats_lock:
            return self._running and self._thread is not None and self._thread.is_alive()

    def clip_path(self, camera_id, anchor_at, event_id):
        name = uuid.uuid5(uuid.NAMESPACE_URL, "hotel-clip:" + event_id).hex + ".mp4"
        return os.path.join(self.clips_dir, camera_id, anchor_at.date().isoformat(), name)

    def recover_interrupted(self):
        # Only run before accepting jobs for the new runner session.
        if not os.path.isfile(self.db_path):
            return
        with sqlite3.connect(self.db_path) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='hotel_vehicle_events'").fetchone():
                return
            for key, cam, at in conn.execute(
                "SELECT event_id,camera_id,occurred_at FROM hotel_vehicle_events WHERE clip_status='PENDING'"
            ).fetchall():
                try:
                    if cam not in {"A1", "A5"}:
                        raise ValueError
                    path = self.clip_path(cam, datetime.fromisoformat(at), key)
                except (TypeError, ValueError):
                    self._update_db_failed_conn(conn, key, "Metadatos de clip inválidos")
                    continue
                for unfinished in Path(path).parent.glob("." + Path(path).name + ".*.tmp.mp4"):
                    unfinished.unlink(missing_ok=True)
                valid = False
                if os.path.isfile(path):
                    capture = cv2.VideoCapture(path)
                    try:
                        valid = capture.isOpened() and capture.read()[0]
                    finally:
                        capture.release()
                if valid:
                    self._update_db_success_conn(conn, key, path)
                else:
                    self._update_db_failed_conn(
                        conn, key, "Captura interrumpida; buffer anterior no disponible"
                    )

    def _post_window(self, conn, job):
        anchor = job["anchor_at"]
        now = lambda: datetime.now(anchor.tzinfo)
        entry = job["event_type"].startswith("ENTRADA")
        duration = self.entry_room_seconds if entry else self.post_seconds
        deadline = time.monotonic() + max(
            0, min(duration, (anchor + timedelta(seconds=duration) - now()).total_seconds())
        )
        while True:
            if entry:
                from app.hotel.visits import epoch

                start = epoch(anchor)
                result = conn.execute(
                    "SELECT min(instant) FROM visit_rooms WHERE visit_id=? AND origin='geometry' AND instant BETWEEN ? AND ?",
                    (job["event_id"], start, start + duration),
                ).fetchone()
                if result and result[0] is not None:
                    return result[0] - start
            delay = deadline - time.monotonic()
            if delay <= 0 or self._stop_event.is_set():
                return duration
            self._stop_event.wait(min(0.2, delay))

    def _worker_loop(self) -> None:
        """Background loop executing clip encoding tasks."""
        # Open dedicated connection for database updates
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10.0)
        conn.row_factory = sqlite3.Row
        
        # Ensure schema is up to date
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=10000")
        except Exception:
            pass

        while True:
            # Check stop condition
            stop_requested = self._stop_event.is_set()
            if stop_requested and self.queue.empty():
                break

            try:
                job = self.queue.get(timeout=0.1)
            except queue.Empty:
                continue

            try:
                event_id = job["event_id"]
                camera_id = job["camera_id"]
                anchor_at = job["anchor_at"]

                post=self._post_window(conn,job)
                buf = self.get_buffer(camera_id)
                selected_frames = buf.get_frames_in_range(anchor_at, self.pre_seconds, post, job["session_id"])

                if not selected_frames:
                    self._update_db_failed_conn(conn, event_id, "No frames found in camera circular buffer for target time range.")
                    continue

                evt = job["event_type"]
                relative_clip_path=self.clip_path(camera_id,anchor_at,event_id)
                abs_clip_path = os.path.abspath(relative_clip_path)
                metadata = {
                    "camera_id": camera_id,
                    "event_type": evt,
                    "plate": job["plate"],
                    "room_number": job["room_number"],
                    "track_id": job["track_id"]
                }
                # Encode the clip
                encode_clip(
                    frames=selected_frames,
                    metadata=metadata,
                    output_path=abs_clip_path,
                    fps=self.sample_fps,
                    crf=self.crf,
                    width=self.width,
                    height=self.height
                )
                # Success
                self._update_db_success_conn(conn, event_id, relative_clip_path)
            except Exception as e:
                logger.error("clip_encoding_failed error=%s", type(e).__name__)
                self._update_db_failed_conn(conn, job.get("event_id", ""), f"FFmpeg compilation error: {type(e).__name__}")
            finally:
                with self.stats_lock:
                    self.pending_jobs_count = max(0, self.pending_jobs_count - 1)
                self.queue.task_done()

        try:
            conn.close()
        except Exception:
            pass

    def _update_db_status(self, event_id: str, status: str) -> None:
        try:
            with sqlite3.connect(self.db_path, timeout=10) as conn:
                conn.execute(
                    "UPDATE hotel_vehicle_events SET clip_status=? WHERE event_id=?",
                    (status, event_id)
                )
                conn.commit()
        except Exception as e:
            logger.warning("Failed to update status for event %s: %s", event_id, e)

    def _update_db_failed(self, event_id: str, error_msg: str) -> None:
        try:
            with sqlite3.connect(self.db_path, timeout=10) as conn:
                self._update_db_failed_conn(conn,event_id,error_msg)
        except Exception as e:
            logger.warning("Failed to update failed status for event %s: %s", event_id, e)

    def _update_db_failed_conn(self, conn: sqlite3.Connection, event_id: str, error_msg: str) -> None:
        try:
            conn.execute(
                """
                UPDATE hotel_vehicle_events 
                SET clip_status='FAILED', clip_error=?, review_required=1,
                    notes = CASE WHEN notes = '' THEN 'clip fallido; ' || ?
                                 ELSE notes || '; clip fallido; ' || ? END
                WHERE event_id=?
                """,
                (error_msg, error_msg, error_msg, event_id)
            )
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='visit_cases'").fetchone():
                conn.execute("UPDATE visit_cases SET review=1 WHERE id=?", (event_id,))
            conn.commit()
        except Exception as e:
            logger.warning("Failed to update failed status with connection for event %s: %s", event_id, e)

    def _update_db_success_conn(self, conn: sqlite3.Connection, event_id: str, clip_path: str) -> None:
        try:
            conn.execute(
                "UPDATE hotel_vehicle_events SET clip_status='READY', clip_path=?, clip_error=NULL WHERE event_id=?",
                (clip_path, event_id)
            )
            conn.commit()
        except Exception as e:
            logger.warning("Failed to update success status for event %s: %s", event_id, e)
