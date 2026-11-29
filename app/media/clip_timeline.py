"""Reconstrucción temporal sin inventar evidencia visual."""

from datetime import timedelta
import math

import cv2
import numpy as np


def build_timeline(
    frames,
    start,
    end,
    fps=5,
    width=960,
    height=540,
    max_seconds=120,
):
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("FPS inválidos")

    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Timestamp sin zona horaria")

    duration = (end - start).total_seconds()

    if not 0 < duration <= max_seconds:
        raise ValueError("Duración inválida")

    if width <= 0 or height <= 0:
        raise ValueError("Dimensiones inválidas")

    count = math.ceil(duration * fps)
    slots = {}

    for item in frames:
        captured = item["captured_at"]

        if captured.tzinfo is None:
            raise ValueError("Timestamp sin zona horaria")

        offset = (captured - start).total_seconds()

        if not 0 <= offset <= duration:
            continue

        index = min(
            count - 1,
            int(offset * fps + 0.5),
        )

        distance = abs(offset - index / fps)

        previous = slots.get(index)

        if previous is None or distance < previous[0]:
            slots[index] = (distance, item)

    missing = np.zeros(
        (height, width, 3),
        dtype=np.uint8,
    )

    cv2.putText(
        missing,
        "SIN EVIDENCIA DE VIDEO",
        (20, height // 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )

    for index in range(count):
        if index in slots:
            yield {
                **slots[index][1],
                "synthetic": False,
            }
        else:
            yield {
                "frame": missing,
                "captured_at": start + timedelta(
                    seconds=index / fps
                ),
                "sequence": -1,
                "synthetic": True,
            }


def stream_timeline(
    frames,
    start,
    end,
    fps=5,
    width=960,
    height=540,
    max_seconds=120,
):
    """Reconstruir una línea temporal sin acumular imágenes."""

    if not math.isfinite(fps) or not 0 < fps <= 30:
        raise ValueError("FPS inválidos")

    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Timestamp sin zona horaria")

    duration = (end - start).total_seconds()

    if not 0 < duration <= max_seconds:
        raise ValueError("Duración inválida")

    if width <= 0 or height <= 0:
        raise ValueError("Dimensiones inválidas")

    count = math.ceil(duration * fps)

    missing = np.zeros(
        (height, width, 3),
        dtype=np.uint8,
    )

    cv2.putText(
        missing,
        "SIN EVIDENCIA DE VIDEO",
        (20, height // 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )

    def placeholder(index):
        return {
            "frame": missing,
            "captured_at": start + timedelta(
                seconds=index / fps
            ),
            "sequence": -1,
            "synthetic": True,
        }

    current_index = 0
    selected = None
    selected_distance = float("inf")
    previous_timestamp = None

    for item in frames:
        captured = item["captured_at"]

        if captured.tzinfo is None:
            raise ValueError("Timestamp sin zona horaria")

        if (
            previous_timestamp is not None
            and captured < previous_timestamp
        ):
            raise ValueError("Fotogramas desordenados")

        previous_timestamp = captured

        offset = (captured - start).total_seconds()

        if not 0 <= offset <= duration:
            continue

        index = min(
            count - 1,
            int(offset * fps + 0.5),
        )

        distance = abs(offset - index / fps)

        while current_index < index:
            if selected is not None:
                yield {
                    **selected,
                    "synthetic": False,
                }
            else:
                yield placeholder(current_index)

            current_index += 1
            selected = None
            selected_distance = float("inf")

        if distance < selected_distance:
            selected = item
            selected_distance = distance

    while current_index < count:
        if selected is not None:
            yield {
                **selected,
                "synthetic": False,
            }
        else:
            yield placeholder(current_index)

        selected = None
        current_index += 1
