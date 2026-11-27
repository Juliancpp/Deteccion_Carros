from __future__ import annotations

import os
import collections
import threading
import time
from datetime import datetime, timezone, timedelta
import numpy as np


class CameraClipBuffer:
    """
    Circular deque buffer to temporarily keep raw frames for a single camera.
    Locks operations to ensure safety when accessed by the main coordinator
    thread and the background clip manager thread.
    """

    def __init__(self, sample_fps: int = 5, buffer_seconds: int = 15) -> None:
        self.sample_fps = sample_fps
        self.buffer_seconds = buffer_seconds
        self.max_len = int(sample_fps * buffer_seconds)
        self.frames: collections.deque[dict] = collections.deque(maxlen=self.max_len)
        self.max_bytes = max(1, int(os.getenv("HOTEL_CLIP_BUFFER_MIB", "128"))) * 2**20
        self.buffer_bytes = 0
        self.evictions=0
        self.lock = threading.Lock()
        self.last_inserted_mono_time = 0.0

    def add_frame(self, captured_at: datetime, sequence: int, frame: np.ndarray, session_id: str = "") -> bool:
        """
        Adds a frame copy to the circular queue if rate limiting permits.
        Rate-limited to 5 FPS (i.e. at least 1/5 seconds = 0.2s interval).
        """
        if frame is None or not isinstance(frame, np.ndarray) or frame.size == 0 or len(frame.shape) < 2:
            return False
        now = time.monotonic()
        interval = 1.0 / self.sample_fps
        
        with self.lock:
            if now - self.last_inserted_mono_time < interval - 0.01 or frame.nbytes > self.max_bytes:
                return False
            self.last_inserted_mono_time = now
            frame_copy = frame.copy()
            while self.frames and (
                len(self.frames) >= self.max_len or self.buffer_bytes + frame_copy.nbytes > self.max_bytes
            ):
                self.buffer_bytes -= self.frames.popleft()["frame"].nbytes
                self.evictions += 1
            self.buffer_bytes+=frame_copy.nbytes
            self.frames.append({
                "mono_time": now,
                "captured_at": captured_at,
                "sequence": sequence,
                "session_id": session_id,
                "frame": frame_copy
            })
        return True

    def get_frames_in_range(self, anchor_at: datetime, pre_seconds: float, post_seconds: float, session_id: str = "") -> list[dict]:
        """
        Extracts frames within [anchor_at - pre_seconds, anchor_at + post_seconds].
        Handles timezone differences dynamically.
        """
        t_start = anchor_at - timedelta(seconds=pre_seconds)
        t_end = anchor_at + timedelta(seconds=post_seconds)

        selected = []
        with self.lock:
            for item in self.frames:
                item_at = item["captured_at"]
                
                # Make naive/aware timestamps compatible
                if item_at.tzinfo is not None and t_start.tzinfo is None:
                    item_at = item_at.replace(tzinfo=None)
                elif item_at.tzinfo is None and t_start.tzinfo is not None:
                    item_at = item_at.replace(tzinfo=timezone.utc)
                
                if item["session_id"] == session_id and t_start <= item_at <= t_end:
                    selected.append(item)
        return selected

    def clear(self) -> None:
        with self.lock:
            self.frames.clear()
            self.buffer_bytes=0
