"""
talking_head.py - Transcript-First 9:16 Talking-Head Cleaner & Edit-Plan Engine.

Provides:
  1. Cached word-level A-roll transcription via faster-whisper.
  2. Utterance segmentation and automatic dead-air / repeated-take / filler removal.
  3. Jump-cut segment generation with alternating subtle punch-in framing (1.0x <-> 1.15x)
     and exact word-timestamp remapping onto the compressed timeline.
  4. 9:16 Reels/Shorts safe-zone kinetic word-highlighted ASS caption generation.
  5. Asset discovery and editable `recipe_version: 2` edit-plan proposal for
     60-second human review prior to rendering.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from ..config import REPO_ROOT, get_config
from .conformer import probe_clip_duration
from .render_cache import source_signature
from .silence_trim import has_audio_stream
from .voiceover import align_tokens_to_whisper, format_ass_time, get_voiceover_python

TRANSCRIPT_CACHE_VERSION = 1

VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".avi", ".webm"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
OVERLAY_EXTENSIONS = frozenset({".mov", ".webm", ".png", ".apng"})

DEFAULT_FILLER_WORDS = frozenset({
    "um",
    "umm",
    "uh",
    "uhh",
    "erm",
    "er",
    "hmm",
    "hm",
    "ah",
    "ahh",
})

_NON_WORD_RE = re.compile(r"[^a-z0-9']+")
_SENTENCE_END_RE = re.compile(r"[.!?]+[\"')\]]*$")


def _normalize_word(token: str) -> str:
    return _NON_WORD_RE.sub("", str(token or "").strip().casefold())


def _normalize_tokens(text: str) -> list[str]:
    return [tok for tok in (_normalize_word(part) for part in str(text or "").split()) if tok]


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().casefold()).strip("_")
    return slug or "talking_head_reel"


def _extract_audio_16k_wav(video_path: Path, wav_path: Path) -> Path:
    """Extract 16 kHz mono PCM WAV from a video or audio clip via FFmpeg."""
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")  # nosec B603
    return wav_path


def _transcript_cache_path(video_path: Path, model_size: str, language: str | None, cache_dir: Path) -> Path:
    sig = source_signature(video_path)
    payload = json.dumps(
        {
            "v": TRANSCRIPT_CACHE_VERSION,
            "source": sig,
            "model": model_size,
            "language": language or "auto",
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return cache_dir / "transcripts" / digest[:2] / f"{digest}.json"


def _run_faster_whisper(
    wav_path: Path,
    *,
    model_size: str = "base",
    language: str | None = None,
) -> dict[str, Any]:
    """Run faster-whisper with word timestamps (in-process when installed, else voiceover Python)."""
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]

        try:
            import torch  # type: ignore[import-not-found]

            dev = "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:
            dev = "cpu"
        comp = "float16" if dev == "cuda" else "int8"
        try:
            model = WhisperModel(model_size, device=dev, compute_type=comp, local_files_only=True)
        except Exception:
            model = WhisperModel(model_size, device=dev, compute_type=comp)
        segments_iter, info = model.transcribe(
            str(wav_path),
            language=language,
            word_timestamps=True,
            vad_filter=True,
        )
        words: list[dict[str, Any]] = []
        for seg in segments_iter:
            for w in getattr(seg, "words", None) or []:
                text = str(getattr(w, "word", "")).strip()
                if not text:
                    continue
                words.append(
                    {
                        "word": text,
                        "start": round(float(w.start), 3),
                        "end": round(float(w.end), 3),
                        "probability": round(float(getattr(w, "probability", 1.0)), 3),
                    }
                )
        return {
            "language": getattr(info, "language", language or "en"),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 3),
            "words": words,
        }
    except ImportError:
        py_bin = get_voiceover_python()
        if Path(py_bin).resolve() == Path(sys.executable).resolve():
            raise RuntimeError(
                "faster-whisper is not installed in the active Python environment. "
                "Install faster-whisper or pass --no-whisper to scaffold an empty edit plan."
            )

    runner = (
        "import json, sys\n"
        "from faster_whisper import WhisperModel\n"
        "wav_path, model_size, lang = sys.argv[1], sys.argv[2], (sys.argv[3] or None)\n"
        "try:\n"
        "    model = WhisperModel(model_size, device='cpu', compute_type='int8', local_files_only=True)\n"
        "except Exception:\n"
        "    model = WhisperModel(model_size, device='cpu', compute_type='int8')\n"
        "segs, info = model.transcribe(wav_path, language=lang, word_timestamps=True, vad_filter=True)\n"
        "words = []\n"
        "for seg in segs:\n"
        "    for w in (seg.words or []):\n"
        "        txt = str(w.word).strip()\n"
        "        if txt:\n"
        "            words.append({'word': txt, 'start': round(float(w.start), 3), 'end': round(float(w.end), 3), 'probability': round(float(getattr(w, 'probability', 1.0)), 3)})\n"
        "print(json.dumps({'language': getattr(info, 'language', lang or 'en'), 'duration': round(float(getattr(info, 'duration', 0.0) or 0.0), 3), 'words': words}))\n"
    )
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env.setdefault("HF_HUB_OFFLINE", "1")
    env.setdefault("TRANSFORMERS_OFFLINE", "1")
    proc = subprocess.run(  # nosec B603
        [str(py_bin), "-c", runner, str(wav_path), str(model_size), str(language or "")],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    return json.loads(proc.stdout.strip())


def transcribe_aroll_words(
    video_path: Path | str,
    *,
    model_size: str = "base",
    language: str | None = None,
    cache_dir: Path | str | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Transcribe a talking-head A-roll clip with word-level timestamps and content-addressed caching."""
    src = Path(video_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"A-roll media file not found: {src}")

    active_cache = Path(cache_dir) if cache_dir is not None else get_config().cache_dir
    cache_path = _transcript_cache_path(src, model_size, language, active_cache)
    if use_cache and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and isinstance(cached.get("words"), list):
                return cached
        except (OSError, json.JSONDecodeError):
            pass

    with tempfile.TemporaryDirectory(prefix="videofy_th_asr_") as tmp_dir:
        wav_path = Path(tmp_dir) / "aroll_16k.wav"
        _extract_audio_16k_wav(src, wav_path)
        result = _run_faster_whisper(wav_path, model_size=model_size, language=language)

    if not result.get("duration"):
        result["duration"] = round(float(probe_clip_duration(src)), 3)
    result["source_file"] = src.name

    if use_cache:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    return result


def split_into_utterances(
    words: Sequence[Mapping[str, Any]],
    *,
    pause_threshold_s: float = 0.45,
    sentence_pause_s: float = 0.24,
    max_utterance_s: float = 7.5,
) -> list[dict[str, Any]]:
    """Group Whisper word timestamps into contiguous spoken utterances split on pauses."""
    cleaned: list[dict[str, Any]] = []
    for w in words or []:
        text = str(w.get("word", "")).strip()
        if not text:
            continue
        start = float(w.get("start", 0.0))
        end = max(start + 0.02, float(w.get("end", start + 0.12)))
        cleaned.append(
            {
                "word": text,
                "start": round(start, 3),
                "end": round(end, 3),
                "probability": round(float(w.get("probability", 1.0)), 3),
            }
        )

    if not cleaned:
        return []

    utterances: list[dict[str, Any]] = []
    bucket: list[dict[str, Any]] = [cleaned[0]]

    def _flush(items: list[dict[str, Any]]) -> None:
        utterances.append(
            {
                "index": len(utterances),
                "start": items[0]["start"],
                "end": items[-1]["end"],
                "duration": round(items[-1]["end"] - items[0]["start"], 3),
                "text": " ".join(x["word"] for x in items).strip(),
                "words": list(items),
            }
        )

    for w in cleaned[1:]:
        prev = bucket[-1]
        gap = w["start"] - prev["end"]
        bucket_span = prev["end"] - bucket[0]["start"]
        prev_sentence_end = bool(_SENTENCE_END_RE.search(prev["word"]))

        should_split = (
            gap >= pause_threshold_s
            or (prev_sentence_end and gap >= sentence_pause_s)
            or (bucket_span >= max_utterance_s and (prev_sentence_end or gap >= 0.18))
        )
        if should_split:
            _flush(bucket)
            bucket = [w]
        else:
            bucket.append(w)

    if bucket:
        _flush(bucket)

    return utterances


def _strip_fillers(tokens: Sequence[str], filler_set: frozenset[str]) -> list[str]:
    return [t for t in tokens if t not in filler_set]


def _is_retake_of(
    earlier_tokens: Sequence[str],
    later_tokens: Sequence[str],
    *,
    similarity_threshold: float,
    prefix_words: int,
) -> bool:
    """Return True when ``earlier_tokens`` appears to be an aborted or repeated take of ``later_tokens``."""
    if not earlier_tokens or not later_tokens:
        return False

    # 1. Exact or near-exact restart on opening phrase (e.g. "So today we're..." -> "So today we're going to...")
    k_match = 0
    for a, b in zip(earlier_tokens, later_tokens):
        if a == b:
            k_match += 1
        else:
            break

    min_prefix = min(prefix_words, len(earlier_tokens))
    if k_match >= max(2, min_prefix):
        return True

    # Short 1-2 word false start repeated cleanly in a longer take right after
    if len(earlier_tokens) <= 2 and k_match == len(earlier_tokens) and len(later_tokens) > len(earlier_tokens):
        return True

    # 2. Fuzzy similarity against either the full later take or its matching-length opening
    earlier_str = " ".join(earlier_tokens)
    later_full = " ".join(later_tokens)
    later_head = " ".join(later_tokens[: max(len(earlier_tokens), 1)])

    ratio_full = difflib.SequenceMatcher(None, earlier_str, later_full).ratio()
    ratio_head = difflib.SequenceMatcher(None, earlier_str, later_head).ratio()
    if max(ratio_full, ratio_head) >= similarity_threshold:
        # Prefer dropping the earlier take unless the later take is drastically shorter (e.g. 1-word echo)
        if len(later_tokens) >= max(2, int(len(earlier_tokens) * 0.6)):
            return True

    return False


def detect_retakes_and_fillers(
    utterances: Sequence[Mapping[str, Any]],
    *,
    similarity_threshold: float = 0.58,
    prefix_words: int = 3,
    lookahead: int = 2,
    drop_fillers: bool = True,
    retake_detection: bool = True,
    filler_words: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Annotate utterances with ``keep`` flags, dropping isolated fillers and earlier repeated takes."""
    filler_set = frozenset(str(w).strip().casefold() for w in filler_words) if filler_words else DEFAULT_FILLER_WORDS

    annotated: list[dict[str, Any]] = []
    cleaned_tokens_list: list[list[str]] = []

    for idx, utt in enumerate(utterances):
        raw_tokens = _normalize_tokens(utt.get("text", ""))
        content_tokens = _strip_fillers(raw_tokens, filler_set)
        cleaned_tokens_list.append(content_tokens)
        entry = dict(utt)
        entry["index"] = idx
        entry["keep"] = True
        entry["reason"] = "keep"
        entry["replaced_by"] = None

        if drop_fillers and (not content_tokens):
            entry["keep"] = False
            entry["reason"] = "filler"

        annotated.append(entry)

    if retake_detection:
        n = len(annotated)
        for i in range(n):
            if not annotated[i]["keep"]:
                continue
            cur_tokens = cleaned_tokens_list[i]
            if not cur_tokens:
                continue
            for j in range(i + 1, min(n, i + 1 + max(1, lookahead))):
                if not annotated[j]["keep"]:
                    continue
                if _is_retake_of(
                    cur_tokens,
                    cleaned_tokens_list[j],
                    similarity_threshold=similarity_threshold,
                    prefix_words=prefix_words,
                ):
                    annotated[i]["keep"] = False
                    annotated[i]["reason"] = "retake"
                    annotated[i]["replaced_by"] = j
                    break

    return annotated


def build_jump_cut_segments(
    utterances: Sequence[Mapping[str, Any]],
    total_duration: float,
    *,
    lead_pad_s: float = 0.06,
    tail_pad_s: float = 0.10,
    merge_gap_s: float = 0.22,
    min_segment_s: float = 0.30,
    auto_punch_in: bool = True,
    punch_zoom: float = 1.15,
) -> dict[str, Any]:
    """Convert kept utterances into jump-cut segments and timeline-remapped Whisper words."""
    dur_limit = max(0.0, float(total_duration))
    kept = [u for u in utterances if u.get("keep", True)]
    if not kept:
        return {"segments": [], "timeline_words": [], "edited_duration": 0.0}

    grouped: list[dict[str, Any]] = []
    for utt in kept:
        s = max(0.0, float(utt["start"]) - lead_pad_s)
        e = min(dur_limit, float(utt["end"]) + tail_pad_s) if dur_limit > 0 else float(utt["end"]) + tail_pad_s
        if e <= s:
            continue
        utt_words = list(utt.get("words") or [])
        utt_text = str(utt.get("text", "")).strip()

        if grouped and (s - grouped[-1]["end"]) <= merge_gap_s:
            grouped[-1]["end"] = max(grouped[-1]["end"], e)
            grouped[-1]["words"].extend(utt_words)
            if utt_text:
                grouped[-1]["text"] = f"{grouped[-1]['text']} {utt_text}".strip()
        else:
            grouped.append(
                {
                    "start": round(s, 3),
                    "end": round(e, 3),
                    "text": utt_text,
                    "words": list(utt_words),
                }
            )

    segments: list[dict[str, Any]] = []
    timeline_words: list[dict[str, Any]] = []
    cursor = 0.0
    zoom_val = max(1.0, float(punch_zoom))

    for seg in grouped:
        seg_dur = seg["end"] - seg["start"]
        if seg_dur < min_segment_s:
            continue
        seg_idx = len(segments)
        zoom = round(zoom_val, 3) if (auto_punch_in and seg_idx % 2 == 1) else 1.0
        tl_start = round(cursor, 3)
        tl_end = round(cursor + seg_dur, 3)

        segments.append(
            {
                "start": round(seg["start"], 3),
                "end": round(seg["end"], 3),
                "duration": round(seg_dur, 3),
                "timeline_start": tl_start,
                "timeline_end": tl_end,
                "zoom": zoom,
                "keep": True,
                "text": seg["text"],
            }
        )

        for w in seg["words"]:
            w_s = max(seg["start"], float(w["start"]))
            w_e = min(seg["end"], max(w_s + 0.03, float(w["end"])))
            rel_s = max(0.0, w_s - seg["start"])
            rel_e = max(rel_s + 0.03, w_e - seg["start"])
            timeline_words.append(
                {
                    "word": str(w["word"]).strip(),
                    "start": round(cursor + rel_s, 3),
                    "end": round(min(tl_end, cursor + rel_e), 3),
                    "source_start": round(w_s, 3),
                    "source_end": round(w_e, 3),
                    "segment_index": seg_idx,
                }
            )

        cursor += seg_dur

    return {
        "segments": segments,
        "timeline_words": timeline_words,
        "edited_duration": round(cursor, 3),
    }


def remap_words_to_segments(
    words: Sequence[Mapping[str, Any]],
    segments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Remap raw source-time Whisper words onto user-edited kept segments.

    When a segment specifies edited ``text``, aligns those clean display tokens
    against the segment's Whisper words via ``align_tokens_to_whisper`` so typos
    fixed during review keep exact acoustic word-level timing.
    """
    timeline_words: list[dict[str, Any]] = []
    cursor = 0.0
    for seg_idx, seg in enumerate(segments):
        if seg.get("keep", True) is False:
            continue
        s = float(seg["start"])
        e = float(seg["end"])
        if e <= s:
            continue
        seg_dur = e - s
        seg_raw: list[dict[str, Any]] = []
        for w in words:
            w_s = float(w.get("start", 0.0))
            w_e = float(w.get("end", w_s + 0.05))
            mid = 0.5 * (w_s + w_e)
            if s - 0.02 <= mid <= e + 0.02:
                clamped_s = max(s, w_s)
                clamped_e = min(e, max(clamped_s + 0.03, w_e))
                tok = str(w.get("word", "")).strip()
                if tok:
                    seg_raw.append(
                        {
                            "word": tok,
                            "start": round(clamped_s - s, 3),
                            "end": round(clamped_e - s, 3),
                            "source_start": round(clamped_s, 3),
                            "source_end": round(clamped_e, 3),
                        }
                    )

        edited_text = str(seg.get("text") or "").strip()
        raw_joined = " ".join(x["word"] for x in seg_raw).strip()
        if edited_text and seg_raw and edited_text.casefold() != raw_joined.casefold():
            aligned = align_tokens_to_whisper(edited_text.split(), seg_raw, seg_dur)
            for item in aligned:
                timeline_words.append(
                    {
                        "word": item["word"],
                        "start": round(cursor + float(item["start"]), 3),
                        "end": round(cursor + float(item["end"]), 3),
                        "source_start": round(s + float(item["start"]), 3),
                        "source_end": round(s + float(item["end"]), 3),
                        "segment_index": seg_idx,
                    }
                )
        else:
            for item in seg_raw:
                timeline_words.append(
                    {
                        "word": item["word"],
                        "start": round(cursor + item["start"], 3),
                        "end": round(cursor + item["end"], 3),
                        "source_start": item["source_start"],
                        "source_end": item["source_end"],
                        "segment_index": seg_idx,
                    }
                )
        cursor += seg_dur
    return [w for w in timeline_words if w["word"]]


def _escape_ass_text(text: str) -> str:
    return str(text or "").replace("\\", "").replace("{", "(").replace("}", ")")


def generate_talking_head_ass(
    timeline_words: Sequence[Mapping[str, Any]],
    output_ass: Path | str,
    *,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    words_per_chunk: int = 4,
    font_size: int = 64,
    margin_v: int = 420,
    margin_lr: int = 84,
    highlight_color: str = "&H0000D7FF",
    base_color: str = "&H00FFFFFF",
    dim_color: str = "&H00E8E8E8",
    font_name: str = "Arial",
) -> Path:
    """Generate 9:16 Reels/Shorts safe-zone kinetic word-highlighted ASS captions."""
    out_path = Path(output_ass)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ass_lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {int(play_res_x)}",
        f"PlayResY: {int(play_res_y)}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},{int(font_size)},{base_color},&H000000FF,&H00101010,&H96000000,1,0,0,0,100,100,0.8,0,1,5.0,2.5,2,{int(margin_lr)},{int(margin_lr)},{int(margin_v)},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    valid_words = [
        {
            "word": _escape_ass_text(w["word"]),
            "start": max(0.0, float(w["start"])),
            "end": max(float(w["start"]) + 0.05, float(w["end"])),
        }
        for w in timeline_words
        if str(w.get("word", "")).strip()
    ]

    chunk_limit = max(1, int(words_per_chunk))
    chunks: list[list[dict[str, Any]]] = []
    cur_chunk: list[dict[str, Any]] = []
    for w in valid_words:
        if cur_chunk:
            gap = w["start"] - cur_chunk[-1]["end"]
            prev_end_punct = bool(_SENTENCE_END_RE.search(cur_chunk[-1]["word"]))
            if len(cur_chunk) >= chunk_limit or gap >= 0.45 or (prev_end_punct and len(cur_chunk) >= 2):
                chunks.append(cur_chunk)
                cur_chunk = []
        cur_chunk.append(w)
    if cur_chunk:
        chunks.append(cur_chunk)

    for c_idx, chunk in enumerate(chunks):
        chunk_words = [w["word"] for w in chunk]
        next_start = chunks[c_idx + 1][0]["start"] if c_idx + 1 < len(chunks) else None

        for w_idx, w_obj in enumerate(chunk):
            w_start = w_obj["start"]
            if w_idx + 1 < len(chunk):
                w_end = max(w_start + 0.05, chunk[w_idx + 1]["start"])
            else:
                natural_end = w_obj["end"] + 0.18
                w_end = min(natural_end, next_start) if next_start is not None else natural_end
                w_end = max(w_start + 0.06, w_end)

            parts = []
            for j, token in enumerate(chunk_words):
                if j == w_idx:
                    parts.append(f"{{\\c{highlight_color}\\b1\\fscx108\\fscy108}}{token}{{\\r}}")
                else:
                    parts.append(f"{{\\c{dim_color}\\b1}}{token}{{\\r}}")

            ass_lines.append(
                f"Dialogue: 0,{format_ass_time(w_start)},{format_ass_time(w_end)},Default,,0,0,0,,{' '.join(parts)}"
            )

    out_path.write_text("\n".join(ass_lines) + "\n", encoding="utf-8")
    return out_path


def discover_talking_head_assets(
    footage_dir: Path | str,
    *,
    a_roll: str | Path | None = None,
) -> dict[str, Any]:
    """Scan a topic footage directory for the primary A-roll, B-roll videos, slides, and overlays."""
    root = Path(footage_dir).resolve()
    if root.is_file():
        a_roll_path = root
        root = root.parent
    else:
        a_roll_path = None
        if not root.is_dir():
            raise FileNotFoundError(f"Talking-head footage path not found: {root}")

    if a_roll:
        cand = Path(a_roll)
        if not cand.is_absolute():
            cand = (root / cand).resolve()
        if not cand.is_file():
            matches = list(root.rglob(Path(str(a_roll)).name))
            cand = matches[0].resolve() if matches else cand
        if not cand.is_file():
            raise FileNotFoundError(f"Explicit A-roll file not found: {a_roll}")
        a_roll_path = cand

    all_videos: list[Path] = []
    slides: list[Path] = []
    hyperframes_overlays: list[Path] = []

    for p in sorted(root.rglob("*"), key=lambda item: str(item).casefold()):
        if not p.is_file():
            continue
        rel_parts = {part.casefold() for part in p.relative_to(root).parts[:-1]}
        ext = p.suffix.lower()
        if "hyperframes" in rel_parts or "hyperframes_overlays" in rel_parts:
            if ext in OVERLAY_EXTENSIONS or ext in VIDEO_EXTENSIONS:
                hyperframes_overlays.append(p)
            continue
        if ext in VIDEO_EXTENSIONS:
            all_videos.append(p)
        elif ext in IMAGE_EXTENSIONS:
            slides.append(p)

    if a_roll_path is None:
        if not all_videos:
            raise FileNotFoundError(f"No video files found in {root} to use as talking-head A-roll")
        # Prefer clips inside root or a_roll/ with an audio track, selecting the longest take
        scored: list[tuple[int, float, Path]] = []
        for vid in all_videos:
            rel_parts = {part.casefold() for part in vid.relative_to(root).parts[:-1]}
            if "b_roll" in rel_parts or "broll" in rel_parts:
                priority = 0
            elif "a_roll" in rel_parts or "aroll" in rel_parts:
                priority = 3
            else:
                priority = 2 if has_audio_stream(vid) else 1
            dur = float(probe_clip_duration(vid) or 0.0)
            scored.append((priority, dur, vid))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        a_roll_path = scored[0][2]

    b_roll_videos = [v for v in all_videos if v.resolve() != a_roll_path.resolve()]

    return {
        "footage_dir": root,
        "a_roll": a_roll_path,
        "b_roll_videos": b_roll_videos,
        "slides": slides,
        "hyperframes_overlays": hyperframes_overlays,
    }


def _relative_or_name(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _extract_callout_headline(text: str, max_words: int = 5) -> str:
    tokens = [re.sub(r"^[^\w]+|[^\w]+$", "", t) for t in str(text or "").split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return "KEY TAKEAWAY"
    return " ".join(tokens[:max_words]).upper()


def propose_talking_head_edit_plan(
    footage_dir: Path | str,
    *,
    output_recipe_path: Path | str | None = None,
    a_roll: str | Path | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    music: str = "lofi_midnight_study.mp3",
    handle: str | None = None,
    grade: str = "talking_head_studio",
    target_duration: int = 60,
    pause_threshold_s: float = 0.45,
    retake_detection: bool = True,
    drop_fillers: bool = True,
    auto_punch_in: bool = True,
    punch_zoom: float = 1.24,
    transcript: Mapping[str, Any] | None = None,
    use_whisper: bool = True,
    whisper_model: str = "base",
    cache_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Generate a review-ready `recipe_version: 2` YAML edit plan for a 9:16 talking-head reel."""
    is_single_file = Path(footage_dir).expanduser().is_file()
    assets = discover_talking_head_assets(footage_dir, a_roll=a_roll)
    root: Path = assets["footage_dir"]
    aroll_path: Path = assets["a_roll"]
    raw_duration = round(float(probe_clip_duration(aroll_path) or 0.0), 3)

    slug = _slugify(title or (aroll_path.stem if is_single_file else root.name) or aroll_path.stem)
    default_label = aroll_path.stem if is_single_file else root.name
    display_title = (title or default_label.replace("_", " ").replace("-", " ").title()).strip()
    display_subtitle = (subtitle or "9:16 Talking-Head Commentary").strip()

    asr_data: dict[str, Any]
    if transcript is not None:
        asr_data = dict(transcript)
    elif use_whisper:
        asr_data = transcribe_aroll_words(
            aroll_path,
            model_size=whisper_model,
            cache_dir=cache_dir,
        )
    else:
        asr_data = {"duration": raw_duration, "language": "en", "words": []}

    utterances = split_into_utterances(
        asr_data.get("words") or [],
        pause_threshold_s=pause_threshold_s,
    )
    annotated = detect_retakes_and_fillers(
        utterances,
        drop_fillers=drop_fillers,
        retake_detection=retake_detection,
    )
    built = build_jump_cut_segments(
        annotated,
        total_duration=raw_duration or float(asr_data.get("duration") or 0.0),
        auto_punch_in=auto_punch_in,
        punch_zoom=punch_zoom,
    )
    segments = built["segments"]
    edited_duration = built["edited_duration"]

    if not segments and raw_duration > 0:
        cap_dur = min(raw_duration, float(target_duration))
        segments = [
            {
                "start": 0.0,
                "end": round(cap_dur, 3),
                "duration": round(cap_dur, 3),
                "timeline_start": 0.0,
                "timeline_end": round(cap_dur, 3),
                "zoom": 1.0,
                "keep": True,
                "text": "",
            }
        ]
        edited_duration = round(cap_dur, 3)

    dropped_takes = [
        {
            "start": u["start"],
            "end": u["end"],
            "reason": u["reason"],
            "text": u["text"],
        }
        for u in annotated
        if not u["keep"]
    ]

    # Propose evenly paced B-roll / slide inserts when given a dedicated topic folder
    # (Skip auto-grabbing unrelated files if caller pointed directly at a single A-roll file inside a mixed drive.)
    supporting_media: list[tuple[str, Path]] = (
        []
        if is_single_file
        else ([("slide", p) for p in assets["slides"]] + [("b_roll", p) for p in assets["b_roll_videos"]])
    )

    b_roll_inserts: list[dict[str, Any]] = []
    if supporting_media and edited_duration >= 8.0:
        usable_start = min(4.5, edited_duration * 0.15)
        usable_end = max(usable_start + 3.0, edited_duration - 4.0)
        slot_count = min(len(supporting_media), max(1, int((usable_end - usable_start) // 7.0)))
        step = (usable_end - usable_start) / max(1, slot_count)
        for idx in range(slot_count):
            kind, media_path = supporting_media[idx]
            insert_at = round(usable_start + idx * step, 2)
            insert_dur = 3.2 if kind == "slide" else 3.8
            if insert_at + insert_dur > edited_duration - 0.5:
                continue
            b_roll_inserts.append(
                {
                    "file": _relative_or_name(media_path, root),
                    "at": insert_at,
                    "duration": insert_dur,
                    "mode": "split_top" if kind == "slide" else "fullscreen",
                    "ken_burns": True,
                    "sfx": "paper_slide_flip.mp3" if kind == "slide" else "whoosh_fast.mp3",
                }
            )

    # Propose rich spring-animated motion-graphic cues (hook pill + mid impact/checklist + closing CTA)
    callouts: list[dict[str, Any]] = []
    hyperframes_cues: list[dict[str, Any]] = []
    if segments:
        hook_text = _extract_callout_headline(display_title, max_words=5)
        hook_dur = round(min(3.0, max(1.8, edited_duration * 0.18)), 2)
        hyperframes_cues.append(
            {
                "id": "hook_pill",
                "kind": "title_pill",
                "start": 0.15,
                "duration": hook_dur,
                "title": hook_text,
                "subtitle": display_subtitle,
                "sfx": "pop_bubble_ui.mp3",
            }
        )
        if len(segments) >= 3 and edited_duration >= 12.0:
            mid_seg = segments[len(segments) // 2]
            mid_headline = _extract_callout_headline(mid_seg.get("text") or "KEY INSIGHT", max_words=4)
            mid_at = round(max(hook_dur + 0.6, float(mid_seg["timeline_start"])), 2)
            hyperframes_cues.append(
                {
                    "id": "mid_impact",
                    "kind": "kinetic_impact",
                    "start": mid_at,
                    "duration": 2.6,
                    "title": mid_headline,
                    "subtitle": (mid_seg.get("text") or "")[:64],
                    "sfx": "whoosh_fast.mp3",
                }
            )
        if edited_duration >= 18.0:
            cta_dur = 3.6
            cta_start = round(max(6.0, edited_duration - cta_dur - 0.8), 2)
            hyperframes_cues.append(
                {
                    "id": "comment_cta",
                    "kind": "cta_card",
                    "start": cta_start,
                    "duration": cta_dur,
                    "title": "WHAT DO YOU THINK?",
                    "subtitle": "Drop your take in the comments...",
                    "sfx": "minimal_bell_chime.mp3",
                }
            )

    ws_root = get_config().workspace_root
    footage_rel = _relative_or_name(root, ws_root)
    aroll_rel = _relative_or_name(aroll_path, root)
    output_video_rel = f"edit/reels_9x16/talking_head/{slug}.mp4"
    qc_sheet_rel = f"edit/_qc/qc_sheet_{slug}.png"
    effective_target = int(max(15, min(90, round(edited_duration or target_duration))))

    if output_recipe_path is not None:
        recipe_dest = Path(output_recipe_path)
        if not recipe_dest.is_absolute():
            recipe_dest = (REPO_ROOT / recipe_dest).resolve()
        hf_base = recipe_dest.parent / f"{slug}_hyperframes"
        hf_overlays_str = _relative_or_name(hf_base / "overlays", ws_root)
        hf_cues_str = _relative_or_name(hf_base / "hyperframes_cues.json", ws_root)
    else:
        hf_overlays_str = f"projects/talking_head/{slug}_hyperframes/overlays"
        hf_cues_str = f"projects/talking_head/{slug}_hyperframes/hyperframes_cues.json"

    planned_segments: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments):
        seg_dur = float(seg["end"]) - float(seg["start"])
        seg_entry: dict[str, Any] = {
            "start": seg["start"],
            "end": seg["end"],
            "zoom": seg["zoom"],
            "keep": True,
            "text": seg["text"],
        }
        if idx > 0 and seg_dur >= 4.2:
            seg_entry["zoom"] = 1.04
            seg_entry["effect"] = "slow_push"
            seg_entry["sfx"] = "whoosh_fast.mp3"
        elif seg["zoom"] > 1.05:
            seg_entry["effect"] = "punch_in"
        else:
            seg_entry["effect"] = "normal"
        planned_segments.append(seg_entry)

    hook_primary = (
        " ".join((segments[0].get("text") or "").split()[:14]).strip()
        if segments and segments[0].get("text")
        else f"Here is the real story behind {display_title}."
    )
    if len(hook_primary.split()) < 3:
        hook_primary = f"Here is what most people miss about {display_title}."

    recipe: dict[str, Any] = {
        "recipe_version": 2,
        "name": f"{display_title} — Talking-Head Reel (9:16)",
        "description": (
            f"Auto-planned 9:16 talking-head edit from {aroll_rel} "
            f"({raw_duration:.1f}s raw -> {edited_duration:.1f}s cleaned, "
            f"{len(dropped_takes)} retake/filler clip(s) dropped)."
        ),
        "preset": "talking_head_reel",
        "aspect": "9:16",
        "editorial": {
            "audience": {
                "primary": "Curious viewers on Reels, Shorts, and TikTok",
                "awareness": "cold",
            },
            "content_pillar": "personal_essay_commentary",
            "viewer_promise": f"Break down {display_title} in under {effective_target} seconds with zero fluff.",
            "hook": {
                "primary": hook_primary[:155],
                "alternatives": [
                    f"Stop overlooking this one detail about {display_title}.",
                    f"The fastest way to understand {display_title} in 60 seconds.",
                ],
            },
            "payoff": f"Leave with one clear mental model you can apply to {display_title} today.",
            "viewer_value": {
                "type": "framework_insight",
                "takeaway": f"Clear, practical perspective on {display_title}.",
            },
            "target_duration_seconds": effective_target,
        },
        "footage_dir": footage_rel,
        "a_roll": aroll_rel,
        "output_file": output_video_rel,
        "qc_file": qc_sheet_rel,
        "grade": grade,
        "lut": None,
        "music": music,
        "music_volume": 0.14,
        "music_rights": {
            "asset": music,
            "license_type": "royalty_free",
            "commercial_use": True,
            "evidence": "assets/audio/AUDIO_LICENSES.md",
        },
        "sfx_cues": True,
        "max_duration": round(max(float(effective_target), edited_duration + 2.0), 1),
        "title": display_title.upper(),
        "subtitle": display_subtitle,
        "handle": handle if handle is not None else get_config().default_handle,
        "auto_cut": {
            "pause_threshold_s": pause_threshold_s,
            "retake_detection": retake_detection,
            "drop_fillers": drop_fillers,
            "auto_punch_in": auto_punch_in,
            "punch_zoom": punch_zoom,
            "raw_duration_s": raw_duration,
            "edited_duration_s": edited_duration,
            "removed_takes_count": len(dropped_takes),
        },
        "captions": {
            "enabled": True,
            "source": "whisper",
            "words_per_chunk": 4,
            "font_size": 66,
            "margin_v": 400,
            "highlight_color": "&H0000D7FF",
        },
        "hyperframes": {
            "enabled": True,
            "auto_render": True,
            "overlays_dir": hf_overlays_str,
            "cues_file": hf_cues_str,
            "fallback_to_builtin": False,
            "fade_duration": 0.05,
            "cues": hyperframes_cues,
        },
        "segments": planned_segments,
        "b_roll_inserts": b_roll_inserts,
        "callouts": callouts,
        "voice_patches": [],
        "dropped_takes": dropped_takes,
    }

    if output_recipe_path is not None:
        dest = Path(output_recipe_path)
        if not dest.is_absolute():
            dest = (REPO_ROOT / dest).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        header = (
            "# Auto-generated by Videofy `talk-plan` — 60-Second Review Checklist:\n"
            "#   1. Toggle `keep: false` on any segment you want removed (or copy back from `dropped_takes`).\n"
            "#   2. Tweak `zoom` (1.0 or 1.15), `b_roll_inserts`, `callouts`, or `hyperframes.cues`.\n"
            "#   3. Optionally add a Qwen3-TTS pickup in `voice_patches` to fix a misspoken line.\n"
            "#   4. Preview: .\\.venv-arc\\Scripts\\python.exe render_template.py --project <this_file> --preview\n\n"
        )
        dest.write_text(
            header + yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True, width=108),
            encoding="utf-8",
        )
        recipe["_written_path"] = str(dest)

    return recipe
