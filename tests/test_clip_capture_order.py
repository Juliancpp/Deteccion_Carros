from types import SimpleNamespace
from threading import Event, Lock

import numpy as np

from app.video.rtsp_stream import RTSPStream


def make_stream():
    stream = RTSPStream.__new__(RTSPStream)

    stream._lock = Lock()
    stream._frame_sequence = 0
    stream._reconnect_count = 0
    stream._loop_count = 0
    stream._latest_frame = None
    stream._clip_frame_sink = None
    stream._connected_event = Event()
    stream._update_capture_fps = lambda _: None

    stream.camera_settings = SimpleNamespace(
        camera_id="A1"
    )

    return stream


def test_clip_admission_before_publication():
    stream = make_stream()
    received = []

    def sink(latest, now):
        assert stream.get_latest_frame() is None
        received.append(latest.sequence)

    stream.set_clip_frame_sink(sink)

    stream._store_frame(
        np.zeros((32, 32, 3), dtype=np.uint8)
    )

    assert received == [1]
    assert stream.get_latest_frame().sequence == 1


def test_callback_failure_does_not_stop_capture():
    stream = make_stream()

    def sink(latest, now):
        raise RuntimeError("Fallo simulado")

    stream.set_clip_frame_sink(sink)

    stream._store_frame(
        np.zeros((32, 32, 3), dtype=np.uint8)
    )

    assert stream.get_latest_frame().sequence == 1
    assert stream._connected_event.is_set()
