"""Verify the locked CPU profile, including its single documented metadata exception."""

import importlib.metadata as metadata
import sqlite3
import subprocess
import sys


def verify():
    import cv2
    import easyocr
    import fastapi
    import numpy as np
    import torch
    import torchvision
    import ultralytics

    if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
        raise RuntimeError("Se necesita un entorno virtual con Python 3.12")
    if torch.version.cuda is not None or torch.cuda.is_available():
        raise RuntimeError("El perfil requiere PyTorch CPU")
    providers = metadata.packages_distributions().get("cv2", [])
    if providers != ["opencv-python"]:
        raise RuntimeError(f"Proveedor de cv2 inesperado: {providers}")
    ok, jpg = cv2.imencode(".jpg", np.zeros((20, 20, 3), np.uint8))
    if not ok or cv2.imdecode(jpg, cv2.IMREAD_COLOR).shape != (20, 20, 3):
        raise RuntimeError("Falló el recorrido JPEG")
    check = subprocess.run(
        [sys.executable, "-m", "pip", "check"], text=True, stdout=subprocess.PIPE
    )
    if check.returncode:
        known = "easyocr 1.7.2 requires opencv-python-headless, which is not installed."
        if check.stdout.strip() != known or metadata.version("easyocr") != "1.7.2":
            raise RuntimeError(check.stdout.strip() or "pip check falló")
        print("Excepción de metadatos documentada:", known)
    print(
        "Python",
        sys.version.split()[0],
        "SQLite",
        sqlite3.sqlite_version,
        "Torch",
        torch.__version__,
        "torchvision",
        torchvision.__version__,
        "cv2",
        cv2.__version__,
        "FastAPI",
        fastapi.__version__,
        "EasyOCR",
        easyocr.__version__,
        "Ultralytics",
        ultralytics.__version__,
    )


if __name__ == "__main__":
    verify()
