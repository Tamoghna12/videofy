"""
voiceover.py - AI Zero-Shot Cloned Voiceover & Kinetic Highlighted Subtitle Engine
Bridges Videofy with the local Qwen3-TTS 0.6B GPU service in the 'kitten'
environment to synthesize personalized narration with word-by-word highlighted
kinetic subtitles and spaced narrative timing across the video timeline.
"""

import os
import sys
import re
import json
import difflib
import subprocess
import tempfile
import numpy as np
import scipy.io.wavfile as wavfile
from pathlib import Path

from ..config import REPO_ROOT, get_config
from .render_cache import VoiceoverCache, voiceover_cache_key

WORKSPACE_ROOT = REPO_ROOT
DEFAULT_CACHE_DIR = WORKSPACE_ROOT / ".videofy_cache"
VOICE_DIR = WORKSPACE_ROOT / "assets" / "audio" / "voice"
DEFAULT_REF_AUDIO = VOICE_DIR / "tee_voice_16k.wav"


def _active_voice_dir() -> Path:
    cfg_voice = get_config().voice_dir
    return cfg_voice if cfg_voice.exists() else VOICE_DIR


def resolve_voice_sample(sample_name_or_profile=None) -> Path:
    """
    Resolve a cloned voice reference audio file by filename, tag, or profile archetype.
    Supports profiles like 'contemplative', 'conversational', 'earnest', or custom filenames.
    Falls back to configured default voice sample or DEFAULT_REF_AUDIO if not found.
    """
    if not sample_name_or_profile:
        configured = get_config().default_voice_sample
        if configured:
            sample_name_or_profile = configured
        else:
            return DEFAULT_REF_AUDIO

    p = Path(sample_name_or_profile)
    if p.is_file():
        return p.resolve()

    tag = p.stem.lower().strip()
    voice_dir = _active_voice_dir()
    if voice_dir.exists():
        # Prefer single-extension audio files over accidental double-extension backups
        candidates = sorted(
            (
                f
                for f in voice_dir.glob("*")
                if f.is_file()
                and f.suffix.lower() in {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
                and not f.name.lower().endswith(".wav.wav")
            ),
            key=lambda f: f.name.casefold(),
        )
        for f in candidates:
            if f.name.lower() == str(sample_name_or_profile).lower() or f.stem.lower() == tag:
                return f.resolve()
        for f in candidates:
            if tag in f.stem.lower():
                return f.resolve()

    return DEFAULT_REF_AUDIO


def get_voiceover_python() -> Path:
    """Resolve the python interpreter capable of running Qwen-TTS and faster-whisper."""
    for env_key in ("VIDEOFY_VOICE_PYTHON", "VOICEOVER_PYTHON"):
        env_py = os.environ.get(env_key)
        if env_py and Path(env_py).is_file():
            return Path(env_py)
    candidates = [
        Path.home() / "anaconda3/envs/kitten/bin/python",
        Path.home() / "miniconda3/envs/kitten/bin/python",
        Path(sys.executable),
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return Path(sys.executable)


def is_voiceover_available() -> bool:
    """Check if the local voice cloning environment and voice sample are available."""
    py = get_voiceover_python()
    return py.is_file() and DEFAULT_REF_AUDIO.is_file()


def get_audio_duration(audio_path: Path) -> float:
    """Get the exact duration in seconds of an audio file via ffprobe."""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "csv=p=0",
        str(audio_path)
    ]
    res = subprocess.check_output(cmd).decode("utf-8").strip()
    return float(res)


def format_ass_time(seconds: float) -> str:
    """Format seconds into ASS timestamp string: H:MM:SS.cs"""
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = seconds % 60
    centis = int((secs - int(secs)) * 100)
    return f"{hrs}:{mins:02d}:{int(secs):02d}.{centis:02d}"


def parse_narration_phrases(text: str) -> list[str]:
    """
    Parse a narration script into spaced narrative phrases.
    Supports delimiter '|', double newlines, or sentence boundaries.
    """
    if " | " in text:
        parts = [p.strip() for p in text.split(" | ") if p.strip()]
    elif "\n\n" in text:
        parts = [p.strip() for p in text.split("\n\n") if p.strip()]
    elif "\n" in text:
        parts = [p.strip() for p in text.split("\n") if p.strip()]
    else:
        # Split on sentence terminals if multi-sentence
        sentences = re.split(r'(?<=[.!?])\s+', text)
        sentences = [s.strip() for s in sentences if s.strip()]
        if len(sentences) > 3:
            # Group into 3 balanced parts
            k, m = divmod(len(sentences), 3)
            parts = [
                " ".join(sentences[i*k + min(i, m):(i+1)*k + min(i+1, m)])
                for i in range(3)
            ]
        else:
            parts = sentences

    return [p for p in parts if p]


def detect_voice_onset(wav_path: str | Path, threshold_ratio: float = 0.04) -> float:
    """Detect the earliest acoustic voice onset in seconds within the first 2 seconds of audio."""
    try:
        sr, data = wavfile.read(str(wav_path))
        if data.ndim > 1:
            data = data[:, 0]
        max_samples = min(len(data), int(sr * 2.0))
        data_abs = np.abs(data[:max_samples])
        if len(data_abs) == 0:
            return 0.0
        peak = float(np.max(data_abs))
        if peak == 0:
            return 0.0
        thresh = peak * threshold_ratio
        indices = np.where(data_abs > thresh)[0]
        if len(indices) == 0:
            return 0.0
        return float(indices[0] / sr)
    except Exception:
        return 0.0


def _norm_word(text: str) -> str:
    """Normalize word to lowercase alphanumeric characters only."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def align_tokens_to_whisper(
    orig_tokens: list[str],
    whisper_words: list[dict],
    dur: float = 0.0,
    wav_path: str | Path | None = None,
) -> list[dict]:
    """
    Robust monotonic alignment of canonical display tokens to Whisper acoustic words.
    Handles:
      - Split compound/hyphenated words (e.g. 'twenty-second.' -> ['twenty', '-second.'])
      - Multi-token contractions & phonetic subwords
      - Whisper hallucinations / repetitions (e.g. repeated words in silence)
      - Acoustic voice onset clamping to prevent leading dead-air highlight
      - Skipped short words (interpolated smoothly between adjacent matched anchors)
      - Zero/negative duration timestamp glitches
    """
    if not orig_tokens:
        return []
    if not whisper_words:
        step = dur / len(orig_tokens) if dur > 0 else 0.5
        return [
            {"word": tok, "start": round(i * step, 2), "end": round((i + 1) * step, 2)}
            for i, tok in enumerate(orig_tokens)
        ]

    # Clean zero or negative duration glitches in whisper_words
    cleaned_ww: list[dict] = []
    for w in whisper_words:
        st = float(w["start"])
        et = float(w["end"])
        if et <= st:
            et = st + 0.12
        cleaned_ww.append({
            "word": str(w["word"]),
            "norm": _norm_word(str(w["word"])),
            "start": st,
            "end": et,
        })

    # Clamp first word start to acoustic voice onset if available
    if wav_path and cleaned_ww:
        onset = detect_voice_onset(wav_path)
        if onset > 0.08 and cleaned_ww[0]["start"] < onset:
            cleaned_ww[0]["start"] = round(onset, 2)
            if cleaned_ww[0]["end"] <= cleaned_ww[0]["start"]:
                cleaned_ww[0]["end"] = cleaned_ww[0]["start"] + 0.25

    # Monotonically match each orig_token to one or more contiguous whisper words
    w_idx = 0
    num_w = len(cleaned_ww)
    matched_ranges: list[tuple[int, float | None, float | None]] = []

    for o_idx, o_tok in enumerate(orig_tokens):
        o_norm = _norm_word(o_tok)
        if not o_norm:
            matched_ranges.append((o_idx, None, None))
            continue

        best_match = None
        best_score = 0.0
        best_span = (w_idx, w_idx)

        # Look ahead up to 5 whisper words from current w_idx
        for k in range(w_idx, min(num_w, w_idx + 5)):
            cand_norm = cleaned_ww[k]["norm"]
            score = difflib.SequenceMatcher(None, o_norm, cand_norm).ratio()
            if score > best_score:
                best_score = score
                best_match = (cleaned_ww[k]["start"], cleaned_ww[k]["end"])
                best_span = (k, k + 1)

            # Check compound match (concatenation of up to 3 whisper words)
            compound_norm = cand_norm
            for m in range(k + 1, min(num_w, k + 3)):
                compound_norm += cleaned_ww[m]["norm"]
                c_score = difflib.SequenceMatcher(None, o_norm, compound_norm).ratio()
                if c_score > best_score:
                    best_score = c_score
                    best_match = (cleaned_ww[k]["start"], cleaned_ww[m]["end"])
                    best_span = (k, m + 1)

        if best_match and best_score >= 0.65:
            matched_ranges.append((o_idx, best_match[0], best_match[1]))
            w_idx = best_span[1]
        else:
            matched_ranges.append((o_idx, None, None))

    # Interpolate gaps between valid anchors
    anchors = [(idx, st, et) for idx, st, et in matched_ranges if st is not None and et is not None]
    if not anchors:
        step = dur / len(orig_tokens) if dur > 0 else 0.5
        return [
            {"word": tok, "start": round(i * step, 2), "end": round((i + 1) * step, 2)}
            for i, tok in enumerate(orig_tokens)
        ]

    final_timings: dict[int, tuple[float, float]] = {}
    for idx, st, et in anchors:
        final_timings[idx] = (st, et)

    # Left edge (before first anchor)
    first_idx, first_st, _ = anchors[0]
    if first_idx > 0:
        lead_step = max(0.2, first_st / (first_idx + 1))
        for i in range(first_idx):
            s = max(0.0, first_st - (first_idx - i) * lead_step)
            final_timings[i] = (s, s + lead_step)

    # Between anchors
    for a in range(len(anchors) - 1):
        idx1, _, et1 = anchors[a]
        idx2, st2, _ = anchors[a + 1]
        unmatched_count = idx2 - idx1 - 1
        if unmatched_count > 0:
            gap = max(0.1, st2 - et1)
            step = gap / unmatched_count
            for step_i, i in enumerate(range(idx1 + 1, idx2)):
                s = et1 + step_i * step
                final_timings[i] = (s, s + step)

    # Right edge (after last anchor)
    last_idx, _, last_et = anchors[-1]
    tail_count = len(orig_tokens) - 1 - last_idx
    if tail_count > 0:
        tail_dur = max(0.5, (dur - last_et) if dur > last_et else tail_count * 0.4)
        tail_step = tail_dur / tail_count
        for step_i, i in enumerate(range(last_idx + 1, len(orig_tokens))):
            s = last_et + step_i * tail_step
            final_timings[i] = (s, s + tail_step)

    # Emit strictly non-decreasing timestamps
    results: list[dict] = []
    prev_end = 0.0
    for i, tok in enumerate(orig_tokens):
        st, et = final_timings.get(i, (prev_end, prev_end + 0.3))
        st = max(prev_end, st)
        et = max(st + 0.08, et)
        results.append({
            "word": tok,
            "start": round(st, 2),
            "end": round(et, 2),
        })
        prev_end = st + 0.05

    return results


def synthesize_phrases_batch(
    phrases: list[str],
    output_dir: Path,
    reference_audio: Path = None,
    speed: float = 0.92,
    tts_backend: str = "auto",
    custom_pronunciations: dict = None,
    cache_dir: Path | str | None = None,
    use_cache: bool = True,
) -> list[dict]:
    """
    Synthesize a list of voiceover phrases using Qwen3-TTS / VoiceStudio with exact pause splicing
    and extract word-level timestamps using WhisperModel in the isolated python environment.
    Decouples clean subtitle text from phonetic pronunciation for natural speaking cadence.
    Reuses content-addressed cached phrase WAVs and word timestamps across renders when unchanged.
    Returns list of phrase dicts: [{"index": i, "text": ..., "wav_file": ..., "duration": ..., "words": [...]}]
    """
    ref_audio = resolve_voice_sample(reference_audio)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    clean_phrases = [p.strip() for p in phrases if p and p.strip()]
    if not clean_phrases:
        return []

    vox_cache = VoiceoverCache(
        cache_dir if cache_dir is not None else DEFAULT_CACHE_DIR,
        enabled=use_cache,
    )
    resolved_by_index: dict[int, dict] = {}
    missing_items: list[tuple[int, str, str]] = []

    for i, phrase in enumerate(clean_phrases):
        key = voiceover_cache_key(
            phrase,
            ref_audio,
            speed=speed,
            tts_backend=tts_backend,
            custom_pronunciations=custom_pronunciations,
        )
        target_wav = output_dir / f"phrase_{i}.wav"
        cached = vox_cache.get(key, target_wav)
        if cached is not None:
            cached["index"] = i
            resolved_by_index[i] = cached
        else:
            missing_items.append((i, phrase, key))

    if not missing_items:
        print(
            f"\n[Voiceover] ♻️ Reused all {len(clean_phrases)} cached phrase(s) "
            f"(voice={ref_audio.stem}, speed={speed:.2f}x)"
        )
        return [resolved_by_index[i] for i in range(len(clean_phrases))]

    py_bin = get_voiceover_python()
    if not is_voiceover_available():
        raise RuntimeError(f"Voiceover environment not ready: {py_bin}")

    print(
        f"\n[Voiceover] Synthesizing {len(missing_items)}/{len(clean_phrases)} phrases "
        f"({vox_cache.hits} cached, voice={ref_audio.stem}, speed={speed:.2f}x, backend={tts_backend})..."
    )

    tmp_json_req = output_dir / "_voiceover_req.json"
    tmp_json_res = output_dir / "_voiceover_res.json"

    req_payload = {
        "phrases": [phrase for _, phrase, _ in missing_items],
        "ref_audio": str(ref_audio),
        "speed": float(speed),
        "out_dir": str(output_dir),
        "tts_backend": tts_backend,
        "custom_pronunciations": custom_pronunciations or {}
    }
    tmp_json_req.write_text(json.dumps(req_payload), encoding="utf-8")

    runner_code = f"""
import sys, os, json
sys.path.append({json.dumps(str(WORKSPACE_ROOT))})
from video_templates.core.speech_enhancer import (
    parse_spoken_and_display_text,
    synthesize_enhanced_phrase_audio,
    get_tts_service
)
from video_templates.core.voiceover import align_tokens_to_whisper
from faster_whisper import WhisperModel
import torch

with open({json.dumps(str(tmp_json_req))}, encoding="utf-8") as f:
    req = json.load(f)

service = get_tts_service(
    backend=req.get('tts_backend', 'auto'),
    reference_audio=req['ref_audio'],
    speed=req['speed']
)

w_dev = 'cuda' if torch.cuda.is_available() else 'cpu'
w_comp = 'float16' if w_dev == 'cuda' else 'int8'
try:
    whisper = WhisperModel('base', device=w_dev, compute_type=w_comp, local_files_only=True)
except Exception:
    whisper = WhisperModel('base', device=w_dev, compute_type=w_comp)

results = []
total_phrases = len(req['phrases'])
for i, phrase in enumerate(req['phrases']):
    parsed = parse_spoken_and_display_text(
        phrase,
        custom_dict=req.get('custom_pronunciations')
    )
    clean_display = parsed['clean_display']
    preview_txt = clean_display if len(clean_display) <= 52 else clean_display[:49] + "..."
    print(f"[Voiceover {{i + 1}}/{{total_phrases}}] Synthesizing: {{preview_txt}}", flush=True)

    out_wav = os.path.join(req['out_dir'], f"phrase_missing_{{i}}.wav")
    if not (os.path.isfile(out_wav) and os.path.getsize(out_wav) > 10000):
        dur = synthesize_enhanced_phrase_audio(service, parsed, out_wav)
    else:
        import subprocess
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out_wav]
        dur = float(subprocess.check_output(cmd).decode().strip())

    # Align Whisper word timestamps with clean visual prompt (no bracket tags)
    segments, _ = whisper.transcribe(out_wav, word_timestamps=True, initial_prompt=clean_display)
    whisper_words = []
    for seg in segments:
        for w in seg.words:
            w_text = w.word.strip()
            if w_text:
                whisper_words.append({{
                    "word": w_text,
                    "start": float(w.start),
                    "end": float(w.end)
                }})

    orig_tokens = clean_display.split()
    words = align_tokens_to_whisper(orig_tokens, whisper_words, dur=dur, wav_path=out_wav)

    results.append({{
        "index": i,
        "text": clean_display,
        "raw_text": phrase,
        "wav_file": out_wav,
        "duration": dur,
        "words": words
    }})

with open({json.dumps(str(tmp_json_res))}, "w", encoding="utf-8") as f:
    json.dump(results, f)

print("SPACED_SYNTHESIS_SUCCESS")
"""

    env = os.environ.copy()
    for k in ["CONDA_PREFIX", "CONDA_DEFAULT_ENV", "CONDA_PROMPT_MODIFIER", "PYTHONPATH"]:
        env.pop(k, None)
    env["PYTHONUTF8"] = "1"
    env.setdefault("VIDEOFY_TTS_DEVICE", "cpu")
    env.setdefault("HF_HUB_OFFLINE", "1")
    env.setdefault("TRANSFORMERS_OFFLINE", "1")

    try:
        proc = subprocess.Popen(
            [str(py_bin), "-c", runner_code],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        stdout_lines: list[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            stdout_lines.append(line)
            if line.startswith("[Voiceover "):
                print(f"  {line}", flush=True)
            elif line.startswith("[QwenTTSService]") and any(
                marker in line for marker in ("Detected", "Ready to clone", "falling back", "explicitly selected")
            ):
                print(line, flush=True)
        stderr_out = proc.stderr.read() if proc.stderr is not None else ""
        ret = proc.wait()
        if ret != 0:
            raise subprocess.CalledProcessError(
                ret,
                [str(py_bin), "-c", runner_code],
                output="\n".join(stdout_lines),
                stderr=stderr_out,
            )
    except subprocess.CalledProcessError as e:
        err = e.stderr or e.output or str(e)
        raise RuntimeError(f"Voiceover synthesis failed:\n{err}")

    if not tmp_json_res.is_file():
        raise RuntimeError("Synthesis response file was not created.")

    synthesized_rows = json.loads(tmp_json_res.read_text(encoding="utf-8"))
    tmp_json_req.unlink(missing_ok=True)
    tmp_json_res.unlink(missing_ok=True)

    for (orig_idx, _, key), item in zip(missing_items, synthesized_rows):
        missing_wav = Path(item["wav_file"])
        final_wav = output_dir / f"phrase_{orig_idx}.wav"
        if missing_wav != final_wav:
            os.replace(missing_wav, final_wav)
        item["index"] = orig_idx
        item["wav_file"] = str(final_wav)
        vox_cache.put(key, final_wav, item)
        resolved_by_index[orig_idx] = item

    return [resolved_by_index[i] for i in range(len(clean_phrases))]


def build_timeline_voiceover(
    phrase_data: list[dict],
    start_times: list[float],
    total_duration: float,
    output_dir: Path,
    font_size: int = 50,
    margin_v: int = 360,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    margin_lr: int = 80
) -> dict:
    """
    Assembles pre-synthesized voiceover phrases into a single timeline audio track
    and produces word-level kinetic highlighted ASS subtitles.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    num_phrases = len(phrase_data)
    MIN_PHRASE_BREATH_GAP = 0.85  # Minimum 850ms silence between distinct narration phrases

    explicit_starts = start_times is not None and len(start_times) > 0
    if explicit_starts:
        calc_starts = [float(s) for s in start_times]
        # Pad if fewer starts provided than phrases
        while len(calc_starts) < num_phrases:
            prev_idx = len(calc_starts) - 1
            prev_end = calc_starts[prev_idx] + phrase_data[prev_idx]["duration"]
            calc_starts.append(prev_end + MIN_PHRASE_BREATH_GAP)
        calc_starts = calc_starts[:num_phrases]
    else:
        # Generate initial pacing
        calc_starts = [1.5]
        for i in range(1, num_phrases):
            prev_end = calc_starts[i - 1] + phrase_data[i - 1]["duration"]
            calc_starts.append(prev_end + MIN_PHRASE_BREATH_GAP)

    # Curated scene timings already include their lead/tail gaps. Adding a second
    # breath gap here shifts narration off its shots and can clip the final line.
    # Automatically spaced narration retains the default breath gap.
    for i in range(1, num_phrases):
        prev_end = calc_starts[i - 1] + phrase_data[i - 1]["duration"]
        earliest_allowed = prev_end + (0.0 if explicit_starts else MIN_PHRASE_BREATH_GAP)
        if calc_starts[i] < earliest_allowed:
            calc_starts[i] = earliest_allowed
    start_times = calc_starts

    ducking_intervals = []
    sample_rate = 24000
    latest_voice_end = max(start_times[i] + phrase_data[i]["duration"] for i in range(num_phrases)) + 1.2
    effective_timeline_dur = max(total_duration, latest_voice_end)
    timeline_audio_samples = int(effective_timeline_dur * sample_rate)
    full_audio_buffer = np.zeros(timeline_audio_samples, dtype=np.int16)


    for i, item in enumerate(phrase_data):
        t_start = start_times[i]
        dur = item["duration"]
        words = [dict(w) for w in item.get("words", [])]
        first_word_st = float(words[0]["start"]) if words else 0.0
        lead_trim = max(0.0, first_word_st - 0.08) if first_word_st > 0.20 else 0.0
        if lead_trim > 0.0:
            for w in words:
                w["start"] = round(max(0.0, float(w["start"]) - lead_trim), 3)
                w["end"] = round(max(w["start"] + 0.06, float(w["end"]) - lead_trim), 3)
        item["words"] = words
        eff_dur = max(0.5, dur - lead_trim)
        item["timeline_start"] = t_start
        item["timeline_end"] = t_start + eff_dur
        # Ducking interval follows actual spoken speech duration + natural release tail,
        # preventing leading/trailing silence padding from keeping background music ducked out.
        speech_lead = float(words[0]["start"]) if words else 0.0
        speech_tail = float(words[-1]["end"]) if words else eff_dur
        vox_speech_dur = min(eff_dur, max(0.8, speech_tail + 0.25))
        ducking_intervals.append((
            max(0.0, t_start + speech_lead),
            min(total_duration, t_start + vox_speech_dur),
        ))

        # Normalize phrases individually so TTS level variation is not exposed in the mix.
        normalized_wav = output_dir / f"normalized_phrase_{i:02d}.wav"
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-i", str(item["wav_file"]),
                "-af", "loudnorm=I=-19:LRA=7:TP=-3", "-ar", str(sample_rate),
                str(normalized_wav),
            ],
            check=True,
        )
        sr, audio_data = wavfile.read(normalized_wav)
        if sr != sample_rate:
            num_target = int(len(audio_data) * sample_rate / sr)
            audio_data = np.interp(
                np.linspace(0, len(audio_data), num_target, endpoint=False),
                np.arange(len(audio_data)),
                audio_data
            ).astype(np.int16)
        if lead_trim > 0.0:
            trim_samples = min(len(audio_data) - 1, int(lead_trim * sample_rate))
            if trim_samples > 0:
                audio_data = audio_data[trim_samples:]

        idx_start = int(t_start * sample_rate)
        idx_end = min(len(full_audio_buffer), idx_start + len(audio_data))
        insert_len = idx_end - idx_start
        if insert_len > 0:
            full_audio_buffer[idx_start:idx_end] = np.clip(
                full_audio_buffer[idx_start:idx_end].astype(np.int32) + audio_data[:insert_len].astype(np.int32),
                -32768, 32767
            ).astype(np.int16)

    timeline_wav = output_dir / "timeline_spaced_voiceover.wav"
    wavfile.write(timeline_wav, sample_rate, full_audio_buffer)

    # 3. Generate Kinetic Highlighted ASS Subtitles (Chunked into 5-6 word clauses)
    ass_file = output_dir / "kinetic_highlight_subtitles.ass"
    ass_lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default, Liberation Sans, {font_size}, &H00FFFFFF, &H000000FF, &H00000000, &H90000000, 1, 0, 0, 0, 100, 100, 1.2, 0, 1, 3.5, 2.0, 2, {margin_lr}, {margin_lr}, {margin_v}, 1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for item in phrase_data:
        t_base = item["timeline_start"]
        words = item["words"]
        if not words:
            t1_str = format_ass_time(t_base)
            t2_str = format_ass_time(item["timeline_end"])
            ass_lines.append(f"Dialogue: 0,{t1_str},{t2_str},Default,,0,0,0,,{item['text']}")
            continue

        # Split words into digestible clauses of max 6 words for cinematic clarity
        chunk_size = 6
        chunks = [words[k:k + chunk_size] for k in range(0, len(words), chunk_size)]

        for chunk_index, chunk in enumerate(chunks):
            chunk_raw = [w["word"] for w in chunk]
            c_start = t_base + chunk[0]["start"]
            c_end = t_base + chunk[-1]["end"] + 0.35
            if chunk_index + 1 < len(chunks):
                c_end = min(c_end, t_base + chunks[chunk_index + 1][0]["start"])

            # Lead in for chunk
            if chunk_index == 0 and chunk[0]["start"] > 0.08:
                lead_t1 = format_ass_time(max(0.0, c_start - 0.25))
                lead_t2 = format_ass_time(c_start)
                lead_text = " ".join([f"{{\\c&H00D0D0D0\\b0}}{w}{{\\r}}" for w in chunk_raw])
                ass_lines.append(f"Dialogue: 0,{lead_t1},{lead_t2},Default,,0,0,0,,{lead_text}")

            for w_idx, w_obj in enumerate(chunk):
                w_start = t_base + w_obj["start"]
                if w_idx + 1 < len(chunk):
                    w_end = max(w_start + 0.06, t_base + chunk[w_idx + 1]["start"])
                else:
                    w_end = max(w_start + 0.06, c_end)

                t1_str = format_ass_time(w_start)
                t2_str = format_ass_time(w_end)

                highlighted_line = []
                for j, word_str in enumerate(chunk_raw):
                    if j == w_idx:
                        highlighted_line.append(f"{{\\c&H0000D7FF\\b1}}{word_str}{{\\r}}")
                    else:
                        highlighted_line.append(f"{{\\c&H00D0D0D0\\b0}}{word_str}{{\\r}}")

                rendered_text = " ".join(highlighted_line)
                ass_lines.append(f"Dialogue: 0,{t1_str},{t2_str},Default,,0,0,0,,{rendered_text}")

    ass_file.write_text("\n".join(ass_lines), encoding="utf-8")
    print(f"  [+] Spaced Audio Track: {timeline_wav.name}")
    print(f"  [+] Kinetic Subtitles : {ass_file.name} ({len(ass_lines) - 13} word events)")

    return {
        "audio_file": timeline_wav.resolve(),
        "subtitles_ass": ass_file.resolve(),
        "ducking_intervals": ducking_intervals,
        "phrases": phrase_data
    }




def generate_spaced_story_voiceover(
    narration: str,
    total_duration: float,
    output_dir: Path,
    speed: float = 0.92,
    reference_audio: Path = None,
    font_size: int = 50,
    margin_v: int = 360,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    margin_lr: int = 80,
    start_times: list = None,
    tts_backend: str = "auto",
    custom_pronunciations: dict = None,
    cache_dir: Path | str | None = None,
    use_cache: bool = True,
) -> dict:
    """Backward-compatible wrapper: batch-synthesize and assemble timeline voiceover with pause splicing & phonetics."""
    phrases = parse_narration_phrases(narration)
    if not phrases:
        return None
    phrase_data = synthesize_phrases_batch(
        phrases=phrases,
        output_dir=output_dir,
        reference_audio=reference_audio,
        speed=speed,
        tts_backend=tts_backend,
        custom_pronunciations=custom_pronunciations,
        cache_dir=cache_dir,
        use_cache=use_cache,
    )
    return build_timeline_voiceover(
        phrase_data=phrase_data,
        start_times=start_times,
        total_duration=total_duration,
        output_dir=output_dir,
        font_size=font_size,
        margin_v=margin_v,
        play_res_x=play_res_x,
        play_res_y=play_res_y,
        margin_lr=margin_lr
    )


def generate_voiceover(
    text: str,
    output_path: Path,
    speed: float = 1.0,
    reference_audio: Path = None,
    tts_backend: str = "auto",
    custom_pronunciations: dict = None,
    cache_dir: Path | str | None = None,
    use_cache: bool = True,
) -> dict:
    """Synthesize a single voiceover audio clip with zero-shot cloned voice and speech enhancements."""
    ref_audio = resolve_voice_sample(reference_audio)
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    vox_cache = VoiceoverCache(
        cache_dir if cache_dir is not None else DEFAULT_CACHE_DIR,
        enabled=use_cache,
    )
    key = voiceover_cache_key(
        text,
        ref_audio,
        speed=speed,
        tts_backend=tts_backend,
        custom_pronunciations=custom_pronunciations,
    )
    cached = vox_cache.get(key, output_path)
    if cached is not None:
        return {
            "audio_file": output_path,
            "duration": float(cached["duration"]),
            "text": text,
        }

    py_bin = get_voiceover_python()
    if not is_voiceover_available():
        raise RuntimeError(f"Voiceover environment not ready: {py_bin}")

    runner_code = f"""
import sys, os, json
sys.path.append({json.dumps(str(WORKSPACE_ROOT))})
from video_templates.core.speech_enhancer import (
    parse_spoken_and_display_text,
    synthesize_enhanced_phrase_audio,
    get_tts_service
)
service = get_tts_service(
    backend={json.dumps(tts_backend)},
    reference_audio={json.dumps(str(ref_audio))},
    speed={float(speed)}
)
parsed = parse_spoken_and_display_text(
    {json.dumps(text)},
    custom_dict={json.dumps(custom_pronunciations or {})}
)
synthesize_enhanced_phrase_audio(service, parsed, {json.dumps(str(output_path))})
"""
    env = os.environ.copy()
    for k in ["CONDA_PREFIX", "CONDA_DEFAULT_ENV", "CONDA_PROMPT_MODIFIER", "PYTHONPATH"]:
        env.pop(k, None)
    env["PYTHONUTF8"] = "1"
    env.setdefault("VIDEOFY_TTS_DEVICE", "cpu")
    env.setdefault("HF_HUB_OFFLINE", "1")
    env.setdefault("TRANSFORMERS_OFFLINE", "1")

    subprocess.run(
        [str(py_bin), "-c", runner_code],
        env=env,
        capture_output=True,
        text=True,
        check=True
    )
    dur = get_audio_duration(output_path)
    vox_cache.put(key, output_path, {"text": text, "raw_text": text, "duration": dur, "words": []})
    return {
        "audio_file": output_path,
        "duration": dur,
        "text": text
    }
