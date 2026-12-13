"""
speech_enhancer.py - Advanced Speech Prosody & Pronunciation Enhancer
Inspired by VoiceStudio & ElevenLabs architectures.
Provides:
  1. Exact mathematical silence splicing for [pause], [pause 500ms], [pause 1.2s] tags.
  2. Inline phonetic overrides: Word[[Phonetic]] -> spoken='Phonetic', display='Word'.
  3. Centralized pronunciation dictionary support for regional proper nouns.
  4. Audio array concatenation with exact silence gaps.
"""

import os
import re
import json
from pathlib import Path
import numpy as np
import soundfile as sf
import scipy.io.wavfile as wavfile
import subprocess
import urllib.parse

from ..config import REPO_ROOT, get_config

WORKSPACE_ROOT = REPO_ROOT
DEFAULT_PRONUNCIATION_DICT = WORKSPACE_ROOT / "assets" / "audio" / "voice" / "pronunciations.json"


def load_pronunciation_dictionary(dict_path=None) -> dict:
    """Load phonetic pronunciation overrides from JSON file."""
    path = Path(dict_path) if dict_path else get_config().pronunciations_file
    if not path.is_file():
        path = DEFAULT_PRONUNCIATION_DICT
    if path.is_file():
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[SpeechEnhancer] Warning: Could not read pronunciation dict {path}: {e}")
    return {}


BROADCAST_VOCAL_FILTER_CHAIN = (
    "highpass=f=75,"
    "equalizer=f=220:width_type=o:width=1.0:g=-1.5,"
    "equalizer=f=3200:width_type=o:width=1.2:g=2.2,"
    "equalizer=f=10000:width_type=h:width=2000:g=1.5,"
    "acompressor=threshold=-18dB:ratio=1.8:attack=25:release=120:makeup=2,"
    "loudnorm=I=-16:TP=-1.5:LRA=14"
)


def apply_broadcast_mastering(wav_path: str | Path, sample_rate: int = 24000) -> bool:
    """
    Apply high-fidelity broadcast vocal chain via FFmpeg:
    75Hz highpass, 220Hz mud reduction, 3.2kHz presence throw, 10kHz air boost,
    transparent compression, and EBU R128 (-16 LUFS) normalization.
    """
    tmp_master = str(wav_path) + ".master.wav"
    try:
        subprocess.run([
            "ffmpeg", "-y", "-i", str(wav_path),
            "-af", BROADCAST_VOCAL_FILTER_CHAIN,
            "-ar", str(sample_rate), "-ac", "1",
            tmp_master
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import shutil
        shutil.move(tmp_master, str(wav_path))
        return True
    except Exception as exc:
        print(f"[SpeechEnhancer] Warning: broadcast mastering failed: {exc}")
        if os.path.exists(tmp_master):
            os.remove(tmp_master)
        return False


class VoiceStudioTTSClient:
    """
    OpenAI-compatible TTS client for local VoiceStudio (http://127.0.0.1:3900/v1)
    or external OpenAI-compatible endpoints.
    """
    def __init__(self, api_url: str = None, voice: str = "default", model: str = "tts-1"):
        self.api_url = (api_url or os.environ.get("VOICESTUDIO_URL") or "http://127.0.0.1:3900/v1").rstrip("/")
        parsed = urllib.parse.urlparse(self.api_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("VoiceStudio URL must be an HTTP(S) endpoint")
        if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Remote VoiceStudio endpoints must use HTTPS")
        self.voice = voice
        self.model = model

    def is_available(self) -> bool:
        """Check if VoiceStudio API is running and responding."""
        import urllib.request
        try:
            req = urllib.request.Request(f"{self.api_url}/models", headers={"User-Agent": "Videofy/1.0"})
            # URL policy is enforced in __init__.
            with urllib.request.urlopen(req, timeout=1.5) as resp:  # nosec B310
                return resp.status == 200
        except Exception:
            return False

    def generate_from_text(self, text: str, path: str):
        """Send text to VoiceStudio /v1/audio/speech and save output WAV."""
        import urllib.request
        payload = json.dumps({
            "model": self.model,
            "input": text,
            "voice": self.voice,
            "response_format": "wav"
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.api_url}/audio/speech",
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Videofy/1.0"},
            method="POST"
        )
        # URL policy is enforced in __init__. Limit responses to prevent a
        # misconfigured endpoint from exhausting memory or disk.
        with urllib.request.urlopen(req, timeout=60.0) as resp:  # nosec B310
            audio_bytes = resp.read(100 * 1024 * 1024 + 1)
        if not audio_bytes or len(audio_bytes) > 100 * 1024 * 1024:
            raise RuntimeError("VoiceStudio returned an empty or oversized audio response")
        output_path = Path(path)
        temp_path = output_path.with_name(f".{output_path.name}.part")
        try:
            with open(temp_path, "wb") as f:
                f.write(audio_bytes)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, output_path)
        finally:
            temp_path.unlink(missing_ok=True)
        apply_broadcast_mastering(path)


def get_tts_service(
    backend: str = "auto",
    reference_audio: str = None,
    speed: float = 0.92,
    voicestudio_url: str = None,
    voice_id: str = "default"
):
    """
    Factory to return either VoiceStudioTTSClient or local QwenTTSService.
    backend can be: 'voicestudio', 'local', or 'auto' (detects VoiceStudio, falls back to Qwen).
    """
    if backend in ["voicestudio", "auto"]:
        client = VoiceStudioTTSClient(api_url=voicestudio_url, voice=voice_id)
        if backend == "voicestudio" or client.is_available():
            print(f"[SpeechEnhancer] Using VoiceStudio endpoint: {client.api_url}")
            return client
    
    from video_templates.core.qwen_tts_service import QwenTTSService
    return QwenTTSService(reference_audio=reference_audio, speed=speed)



def parse_spoken_and_display_text(raw_text: str, custom_dict: dict = None) -> dict:
    """
    Parses a raw narration string into:
      1. Chunks of alternating speech and pauses.
      2. clean_display: Clean text for subtitles (preserves proper spelling, strips tags).
      3. clean_spoken: Full text with phonetic replacements for TTS.
    
    Supported Syntax:
      - [pause] -> 350ms silence
      - [pause 500ms] -> 500ms silence
      - [pause 1.5s] -> 1500ms silence
      - [breath] -> 250ms soft breath pause
      - Word[[Phonetic]] -> 'Word' in subtitles, 'Phonetic' in voiceover
      - [[Phonetic]] -> 'Phonetic' in both
    """
    if not raw_text:
        return {"chunks": [], "clean_display": "", "clean_spoken": ""}

    merged_dict = load_pronunciation_dictionary()
    if custom_dict:
        merged_dict.update(custom_dict)

    # 1. Process inline phonetic overrides: Word[[Phonetic]] or [[Phonetic]]
    def repl_inline(match):
        disp = match.group(1) or ""
        phonetic = match.group(2)
        if not disp:
            disp = phonetic
        return f"__PRON__{disp}__{phonetic}__"

    pattern_inline = r'([A-Za-z0-9\'-]+)?\[\[([^\]]+)\]\]'
    processed = re.sub(pattern_inline, repl_inline, raw_text)

    # 2. Normalize [breath] tag to [pause 250ms]
    processed = re.sub(r'\[breath\]', '[pause 250ms]', processed, flags=re.IGNORECASE)

    # 3. Match pause tags: [pause], [pause 400ms], [pause 1.5s]
    pause_pattern = r'\[pause(?:\s+(\d+(?:\.\d+)?)(ms|s)?)?\]'
    tokens = re.split(f'({pause_pattern})', processed, flags=re.IGNORECASE)

    chunks = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok:
            i += 1
            continue

        m_pause = re.match(f'^{pause_pattern}$', tok, flags=re.IGNORECASE)
        if m_pause:
            val_str = m_pause.group(1)
            unit = (m_pause.group(2) or "ms").lower()
            if val_str is None:
                duration = 0.35  # default 350ms
            else:
                val = float(val_str)
                duration = val / 1000.0 if unit == "ms" else val
            
            duration = max(0.05, min(duration, 5.0))  # clamp between 50ms and 5s
            chunks.append({"type": "pause", "duration": duration})
            # Skip regex internal capturing groups
            i += 3
            continue

        # Text chunk: decode PRON tokens and apply global pronunciation dictionary
        text_disp = tok
        text_spoken = tok

        pron_unpack_re = r'__PRON__([^_]+)__([^_]+)__'
        text_disp = re.sub(pron_unpack_re, lambda m: m.group(1), text_disp)
        text_spoken = re.sub(pron_unpack_re, lambda m: m.group(2), text_spoken)

        # Apply global pronunciation dictionary to text_spoken
        for word, phonetic in merged_dict.items():
            pattern_word = rf'\b{re.escape(word)}\b'
            text_spoken = re.sub(pattern_word, phonetic, text_spoken, flags=re.IGNORECASE)

        clean_d = text_disp.strip()
        clean_s = text_spoken.strip()
        if clean_d or clean_s:
            chunks.append({
                "type": "text",
                "spoken": clean_s,
                "display": clean_d
            })
        i += 1

    clean_display = " ".join([c["display"] for c in chunks if c["type"] == "text" and c["display"]])
    clean_spoken = " ... ".join([c["spoken"] for c in chunks if c["type"] == "text" and c["spoken"]])

    # Clean double spaces
    clean_display = re.sub(r'\s+', ' ', clean_display).strip()
    clean_spoken = re.sub(r'\s+', ' ', clean_spoken).strip()

    return {
        "chunks": chunks,
        "clean_display": clean_display,
        "clean_spoken": clean_spoken
    }


def synthesize_enhanced_phrase_audio(
    tts_service,
    parsed_info: dict,
    out_wav: Path,
    sample_rate: int = 24000
) -> float:
    """
    Synthesizes speech across text chunks and splices exact silence arrays for pause chunks.
    Saves the mastered output WAV and returns the exact audio duration in seconds.
    """
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    chunks = parsed_info.get("chunks", [])

    if not chunks:
        silence = np.zeros(sample_rate, dtype=np.int16)
        wavfile.write(str(out_wav), sample_rate, silence)
        return 1.0

    text_chunks = [c for c in chunks if c["type"] == "text"]
    pause_chunks = [c for c in chunks if c["type"] == "pause"]

    # If only 1 simple text chunk and no pauses, generate directly
    if len(chunks) == 1 and chunks[0]["type"] == "text":
        tts_service.generate_from_text(chunks[0]["spoken"], path=str(out_wav))
        data, sr = sf.read(str(out_wav))
        return len(data) / sr

    # Multi-chunk synthesis: generate each text piece, create silence arrays, concatenate
    all_audio_segments = []
    tmp_dir = out_wav.parent / f"_tmp_{out_wav.stem}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        for idx, chunk in enumerate(chunks):
            if chunk["type"] == "pause":
                silence_len = int(sample_rate * chunk["duration"])
                silence_arr = np.zeros(silence_len, dtype=np.float32)
                all_audio_segments.append(silence_arr)
            elif chunk["type"] == "text":
                sub_txt = chunk["spoken"]
                if not sub_txt:
                    continue
                sub_wav = tmp_dir / f"chunk_{idx}.wav"
                tts_service.generate_from_text(sub_txt, path=str(sub_wav))
                sub_data, sub_sr = sf.read(str(sub_wav))
                if sub_sr != sample_rate:
                    import librosa
                    sub_data = librosa.resample(sub_data.astype(np.float32), orig_sr=sub_sr, target_sr=sample_rate)
                all_audio_segments.append(sub_data.astype(np.float32))

        if not all_audio_segments:
            final_audio = np.zeros(sample_rate, dtype=np.float32)
        else:
            final_audio = np.concatenate(all_audio_segments)

        audio_int16 = np.clip(final_audio * 32767, -32768, 32767).astype(np.int16)
        wavfile.write(str(out_wav), sample_rate, audio_int16)

        # Run broadcast vocal mastering on the assembled track
        apply_broadcast_mastering(out_wav, sample_rate=sample_rate)

    finally:
        import shutil
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)

    data, sr = sf.read(str(out_wav))
    return len(data) / sr
