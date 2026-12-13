"""Scene change detection and automatic shot splitting for Videofy recipes."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence

from .conformer import probe_clip_duration
from .footage_catalog import is_auto_window_shot
from .render_cache import source_signature
from .silence_trim import normalize_silence_trim_config, trim_clip_silence


SCENE_CACHE_VERSION = 1
PTS_TIME_RE = re.compile(r"pts_time:\s*(\d+(?:\.\d+)?)")
VALID_SCENE_MODES = frozenset({"split", "best"})


def normalize_scene_split_config(spec: Any) -> dict[str, Any] | None:
    """Normalize a shot or recipe `scene_split` configuration.

    Raises ValueError if the configuration is invalid.
    """
    if spec is None or spec is False:
        return None
    if spec is True:
        return {
            "enabled": True,
            "threshold": 0.30,
            "min_scene_duration": 1.2,
            "max_scenes": None,
            "mode": "split",
            "number_captions": False,
        }
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        threshold = float(spec)
        if not (0.05 <= threshold <= 0.95):
            raise ValueError("scene_split threshold must be between 0.05 and 0.95")
        return {
            "enabled": True,
            "threshold": round(threshold, 3),
            "min_scene_duration": 1.2,
            "max_scenes": None,
            "mode": "split",
            "number_captions": False,
        }
    if not isinstance(spec, Mapping):
        raise ValueError("scene_split must be a boolean, threshold number, or mapping")

    if spec.get("enabled", True) is False:
        return None

    raw_threshold = spec.get("threshold", 0.30)
    raw_min_dur = spec.get("min_scene_duration", spec.get("min_duration", 1.2))
    raw_max_scenes = spec.get("max_scenes")
    if isinstance(raw_threshold, bool) or isinstance(raw_min_dur, bool) or isinstance(raw_max_scenes, bool):
        raise ValueError("scene_split numeric fields cannot be booleans")

    try:
        threshold = float(raw_threshold)
        min_scene_dur = float(raw_min_dur)
    except (TypeError, ValueError) as exc:
        raise ValueError("scene_split threshold and min_scene_duration must be numeric") from exc

    if not (0.05 <= threshold <= 0.95):
        raise ValueError("scene_split.threshold must be between 0.05 and 0.95")
    if not (0.2 <= min_scene_dur <= 60.0):
        raise ValueError("scene_split.min_scene_duration must be between 0.2 and 60.0 seconds")

    max_scenes: int | None = None
    if raw_max_scenes is not None:
        try:
            max_scenes = int(raw_max_scenes)
        except (TypeError, ValueError) as exc:
            raise ValueError("scene_split.max_scenes must be an integer") from exc
        if max_scenes < 1 or max_scenes > 64:
            raise ValueError("scene_split.max_scenes must be between 1 and 64")

    mode = str(spec.get("mode", "split")).strip().casefold()
    if mode not in VALID_SCENE_MODES:
        raise ValueError(f"scene_split.mode must be one of {sorted(VALID_SCENE_MODES)}")

    return {
        "enabled": True,
        "threshold": round(threshold, 3),
        "min_scene_duration": round(min_scene_dur, 3),
        "max_scenes": max_scenes,
        "mode": mode,
        "number_captions": bool(spec.get("number_captions", False)),
    }


def _build_scenes_from_cuts(
    win_start: float,
    win_end: float,
    cut_times: Sequence[float],
    *,
    min_scene_duration: float = 1.2,
    max_scenes: int | None = None,
) -> list[dict[str, Any]]:
    """Convert raw cut timestamps (in source clip coordinates) into merged scene ranges."""
    if win_end <= win_start:
        return [{"index": 0, "start": round(win_start, 3), "end": round(win_start + 0.1, 3), "duration": 0.1}]

    boundaries = [win_start]
    for cut in sorted(cut_times):
        if win_start + 0.05 < cut < win_end - 0.05:
            if cut - boundaries[-1] >= 0.05:
                boundaries.append(cut)
    boundaries.append(win_end)

    raw_ranges: list[list[float]] = [
        [boundaries[i], boundaries[i + 1]] for i in range(len(boundaries) - 1)
    ]

    # Merge scenes shorter than min_scene_duration into neighbors
    merged: list[list[float]] = []
    for seg_start, seg_end in raw_ranges:
        if not merged:
            merged.append([seg_start, seg_end])
            continue
        if (seg_end - seg_start) < min_scene_duration:
            merged[-1][1] = seg_end
        elif (merged[-1][1] - merged[-1][0]) < min_scene_duration:
            merged[-1][1] = seg_end
        else:
            merged.append([seg_start, seg_end])

    if max_scenes is not None and max_scenes > 0 and len(merged) > max_scenes:
        kept = merged[: max_scenes - 1]
        kept.append([merged[max_scenes - 1][0], merged[-1][1]])
        merged = kept

    return [
        {
            "index": idx,
            "start": round(s, 3),
            "end": round(e, 3),
            "duration": round(max(0.1, e - s), 3),
        }
        for idx, (s, e) in enumerate(merged)
    ]


def detect_scenes(
    clip_path: Path | str,
    start: float = 0.0,
    end: float | None = None,
    *,
    threshold: float = 0.30,
    min_scene_duration: float = 1.2,
    max_scenes: int | None = None,
    cache_dir: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Detect visual scene cuts inside `[start, end]` using FFmpeg scene-score filter."""
    path = Path(clip_path)
    win_start = max(0.0, float(start))
    if end is None:
        try:
            win_end = probe_clip_duration(path)
        except Exception:
            win_end = win_start + 5.0
    else:
        win_end = max(win_start + 0.1, float(end))

    if not path.is_file() or path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
        return _build_scenes_from_cuts(
            win_start,
            win_end,
            [],
            min_scene_duration=min_scene_duration,
            max_scenes=max_scenes,
        )

    cache_file: Path | None = None
    cache_key_str = ""
    if cache_dir is not None:
        try:
            payload = {
                "version": SCENE_CACHE_VERSION,
                "source": source_signature(path),
                "start": round(win_start, 3),
                "end": round(win_end, 3),
                "threshold": round(float(threshold), 3),
                "min_scene_duration": round(float(min_scene_duration), 3),
                "max_scenes": max_scenes,
            }
            cache_key_str = hashlib.sha256(
                json.dumps(payload, sort_keys=True).encode("utf-8")
            ).hexdigest()[:24]
            cache_file = Path(cache_dir).resolve() / "scenes" / f"{cache_key_str}.json"
            if cache_file.is_file():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if cached.get("key") == cache_key_str:
                    return list(cached["scenes"])
        except (OSError, ValueError, KeyError, TypeError):
            cache_file = None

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
        "-an",
        "-vf",
        f"select='gt(scene,{float(threshold):.3f})',showinfo",
        "-f",
        "null",
        "-",
    ]
    cut_times: list[float] = []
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
        for line in log.splitlines():
            if "Parsed_showinfo" in line or "pts_time:" in line:
                match = PTS_TIME_RE.search(line)
                if match:
                    rel_t = float(match.group(1))
                    if 0.0 < rel_t < span:
                        cut_times.append(win_start + rel_t)
    except (OSError, subprocess.SubprocessError):
        cut_times = []

    scenes = _build_scenes_from_cuts(
        win_start,
        win_end,
        cut_times,
        min_scene_duration=min_scene_duration,
        max_scenes=max_scenes,
    )

    if cache_file is not None:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps({"key": cache_key_str, "scenes": scenes}, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    return scenes


def _resolve_shot_media_path(filename: str | Path | None, footage_dir: Path | None) -> Path | None:
    if not filename:
        return None
    candidate = Path(filename)
    if candidate.is_absolute():
        return candidate if candidate.is_file() else None
    if footage_dir is None:
        return candidate if candidate.is_file() else None
    direct = footage_dir / candidate
    if direct.is_file():
        return direct
    matches = list(footage_dir.glob(f"**/{candidate.name}"))
    return matches[0] if matches else None


def _split_narration_for_scenes(voiceover: str, count: int) -> list[str]:
    """Split a narration block across `count` scene sub-shots when possible."""
    text = (voiceover or "").strip()
    if not text or count <= 1:
        return [text] if text else [""]
    if " | " in text:
        parts = [p.strip() for p in text.split(" | ") if p.strip()]
    else:
        parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]

    if len(parts) < 2:
        return [text] + [""] * (count - 1)

    if len(parts) >= count:
        k, m = divmod(len(parts), count)
        return [
            " ".join(parts[i * k + min(i, m) : (i + 1) * k + min(i + 1, m)])
            for i in range(count)
        ]

    # Fewer sentences than scenes: assign one sentence to the first N scenes, empty for the rest
    return parts + [""] * (count - len(parts))


def expand_shots_with_scenes(
    shots: Sequence[Any] | None,
    footage_dir: Path | str | None,
    *,
    default_scene_split: Any = None,
    default_silence_trim: Any = None,
    default_clip_duration: float = 5.0,
    cache_dir: Path | str | None = None,
) -> list[Any]:
    """Expand and refine a recipe's `shots` list with `silence_trim` and `scene_split`."""
    if not shots:
        return []

    resolved_footage_dir = Path(footage_dir) if footage_dir else None
    expanded: list[Any] = []

    for shot in shots:
        if not isinstance(shot, Mapping):
            expanded.append(shot)
            continue

        shot_dict = dict(shot)
        fn = shot_dict.get("file") or shot_dict.get("filename") or shot_dict.get("path")
        src_path = _resolve_shot_media_path(fn, resolved_footage_dir)

        silence_spec = shot_dict.get("silence_trim", default_silence_trim)
        scene_spec = shot_dict.get("scene_split", default_scene_split)
        silence_cfg = normalize_silence_trim_config(silence_spec) if silence_spec else None
        scene_cfg = normalize_scene_split_config(scene_spec) if scene_spec else None

        if (silence_cfg is None and scene_cfg is None) or src_path is None or not src_path.is_file():
            expanded.append(shot_dict)
            continue

        auto_win = is_auto_window_shot(shot_dict)
        if auto_win:
            st = 0.0
            try:
                et = probe_clip_duration(src_path)
            except Exception:
                et = float(shot_dict.get("duration", default_clip_duration))
        else:
            st = float(shot_dict.get("start", 0.0))
            default_dur = float(shot_dict.get("duration", default_clip_duration))
            et = float(shot_dict.get("end", st + default_dur))

        # 1. Apply silence_trim if requested
        if silence_cfg is not None:
            trimmed = trim_clip_silence(
                src_path,
                start=st,
                end=et,
                silence_trim=silence_cfg,
                cache_dir=cache_dir,
            )
            st, et = float(trimmed["start"]), float(trimmed["end"])
            shot_dict["start"] = st
            shot_dict["end"] = et
            shot_dict.pop("auto_window", None)

        # 2. Apply scene_split if requested
        if scene_cfg is None:
            expanded.append(shot_dict)
            continue

        scenes = detect_scenes(
            src_path,
            start=st,
            end=et,
            threshold=scene_cfg["threshold"],
            min_scene_duration=scene_cfg["min_scene_duration"],
            max_scenes=scene_cfg["max_scenes"],
            cache_dir=cache_dir,
        )
        if len(scenes) <= 1:
            if scenes:
                shot_dict["start"] = scenes[0]["start"]
                shot_dict["end"] = scenes[0]["end"]
                shot_dict.pop("auto_window", None)
            expanded.append(shot_dict)
            continue

        if scene_cfg["mode"] == "best":
            best_scene = max(scenes, key=lambda item: item["duration"])
            shot_dict["start"] = best_scene["start"]
            shot_dict["end"] = best_scene["end"]
            shot_dict.pop("auto_window", None)
            expanded.append(shot_dict)
            continue

        # mode == "split"
        vox_text = str(shot_dict.get("voiceover") or shot_dict.get("narration") or "").strip()
        vox_parts = _split_narration_for_scenes(vox_text, len(scenes)) if vox_text else [""] * len(scenes)

        # If a shot has a single un-splittable voiceover sentence, avoid creating sub-shots that
        # would force held frames unless multiple phrases exist or no voiceover is attached.
        if vox_text and sum(1 for p in vox_parts if p) == 1 and not shot_dict.get("force_scene_split"):
            best_scene = max(scenes, key=lambda item: item["duration"])
            shot_dict["start"] = best_scene["start"]
            shot_dict["end"] = best_scene["end"]
            shot_dict.pop("auto_window", None)
            expanded.append(shot_dict)
            continue

        base_caption = shot_dict.get("caption")
        for idx, scene in enumerate(scenes):
            sub_shot = dict(shot_dict)
            sub_shot["start"] = scene["start"]
            sub_shot["end"] = scene["end"]
            sub_shot.pop("auto_window", None)
            sub_shot.pop("scene_split", None)
            if base_caption and scene_cfg.get("number_captions"):
                sub_shot["caption"] = f"{base_caption} ({idx + 1}/{len(scenes)})"
            if vox_text:
                assigned_vox = vox_parts[idx] if idx < len(vox_parts) else ""
                if assigned_vox:
                    sub_shot["voiceover"] = assigned_vox
                else:
                    sub_shot.pop("voiceover", None)
                    sub_shot.pop("narration", None)
            expanded.append(sub_shot)

    return expanded

