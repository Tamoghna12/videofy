"""
native_audio.py - Location (production) sound engine.

Builds a timeline-aligned stereo WAV from each shot's own camera audio so the
river, wind, traffic, bells and voices recorded on location carry the edit.

Per shot it:
  * extracts the source audio window that matches the conformed video window,
  * time-stretches it with ``atempo`` when the shot is sped up or ramped,
  * normalises it towards a common ambience level (quiet phone clips are lifted,
    loud wind-buffeted clips are tamed) and removes sub-bass wind rumble,
  * starts it ``j_lead`` seconds before the picture cut (J-cut) and lets it ring
    ``l_tail`` seconds past the cut (L-cut) with equal-length fades, so adjacent
    shots crossfade in the sound domain instead of hard-cutting.

Shots whose source has no audio stream are reported as ``silent_intervals`` so the
mixer can fill only those gaps with a library ambience bed.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence

SAMPLE_RATE = 48000


def has_audio_stream(path: Path | str) -> bool:
    """Return True when the media file carries at least one audio stream."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=index", "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        return False
    try:
        return bool(json.loads(result.stdout or "{}").get("streams"))
    except json.JSONDecodeError:
        return False


def measure_mean_volume(path: Path | str, start: float, duration: float) -> float | None:
    """Return the mean RMS level (dBFS) of an audio window, or None if unmeasurable."""
    result = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostats",
            "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.1, duration):.3f}",
            "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    match = re.search(r"mean_volume:\s*(-?[\d.]+|-inf)\s*dB", result.stderr or "")
    if not match or match.group(1) == "-inf":
        return None
    return float(match.group(1))


def atempo_chain(speed: float) -> list[str]:
    """Split a playback speed into ``atempo`` stages that stay inside 0.5..2.0."""
    speed = max(0.2, min(float(speed), 8.0))
    stages: list[str] = []
    while speed > 2.0:
        stages.append("atempo=2.0")
        speed /= 2.0
    while speed < 0.5:
        stages.append("atempo=0.5")
        speed /= 0.5
    if abs(speed - 1.0) > 1e-3:
        stages.append(f"atempo={speed:.4f}")
    return stages


def normalize_native_audio_config(value: Any) -> dict[str, Any] | None:
    """Accept ``true`` / mapping recipe syntax and return resolved settings or None."""
    if value is None or value is False:
        return None
    defaults: dict[str, Any] = {
        "volume": 1.0,
        "duck": 0.55,
        "j_lead": 0.5,
        "l_tail": 0.4,
        "target_mean_db": -31.0,
        "max_gain_db": 14.0,
        "highpass_hz": 135,
        "gap_fill": True,
    }
    if value is True:
        return defaults
    if isinstance(value, Mapping):
        if value.get("enabled", True) is False:
            return None
        merged = dict(defaults)
        merged.update({k: v for k, v in value.items() if k != "enabled"})
        return merged
    raise ValueError("native_audio must be true/false or a mapping")


def build_native_audio_timeline(
    shots: Sequence[Mapping[str, Any]],
    total_duration: float,
    output_path: Path | str,
    *,
    j_lead: float = 0.5,
    l_tail: float = 0.4,
    target_mean_db: float = -31.0,
    max_gain_db: float = 14.0,
    highpass_hz: int = 135,
    work_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Render the location-sound timeline.

    Each shot mapping needs: ``source`` (Path), ``src_start``, ``src_end``,
    ``timeline_start``, ``duration``, ``speed`` (effective playback speed) and may set
    ``volume`` (linear multiplier, default 1.0) or ``enabled`` (False mutes the shot).

    Returns ``{"audio_file", "active_intervals", "silent_intervals"}`` where the
    interval lists cover the picture duration of each shot.
    """
    output_path = Path(output_path)
    work = Path(work_dir) if work_dir else output_path.parent / "native_audio_parts"
    work.mkdir(parents=True, exist_ok=True)

    parts: list[tuple[Path, float]] = []
    active: list[tuple[float, float]] = []
    silent: list[tuple[float, float]] = []

    for idx, shot in enumerate(shots):
        src = Path(shot["source"])
        t_start = float(shot["timeline_start"])
        dur = float(shot["duration"])
        speed = max(0.2, float(shot.get("speed", 1.0) or 1.0))
        src_start = float(shot["src_start"])
        src_end = float(shot.get("src_end", src_start + dur * speed))
        vol_mult = float(shot.get("volume", 1.0))
        picture = (round(t_start, 3), round(t_start + dur, 3))

        if shot.get("enabled", True) is False or vol_mult <= 0 or not has_audio_stream(src):
            silent.append(picture)
            continue

        src_duration = float(shot.get("source_duration") or 0.0)
        lead = min(j_lead, t_start, src_start / speed)
        room_after = (src_duration - src_end) / speed if src_duration else l_tail
        tail = max(0.0, min(l_tail, room_after))
        if idx == len(shots) - 1:
            tail = 0.0
        out_len = dur + lead + tail
        read_start = max(0.0, src_start - lead * speed)
        read_len = out_len * speed

        mean_db = measure_mean_volume(src, read_start, read_len)
        if mean_db is None:
            silent.append(picture)
            continue
        if mean_db < -38.0:
            # Low-level camera audio: flag for ambient bed swell to prevent dead air
            silent.append(picture)
        # Avoid blasting broadband mic hiss on very quiet clips (+6 dB gentle lift max below -36 dB)
        effective_target = min(target_mean_db, mean_db + 6.0) if mean_db < -36.0 else target_mean_db
        gain_db = max(-12.0, min(max_gain_db, effective_target - mean_db))

        fade_in = max(0.12, lead)
        fade_out = max(0.15, tail)
        filters = atempo_chain(speed) + [
            f"highpass=f={int(highpass_hz)}",
            "equalizer=f=185:width_type=o:width=1.2:g=-3.5",
            "lowpass=f=12500",
            f"volume={gain_db:.2f}dB",
            "acompressor=threshold=-20dB:ratio=2.5:attack=15:release=250:makeup=1",
            "alimiter=limit=0.7",
            f"volume={vol_mult:.3f}",
            f"apad=whole_dur={out_len:.3f}",
            f"atrim=0:{out_len:.3f}",
            f"afade=t=in:st=0:d={fade_in:.3f}",
            f"afade=t=out:st={max(0.0, out_len - fade_out):.3f}:d={fade_out:.3f}",
        ]
        part = work / f"native_{idx:02d}.wav"
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-ss", f"{read_start:.3f}", "-t", f"{read_len + 0.2:.3f}",
                "-i", str(src), "-vn",
                "-af", ",".join(filters),
                "-ar", str(SAMPLE_RATE), "-ac", "2", str(part),
            ],
            check=True,
        )
        parts.append((part, max(0.0, t_start - lead)))
        active.append(picture)

    if not parts:
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                "-t", f"{total_duration:.3f}", str(output_path),
            ],
            check=True,
        )
        return {"audio_file": output_path, "active_intervals": active, "silent_intervals": silent}

    cmd = ["ffmpeg", "-y", "-v", "error"]
    for part, _ in parts:
        cmd.extend(["-i", str(part)])
    chains = []
    labels = []
    for i, (_, delay) in enumerate(parts):
        ms = int(round(delay * 1000))
        chains.append(f"[{i}:a]adelay={ms}|{ms}[n{i}]")
        labels.append(f"[n{i}]")
    mix = (
        f"{''.join(labels)}amix=inputs={len(parts)}:duration=longest:normalize=0,"
        f"apad=whole_dur={total_duration:.3f},atrim=0:{total_duration:.3f}[out]"
    )
    cmd.extend([
        "-filter_complex", ";".join(chains + [mix]),
        "-map", "[out]", "-ar", str(SAMPLE_RATE), "-ac", "2", str(output_path),
    ])
    subprocess.run(cmd, check=True)
    return {"audio_file": output_path, "active_intervals": active, "silent_intervals": silent}

