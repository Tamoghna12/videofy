"""Model startup failures must remain actionable, before speech generation."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

import pytest


@pytest.mark.parametrize("device", ["cpu", "xpu"])
def test_model_load_failure_is_raised_with_original_cause(tmp_path, device, monkeypatch):
    fake_qwen = ModuleType("qwen_tts")
    failure = OSError("model cache unavailable")
    fake_qwen.Qwen3TTSModel = Mock()
    fake_qwen.Qwen3TTSModel.from_pretrained.side_effect = failure
    fake_torch = ModuleType("torch")
    fake_torch.float32 = "float32"
    source = Path(__file__).resolve().parents[1] / "video_templates/core/qwen_tts_service.py"
    spec = importlib.util.spec_from_file_location("qwen_startup_test_adapter", source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "qwen_tts", fake_qwen)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    spec.loader.exec_module(module)
    reference = tmp_path / "reference.wav"
    reference.write_bytes(b"test fixture; model loader is mocked")
    with patch.object(module.QwenTTSService, "get_optimal_device", return_value=device):
        with pytest.raises(RuntimeError, match="model cache unavailable") as error:
            module.QwenTTSService(reference_audio=str(reference))
    assert error.value.__cause__ is failure
    options = fake_qwen.Qwen3TTSModel.from_pretrained.call_args.kwargs
    assert options["dtype"] == "float32"
    if device == "xpu":
        assert options["attn_implementation"] == "eager"
    monkeypatch.setenv("VIDEOFY_TTS_DEVICE", "cpu")
    assert module.QwenTTSService.get_optimal_device() == "cpu"
    monkeypatch.setenv("VIDEOFY_TTS_DEVICE", "invalid")
    with pytest.raises(ValueError, match="VIDEOFY_TTS_DEVICE"):
        module.QwenTTSService.get_optimal_device()


def test_offline_model_uses_cached_snapshot(tmp_path, monkeypatch):
    fake_qwen = ModuleType("qwen_tts")
    fake_qwen.Qwen3TTSModel = Mock()
    fake_hub = ModuleType("huggingface_hub")
    fake_hub.snapshot_download = Mock(return_value=str(tmp_path / "cached-model"))
    fake_torch = ModuleType("torch")
    fake_torch.float32 = "float32"
    source = Path(__file__).resolve().parents[1] / "video_templates/core/qwen_tts_service.py"
    spec = importlib.util.spec_from_file_location("qwen_offline_test_adapter", source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "qwen_tts", fake_qwen)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)
    spec.loader.exec_module(module)
    reference = tmp_path / "reference.wav"
    reference.write_bytes(b"test fixture; model loader is mocked")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    with patch.object(module.QwenTTSService, "get_optimal_device", return_value="cpu"):
        module.QwenTTSService(reference_audio=str(reference))
    fake_hub.snapshot_download.assert_called_once_with(
        "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
        revision="5d83992436eae1d760afd27aff78a71d676296fc",
        local_files_only=True,
    )
    assert fake_qwen.Qwen3TTSModel.from_pretrained.call_args.args[0] == str(tmp_path / "cached-model")
