"""Automatic dead-air and silence detection/trimming for video and audio clips."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping

from .conformer import probe_clip_duration
from .render_cache import source_signature


SILENCE_CACHE_VERSION = 1
SILENCE_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
SILENCE_END_RE = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
VALID_SILENCE_MODES = frozenset({"edges", "active_window"})


def normalize_silence_trim_config(spec: Any) -> dict[str, Any] | None:
    """Normalize a shot or recipe `silence_trim` configuration.

    Raises ValueError if the configuration is invalid.
    """
    if spec is None or spec is False:
        return None
    if spec is True:
        return {
            "enabled": True,
            "threshold_db": -35.0,
            "min_silence_duration": 0.35,
            "padding": 0.12,
            "min_clip_duration": 0.5,
            "mode": "edges",
        }
    if not isinstance(spec, Mapping):
        raise ValueError("silence_trim must be a boolean or mapping")

    if spec.get("enabled", True) is False:
        return None

    try:
        threshold_db = float(spec.get("threshold_db", spec.get("noise_db", -35.0)))
        min_silence = float(
            spec.get("min_silence_duration", spec.get("min_silence", spec.get("duration", 0.35)))
        )
        padding = float(spec.get("padding", 0.12))
        min_clip_dur = float(spec.get("min_clip_duration", 0.5))
    except (TypeError, ValueError) as exc:
        raise ValueError("silence_trim numeric parameters must be numbers") from exc

    if isinstance(spec.get("threshold_db"), bool) or not (-80.0 <= threshold_db <= -5.0):
        raise ValueError("silence_trim.threshold_db must be between -80.0 and -5.0 dB")
    if isinstance(spec.get("min_silence_duration"), bool) or not (0.05 <= min_silence <= 10.0):
        raise ValueError("silence_trim.min_silence_duration must be between 0.05 and 10.0 seconds")
    if isinstance(spec.get("padding"), bool) or not (0.0 <= padding <= 2.0):
        raise ValueError("silence_trim.padding must be between 0.0 and 2.0 seconds")
    if isinstance(spec.get("min_clip_duration"), bool) or not (0.1 <= min_clip_dur <= 30.0):
        raise ValueError("silence_trim.min_clip_duration must be between 0.1 and 30.0 seconds")

    mode = str(spec.get("mode", "edges")).strip().casefold()
    if mode not in VALID_SILENCE_MODES:
        raise ValueError(f"silence_trim.mode must be one of {sorted(VALID_SILENCE_MODES)}")

    return {
        "enabled": True,
        "threshold_db": round(threshold_db, 2),
        "min_silence_duration": round(min_silence, 3),
        "padding": round(padding, 3),
        "min_clip_duration": round(min_clip_dur, 3),
        "mode": mode,
    }


def has_audio_stream(clip_path: Path | str) -> bool:
    """Return True if the media file contains at least one audio stream."""
    path = Path(clip_path)
    if not path.is_file() or path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
        return False
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=index",
        "-of",
        "csv=p=0",
        str(path),
    ]
    try:
        out = subprocess.check_output(cmd, encoding="utf-8", timeout=15).strip()
        return bool(out)
    except (OSError, subprocess.SubprocessError):
        return False


def detect_silence_intervals(
    clip_path: Path | str,
    start: float = 0.0,
    end: float | None = None,
    *,
    threshold_db: float = -35.0,
    min_silence_duration: float = 0.35,
) -> list[tuple[float, float]]:
    """Detect silent [start, end] intervals (in source clip coordinates) via FFmpeg silencedetect."""
    path = Path(clip_path)
    if not has_audio_stream(path):
        return []

    win_start = max(0.0, float(start))
    if end is None:
        try:
            win_end = probe_clip_duration(path)
        except Exception:
            return []
    else:
        win_end = max(win_start + 0.1, float(end))

    span = max(0.1, win_end - win_start)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-ss",
        f"{win_start:.3f}",
        "-t",
        f"{span:.3f}",
        "-i",
        str(path),
        "-vn",
        "-af",
        f"silencedetect=noise={threshold_db:.1f}dB:d={min_silence_duration:.3f}",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        log = (proc.stderr or "") + "\n" + (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return []

    intervals: list[tuple[float, float]] = []
    current_start: float | None = None
    for line in log.splitlines():
        m_start = SILENCE_START_RE.search(line)
        if m_start:
            current_start = max(0.0, float(m_start.group(1)))
        m_end = SILENCE_END_RE.search(line)
        if m_end:
            rel_end = min(span, max(0.0, float(m_end.group(1))))
            rel_start = 0.0 if current_start is None else min(rel_end, current_start)
            if rel_end > rel_start + 1e-3:
                intervals.append((round(win_start + rel_start, 3), round(win_start + rel_end, 3)))
            current_start = None

    if current_start is not None and current_start < span - 1e-3:
        intervals.append((round(win_start + current_start, 3), round(win_end, 3)))

    return intervals


def compute_active_intervals(
    win_start: float,
    win_end: float,
    silent_intervals: list[tuple[float, float]],
    *,
    padding: float = 0.12,
) -> list[tuple[float, float]]:
    """Invert silent intervals within [win_start, win_end] into padded active audio intervals."""
    if win_end <= win_start:
        return []
    if not silent_intervals:
        return [(round(win_start, 3), round(win_end, 3))]

    active: list[tuple[float, float]] = []
    cursor = win_start
    for s_start, s_end in sorted(silent_intervals):
        s_start = max(win_start, min(win_end, s_start))
        s_end = max(s_start, min(win_end, s_end))
        if s_start > cursor + 1e-3:
            active.append((cursor, s_start))
        cursor = max(cursor, s_end)
    if cursor < win_end - 1e-3:
        active.append((cursor, win_end))

    if not active:
        return []

    # Expand active intervals by padding and merge overlapping ranges
    padded: list[tuple[float, float]] = []
    for a_start, a_end in active:
        p_start = max(win_start, a_start - padding)
        p_end = min(win_end, a_end + padding)
        if padded and p_start <= padded[-1][1] + 1e-3:
            padded[-1] = (padded[-1][0], max(padded[-1][1], p_end))
        else:
            padded.append((p_start, p_end))

    return [(round(a, 3), round(b, 3)) for a, b in padded]


def trim_clip_silence(
    clip_path: Path | str,
    start: float = 0.0,
    end: float | None = None,
    *,
    silence_trim: Any = True,
    cache_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Trim dead air from a video/audio segment according to `silence_trim` config."""
    cfg = normalize_silence_trim_config(silence_trim)
    path = Path(clip_path)
    win_start = max(0.0, float(start))
    if end is None:
        try:
            win_end = probe_clip_duration(path)
        except Exception:
            win_end = win_start + 5.0
    else:
        win_end = max(win_start + 0.1, float(end))

    passthrough = {
        "start": round(win_start, 3),
        "end": round(win_end, 3),
        "original_start": round(win_start, 3),
        "original_end": round(win_end, 3),
        "trimmed_seconds": 0.0,
        "silent_intervals": [],
        "active_intervals": [(round(win_start, 3), round(win_end, 3))],
    }
    if cfg is None or not path.is_file():
        return passthrough

    cache_file: Path | None = None
    cache_key_str = ""
    if cache_dir is not None:
        try:
            payload = {
                "version": SILENCE_CACHE_VERSION,
                "source": source_signature(path),
                "start": round(win_start, 3),
                "end": round(win_end, 3),
                "config": cfg,
            }
            cache_key_str = hashlib.sha256(
                json.dumps(payload, sort_keys=True).encode("utf-8")
            ).hexdigest()[:24]
            cache_file = Path(cache_dir).resolve() / "silence" / f"{cache_key_str}.json"
            if cache_file.is_file():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if cached.get("key") == cache_key_str:
                    return dict(cached["result"])
        except (OSError, ValueError, KeyError, TypeError):
            cache_file = None

    silent = detect_silence_intervals(
        path,
        start=win_start,
        end=win_end,
        threshold_db=cfg["threshold_db"],
        min_silence_duration=cfg["min_silence_duration"],
    )
    active = compute_active_intervals(
        win_start,
        win_end,
        silent,
        padding=cfg["padding"],
    )

    if not active:
        result = dict(passthrough)
        result["silent_intervals"] = [list(item) for item in silent]
        return result

    if cfg["mode"] == "active_window":
        best_start, best_end = max(active, key=lambda interval: interval[1] - interval[0])
    else:
        best_start = active[0][0]
        best_end = active[-1][1]

    min_dur = min(cfg["min_clip_duration"], win_end - win_start)
    if best_end - best_start < min_dur:
        center = 0.5 * (best_start + best_end)
        best_start = max(win_start, center - 0.5 * min_dur)
        best_end = min(win_end, best_start + min_dur)
        best_start = max(win_start, best_end - min_dur)

    orig_span = win_end - win_start
    new_span = best_end - best_start
    result = {
        "start": round(best_start, 3),
        "end": round(best_end, 3),
        "original_start": round(win_start, 3),
        "original_end": round(win_end, 3),
        "trimmed_seconds": round(max(0.0, orig_span - new_span), 3),
        "silent_intervals": [list(item) for item in silent],
        "active_intervals": [list(item) for item in active],
    }

    if cache_file is not None:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps({"key": cache_key_str, "result": result}, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    return result

