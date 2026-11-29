from unittest.mock import patch

import pytest

from app.ocr import resolve_ocr_quantization


@pytest.mark.parametrize(
    "value,expected",
    [
        ("false", False),
        ("0", False),
        ("true", True),
        ("1", True),
    ],
)
def test_explicit_quantization(monkeypatch, value, expected):
    monkeypatch.setenv("HOTEL_OCR_QUANTIZE", value)
    assert resolve_ocr_quantization() is expected


@pytest.mark.parametrize(
    "flags,expected",
    [
        ("sse4_2 avx", False),
        ("avx avx2", False),
        ("avx avx2 fma", True),
        ("", False),
    ],
)
def test_auto_x86(monkeypatch, flags, expected):
    monkeypatch.setenv("HOTEL_OCR_QUANTIZE", "auto")

    with patch("app.ocr.platform.machine", return_value="x86_64"):
        with patch(
            "app.ocr.Path.read_text",
            return_value=f"flags : {flags}\n",
        ):
            assert resolve_ocr_quantization() is expected


def test_missing_cpuinfo(monkeypatch):
    monkeypatch.setenv("HOTEL_OCR_QUANTIZE", "auto")

    with patch("app.ocr.platform.machine", return_value="x86_64"):
        with patch("app.ocr.Path.read_text", side_effect=OSError):
            assert resolve_ocr_quantization() is False


def test_invalid_configuration(monkeypatch):
    monkeypatch.setenv("HOTEL_OCR_QUANTIZE", "invalid")

    with pytest.raises(ValueError):
        resolve_ocr_quantization()
