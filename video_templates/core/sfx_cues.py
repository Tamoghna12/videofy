"""
sfx_cues.py - Frame-Accurate Foley & SFX Cue Engine.

Ported from `Clipwing/real-sfx` placement & mixing principles:
  * Trims padded silence (`active_start`..`active_end`) from SFX files.
  * Anchors cues by ``start``, ``arrive`` (first energy within 6 dB of peak),
    ``peak``, or ``end`` so sound lands on the exact cut or reveal frame.
  * Folds phase-inverted stereo cues (L/R correlation < -0.3) to mono so they
    never vanish on phone speakers.
  * Applies subtractive HPF/LPF shaping and optional voiceover ducking.
"""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .audio import _AUDIO_CONFORM, interval_envelope
from .audio_qc import decode_audio_pcm

SAMPLE_RATE = 48000
MAX_FFMPEG_CUES_PER_BATCH = 28


@lru_cache(maxsize=256)
def analyze_sfx_clip(path_str: str) -> dict[str, Any]:
    """Measure audible trim bounds, arrival/peak landmarks, and stereo phase."""
    stereo, sr = decode_audio_pcm(path_str, sample_rate=SAMPLE_RATE)
    if len(stereo) == 0:
        return {
            "duration": 0.0,
            "active_start": 0.0,
            "active_end": 0.0,
            "arrive_time": 0.0,
            "peak_time": 0.0,
            "lr_correlation": 1.0,
            "louder_channel": 0,
            "mean_db": -90.0,
        }

    l_ch, r_ch = stereo[:, 0], stereo[:, 1]
    l_rms = float(np.sqrt(np.mean(l_ch ** 2)))
    r_rms = float(np.sqrt(np.mean(r_ch ** 2)))
    louder_ch = 0 if l_rms >= r_rms else 1
    if np.std(l_ch) < 1e-8 or np.std(r_ch) < 1e-8:
        corr = 1.0
    else:
        corr = float(np.corrcoef(l_ch, r_ch)[0, 1])
        if np.isnan(corr):
            corr = 1.0

    # Use louder channel if opposite-phase stereo would otherwise cancel mono sum
    mono = stereo[:, louder_ch] if corr < -0.3 else stereo.mean(axis=1)
    dur = len(mono) / float(sr)
    abs_m = np.abs(mono)
    peak_idx = int(np.argmax(abs_m))
    peak_val = float(abs_m[peak_idx])
    peak_time = peak_idx / float(sr)

    # 10 ms RMS envelope for active bounds and arrival landmark
    hop = max(1, int(0.01 * sr))
    n_blk = max(1, len(mono) // hop)
    blk = mono[: n_blk * hop].reshape(n_blk, hop)
    rms = np.sqrt(np.mean(blk ** 2, axis=1) + 1e-12)
    rms_db = 20.0 * np.log10(np.maximum(rms, 1e-9))
    max_rms_db = float(np.max(rms_db))

    # Audible region within 35 dB of peak block (min -60 dBFS)
    thresh_db = max(-60.0, max_rms_db - 35.0)
    aud_idx = np.where(rms_db >= thresh_db)[0]
    if len(aud_idx):
        act_start = max(0.0, (int(aud_idx[0]) * hop) / float(sr) - 0.015)
        act_end = min(dur, ((int(aud_idx[-1]) + 1) * hop) / float(sr) + 0.03)
    else:
        act_start, act_end = 0.0, dur

    # Arrival: first 10 ms window reaching within 6 dB of peak RMS
    arr_idx = np.where(rms_db >= (max_rms_db - 6.0))[0]
    arrive_time = float(arr_idx[0] * hop) / float(sr) if len(arr_idx) else peak_time

    mean_db = float(20.0 * np.log10(max(float(np.sqrt(np.mean(mono ** 2))), 1e-9)))
    if peak_val <= 1e-8:
        arrive_time = 0.0

    return {
        "duration": round(dur, 4),
        "active_start": round(act_start, 4),
        "active_end": round(act_end, 4),
        "arrive_time": round(arrive_time, 4),
        "peak_time": round(peak_time, 4),
        "lr_correlation": round(corr, 3),
        "louder_channel": louder_ch,
        "mean_db": round(mean_db, 2),
    }


def compute_cue_start_time(cue_t: float, anchor: str, analysis: Mapping[str, Any]) -> tuple[float, float]:
    """Return ``(timeline_start_s, clip_trim_start_s)`` for an anchored cue."""
    act_start = float(analysis.get("active_start", 0.0))
    act_end = float(analysis.get("active_end", analysis.get("duration", 0.0)))
    norm_anchor = str(anchor or "arrive").strip().casefold()

    if norm_anchor == "start":
        offset = 0.0
    elif norm_anchor == "peak":
        offset = max(0.0, float(analysis.get("peak_time", 0.0)) - act_start)
    elif norm_anchor == "end":
        offset = max(0.0, act_end - act_start)
    else:
        # "arrive": fast impacts / shutters land crisply without early whoosh lead
        offset = max(0.0, float(analysis.get("arrive_time", 0.0)) - act_start)

    tl_start = float(cue_t) - offset
    extra_trim = 0.0
    if tl_start < 0.0:
        extra_trim = -tl_start
        tl_start = 0.0
    return round(tl_start, 4), round(act_start + extra_trim, 4)


def _render_cue_batch(
    batch: Sequence[Mapping[str, Any]],
    total_duration: float,
    output_path: Path,
) -> Path:
    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error"]
    chains: list[str] = []
    labels: list[str] = []

    for idx, item in enumerate(batch):
        src = Path(item["file"])
        cmd.extend(["-i", str(src)])
        info = analyze_sfx_clip(str(src.resolve()))
        tl_start, clip_start = compute_cue_start_time(
            float(item.get("t", 0.0)),
            str(item.get("anchor", "arrive")),
            info,
        )
        act_end = float(info.get("active_end") or info.get("duration") or 1.0)
        max_dur = item.get("max_dur")
        clip_end = min(act_end, clip_start + float(max_dur)) if max_dur else act_end
        clip_end = min(clip_end, clip_start + max(0.05, total_duration - tl_start))
        if clip_end <= clip_start + 0.02:
            clip_end = clip_start + 0.05

        seg_dur = clip_end - clip_start
        fade_in = min(float(item.get("fade_in", 0.01)), seg_dur * 0.35)
        fade_out = min(float(item.get("fade_out", 0.04)), seg_dur * 0.45)

        stages = [
            _AUDIO_CONFORM,
            f"atrim=start={clip_start:.4f}:end={clip_end:.4f}",
            "asetpts=PTS-STARTPTS",
        ]
        # Fold opposite-phase stereo SFX to the louder channel so they remain audible in mono
        if float(info.get("lr_correlation", 1.0)) < -0.3:
            ch = "c0" if int(info.get("louder_channel", 0)) == 0 else "c1"
            stages.append(f"pan=stereo|c0={ch}|c1={ch}")
        if item.get("highpass"):
            stages.append(f"highpass=f={int(item['highpass'])}")
        if item.get("lowpass"):
            stages.append(f"lowpass=f={int(item['lowpass'])}")
        # Target each foley element around -22 dBFS normalized peak baseline before user gain_db
        gain_db = float(item.get("gain_db", -14.0))
        stages.append(f"volume={gain_db:.2f}dB")
        if fade_in > 0.002:
            stages.append(f"afade=t=in:st=0:d={fade_in:.4f}")
        if fade_out > 0.002 and seg_dur > fade_out + 0.01:
            stages.append(f"afade=t=out:st={seg_dur - fade_out:.4f}:d={fade_out:.4f}")
        delay_ms = max(0, int(round(tl_start * 1000)))
        if delay_ms > 0:
            stages.append(f"adelay={delay_ms}|{delay_ms}")
        stages.append(f"apad=whole_dur={total_duration:.3f}")
        stages.append(f"atrim=0:{total_duration:.3f}")
        lbl = f"[c{idx}]"
        chains.append(f"[{idx}:a]{','.join(stages)}{lbl}")
        labels.append(lbl)

    if len(labels) == 1:
        mix_chain = f"{labels[0]}alimiter=limit=0.891:level=disabled[out]"
    else:
        mix_chain = f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,alimiter=limit=0.891:level=disabled[out]"
    chains.append(mix_chain)
    cmd.extend([
        "-filter_complex", ";".join(chains),
        "-map", "[out]", "-ar", str(SAMPLE_RATE), "-ac", "2",
        str(output_path),
    ])
    subprocess.run(cmd, check=True)
    return output_path


def render_sfx_cue_track(
    cues: Sequence[Mapping[str, Any]],
    total_duration: float,
    output_path: Path | str,
    *,
    ducking_intervals: Sequence[tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """Render a stereo 48 kHz WAV containing all frame-accurate SFX cues."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    valid = [dict(c) for c in cues if c.get("file") and Path(c["file"]).is_file()]
    T = max(0.5, float(total_duration))

    if not valid:
        subprocess.run(
            [
                "ffmpeg", "-y", "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                "-t", f"{T:.3f}", str(out),
            ],
            check=True,
        )
        return {"audio_file": out, "cue_count": 0, "cues": []}

    work_dir = out.parent / "_cue_batches"
    work_dir.mkdir(parents=True, exist_ok=True)

    batch_wavs: list[Path] = []
    for b_idx in range(0, len(valid), MAX_FFMPEG_CUES_PER_BATCH):
        chunk = valid[b_idx : b_idx + MAX_FFMPEG_CUES_PER_BATCH]
        b_path = work_dir / f"batch_{b_idx // MAX_FFMPEG_CUES_PER_BATCH:02d}.wav"
        _render_cue_batch(chunk, T, b_path)
        batch_wavs.append(b_path)

    # Combine batch WAVs and optionally duck under speech (voice-safe)
    duck_expr = (
        interval_envelope(ducking_intervals, 1.0, 0.45, 0.25, 0.35, T)
        if ducking_intervals
        else None
    )
    if len(batch_wavs) == 1 and not duck_expr:
        batch_wavs[0].replace(out)
    else:
        cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error"]
        for bw in batch_wavs:
            cmd.extend(["-i", str(bw)])
        if len(batch_wavs) == 1:
            fc = f"[0:a]volume=eval=frame:volume='{duck_expr}',alimiter=limit=0.891:level=disabled[out]"
        else:
            inputs_lbl = "".join(f"[{i}:a]" for i in range(len(batch_wavs)))
            fc = f"{inputs_lbl}amix=inputs={len(batch_wavs)}:duration=longest:normalize=0"
            if duck_expr:
                fc += f",volume=eval=frame:volume='{duck_expr}'"
            fc += ",alimiter=limit=0.891:level=disabled[out]"
        cmd.extend([
            "-filter_complex", fc, "-map", "[out]",
            "-ar", str(SAMPLE_RATE), "-ac", "2", str(out),
        ])
        subprocess.run(cmd, check=True)
        for bw in batch_wavs:
            bw.unlink(missing_ok=True)

    return {"audio_file": out, "cue_count": len(valid), "cues": valid}


def build_automatic_shot_cues(
    timeline_events: Sequence[Mapping[str, Any]],
    resolve_sfx: Callable[[str], Path | str | None],
    *,
    min_spacing_s: float = 0.70,
    level_offset_db: float = 0.0,
) -> list[dict[str, Any]]:
    """Build subtle, real-sfx-inspired cues for cuts, photo cards, and reveals.

    Recognized ``event["kind"]`` values:
      - ``explicit``: user-configured cue (`file`, `t`, `anchor`, `gain_db`).
      - ``layout_reveal``: Polaroid/collage reveal (`paper_slide_flip` / `camera_shutter_snap`).
      - ``transition``: Act / crossfade transition (`whoosh_fast` / `whoosh_cinematic_deep`).
      - ``still_cut``: Still photo entry (`camera_shutter_snap`).
    """
    cues: list[dict[str, Any]] = []
    last_t = -999.0

    for ev in sorted(timeline_events, key=lambda e: float(e.get("t", 0.0))):
        t = float(ev.get("t", 0.0))
        kind = str(ev.get("kind", "")).strip().casefold()
        if t < 0.05:
            continue
        if kind != "explicit" and (t - last_t) < min_spacing_s:
            continue

        if kind == "explicit":
            asset = resolve_sfx(str(ev["file"]))
            if asset:
                cues.append({
                    "t": t,
                    "file": str(asset),
                    "anchor": ev.get("anchor", "arrive"),
                    "gain_db": float(ev.get("gain_db", -12.0)) + level_offset_db,
                    "highpass": ev.get("highpass", 120),
                    "lowpass": ev.get("lowpass"),
                    "label": ev.get("label", "explicit"),
                })
                last_t = t
        elif kind == "layout_reveal":
            asset = resolve_sfx(str(ev.get("sfx") or "paper_slide_flip.mp3")) or resolve_sfx("camera_shutter_snap.mp3")
            if asset:
                cues.append({
                    "t": t,
                    "file": str(asset),
                    "anchor": "arrive",
                    "gain_db": float(ev.get("gain_db", -13.0)) + level_offset_db,
                    "highpass": 180,
                    "lowpass": 9000,
                    "max_dur": 0.45,
                    "label": ev.get("label", "layout_reveal"),
                })
                last_t = t
        elif kind == "still_cut":
            asset = resolve_sfx(str(ev.get("sfx") or "camera_shutter_snap.mp3"))
            if asset:
                cues.append({
                    "t": t,
                    "file": str(asset),
                    "anchor": "arrive",
                    "gain_db": float(ev.get("gain_db", -16.0)) + level_offset_db,
                    "highpass": 220,
                    "lowpass": 8500,
                    "max_dur": 0.35,
                    "label": ev.get("label", "still_cut"),
                })
                last_t = t
        elif kind == "transition":
            asset = resolve_sfx(str(ev.get("sfx") or "whoosh_fast.mp3")) or resolve_sfx("whip_pan_swish.mp3")
            if asset:
                cues.append({
                    "t": t,
                    "file": str(asset),
                    "anchor": "peak",
                    "gain_db": float(ev.get("gain_db", -17.0)) + level_offset_db,
                    "highpass": 200,
                    "lowpass": 5200,
                    "max_dur": 0.65,
                    "label": ev.get("label", "transition"),
                })
                last_t = t

    return cues
