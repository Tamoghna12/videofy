import os
from pathlib import Path
import hashlib
import torch
import numpy as np
import scipy.io.wavfile as wavfile
import subprocess
import shutil
import re
try:
    from manim_voiceover.services.base import SpeechService
except ImportError:
    class SpeechService:
        def __init__(self, **kwargs):
            self.cache_dir = kwargs.get("cache_dir", ".cache_voiceover")
        def get_cached_result(self, input_data, cache_dir):
            return None

try:
    from qwen_tts import Qwen3TTSModel
except ImportError:
    print("Warning: qwen-tts is not installed. Please install it using `pip install qwen-tts`")

class QwenTTSService(SpeechService):
    """
    Manim Voiceover adapter for Qwen3-TTS.
    Provides native, zero-shot voice cloning using Qwen3-TTS 0.6B Base model.
    Includes built-in sentence chunking to prevent OOM errors.
    """

    @staticmethod
    def get_optimal_device() -> str:
        """Dynamically detect available compute hardware: Intel Arc (XPU), NVIDIA (CUDA), or CPU."""
        requested = os.environ.get("VIDEOFY_TTS_DEVICE", "auto").lower()
        if requested not in {"auto", "cpu", "xpu", "cuda"}:
            raise ValueError("VIDEOFY_TTS_DEVICE must be auto, cpu, xpu, or cuda")
        if requested == "cpu":
            print("[QwenTTSService] CPU explicitly selected for speech inference")
            return "cpu"
        if requested == "xpu" and not (hasattr(torch, "xpu") and torch.xpu.is_available()):
            raise RuntimeError("Intel XPU requested for speech but unavailable")
        if requested == "cuda":
            if not torch.cuda.is_available():
                raise RuntimeError("CUDA requested for speech but unavailable")
            return "cuda:0"
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            dev_name = torch.xpu.get_device_name(0) if hasattr(torch.xpu, "get_device_name") else "Intel Arc GPU"
            print(f"[QwenTTSService] Detected Intel Arc Hardware: {dev_name} (using 'xpu')")
            return "xpu"
        if torch.cuda.is_available():
            dev_name = torch.cuda.get_device_name(0) if hasattr(torch.cuda, "get_device_name") else "NVIDIA GPU"
            print(f"[QwenTTSService] Detected NVIDIA Hardware: {dev_name} (using 'cuda:0')")
            return "cuda:0"
        print("[QwenTTSService] No discrete GPU detected, falling back to CPU")
        return "cpu"

    @staticmethod
    def empty_device_cache():
        """Safely clear VRAM cache across XPU, CUDA, or CPU."""
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            torch.xpu.empty_cache()
        elif torch.cuda.is_available():
            torch.cuda.empty_cache()

    def __init__(self, reference_audio: str | None = None, speed: float = 1.35, **kwargs):
        super().__init__(**kwargs)

        try:
            from video_templates.config import get_config

            cfg = get_config()
            workspace_root = cfg.workspace_root
            voice_dir = cfg.voice_dir
            assets_dir = cfg.assets_dir
            default_voice = cfg.default_voice_sample
        except Exception:
            workspace_root = Path(__file__).resolve().parents[2]
            assets_dir = workspace_root / "assets"
            voice_dir = assets_dir / "audio" / "voice"
            default_voice = None

        ref = reference_audio or default_voice or str(voice_dir / "tee_voice_16k.wav")
        if not os.path.isabs(ref):
            candidates = [
                workspace_root / ref,
                voice_dir / ref,
                assets_dir / ref,
            ]
            resolved = next((str(c) for c in candidates if c.is_file()), ref)
            self.reference_audio = resolved
        else:
            self.reference_audio = ref

        self.speed = speed

        # Accurate reference transcripts for Qwen3-TTS zero-shot voice cloning
        known_transcripts = {
            "contemplative": "Whenever I feel overwhelmed by research, I walk down to the sea, watching the tide move with patient, quiet purpose.",
            "conversational": "There is a quiet art to spending Sunday alone in an English town. You grab a warm coffee and just watch the morning wake up.",
            "earnest": "Nobody warns you about the silence when you move 5,000 miles across the world and your whole life fits in two suitcases.",
            "tee_voice_16k": "Plostidium Modulinum is generally diverse, gram-positive, spoof forming, obligate and row."
        }

        ref_stem = Path(self.reference_audio).stem.lower()
        matched_text = None
        for key, text in known_transcripts.items():
            if key in ref_stem:
                matched_text = text
                break

        self.reference_text = matched_text or "Whenever I feel overwhelmed by research, I walk down to the sea, watching the tide move with patient, quiet purpose."

        if not os.path.exists(self.reference_audio):
            raise FileNotFoundError(f"Reference audio not found: {self.reference_audio}.")

        self.device = self.get_optimal_device()
        print(f"[QwenTTSService] Loading Qwen3-TTS 0.6B Base Model into {self.device.upper()}...")
        try:
            dtype = torch.bfloat16 if self.device.startswith("cuda") else torch.float32
            model_options = {"attn_implementation": "eager"} if self.device == "xpu" else {}
            model_source = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
            if os.environ.get("HF_HUB_OFFLINE") == "1":
                from huggingface_hub import snapshot_download

                # Qwen's repo-id loader calls the model API even when weights are cached.
                model_source = snapshot_download(
                    model_source,
                    revision="5d83992436eae1d760afd27aff78a71d676296fc",
                    local_files_only=True,
                )
            self.model = Qwen3TTSModel.from_pretrained(
                model_source,
                device_map=self.device,
                dtype=dtype,
                **model_options,
            )
            print(f"[QwenTTSService] Ready to clone on {self.device.upper()}!")
        except Exception as e:
            raise RuntimeError(f"Failed to load Qwen3-TTS model: {e}") from e

    def chunk_text(self, text: str):
        """
        Splits text into cohesive rhetorical units only when necessary to avoid OOM.
        Short sentences under 25 words are preserved intact to maintain continuous pitch contour and natural cadence.
        """
        words = text.split()
        if len(words) <= 25 and len(text) <= 180:
            return [text.strip()]

        # Split on standard sentence delimiters for longer paragraphs
        sentences = re.split(r'(?<=[.!?]) +', text)
        return [s.strip() for s in sentences if s.strip()]

    def generate_from_text(self, text: str, cache_dir: str = None, path: str = None) -> dict:
        if cache_dir is None:
            cache_dir = self.cache_dir

        input_data = {
            "input_text": text,
            "service": "qwen3-tts",
            "reference_audio": self.reference_audio,
            "speed": self.speed
        }

        cached_result = self.get_cached_result(input_data, cache_dir)
        if cached_result is not None:
            return cached_result

        if path is None:
            audio_hash = hashlib.sha256(str(input_data).encode('utf-8')).hexdigest()[:12]
            audio_path = audio_hash + ".wav"
            file_path = os.path.join(cache_dir, audio_path)
        else:
            file_path = path
            audio_path = os.path.basename(file_path)

        print(f"[QwenTTSService] Generating natural speech for: '{text}'")
        sentences = self.chunk_text(text)

        all_wavs = []
        sample_rate = None

        for idx, sentence in enumerate(sentences):
            # Qwen generation with natural temperature and repetition penalty for vocal dynamics
            wavs, sr = self.model.generate_voice_clone(
                text=sentence,
                language="English",
                ref_audio=self.reference_audio,
                ref_text=self.reference_text,
                temperature=0.85,
                repetition_penalty=1.05,
            )
            sample_rate = sr

            # Inject a natural 320ms breath pause between multi-sentence chunks
            if idx > 0 and sample_rate is not None:
                breath_silence = np.zeros(int(sample_rate * 0.32), dtype=np.float32)
                all_wavs.append(breath_silence)

            all_wavs.append(wavs[0])
            # Clear cache to prevent cumulative OOM
            self.empty_device_cache()

        final_audio = np.concatenate(all_wavs)

        # Qwen output is float32 [-1, 1], convert to int16 for wavfile
        audio_int16 = np.clip(final_audio * 32767, -32768, 32767).astype(np.int16)
        wavfile.write(file_path, sample_rate, audio_int16)

        # High-Fidelity Broadcast Vocal Chain (shared with speech_enhancer):
        # 1. Highpass at 75Hz (removes low-end rumble while preserving chest resonance)
        # 2. Parametric EQ dip at 220Hz (cleans up boxy mud)
        # 3. Presence EQ boost at 3.2kHz (brings forward vocal throw, consonant attack, and diction)
        # 4. Air boost at 10kHz (adds modern high-end clarity)
        # 5. Transparent leveler (slow 25ms attack leaves word-initial throw intact; 1.8:1 ratio avoids squash)
        # 6. Broadcast loudness normalization at -16 LUFS with wide dynamic range (LRA=14)
        from video_templates.core.speech_enhancer import apply_broadcast_mastering
        if apply_broadcast_mastering(file_path, sample_rate=sample_rate):
            print(f"[QwenTTSService] Applied Broadcast Vocal Mastering to: {audio_path}")

        json_dict = {
            "input_text": text,
            "input_data": input_data,
            "original_audio": audio_path,
        }

        return json_dict
