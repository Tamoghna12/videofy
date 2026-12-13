import pytest

from video_templates.core import accel


def test_explicit_qsv_never_falls_back(monkeypatch):
    monkeypatch.setattr(accel, "_ENCODER_CACHE", {})
    monkeypatch.setattr(accel, "test_encoder", lambda encoder: encoder == "h264_nvenc")
    with pytest.raises(RuntimeError, match="Requested qsv encoder is unavailable"):
        accel.detect_hardware_encoder("qsv")


def test_explicit_qsv_selects_intel_encoder(monkeypatch):
    monkeypatch.setattr(accel, "_ENCODER_CACHE", {})
    monkeypatch.setattr(accel, "test_encoder", lambda encoder: encoder == "h264_qsv")
    assert accel.detect_hardware_encoder("qsv") == ("h264_qsv", "qsv")
    assert get_codec(accel.get_encoder_args(preference="qsv")) == "h264_qsv"


def get_codec(arguments):
    return arguments[arguments.index("-c:v") + 1]
