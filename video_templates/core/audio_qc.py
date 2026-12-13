"""
audio_qc.py - Model-Free Audio Critique & Spectrogram QC Generator.

Inspired by `earshot` (measure, critique, BAND_FIX, sheet) and `Clipwing/real-sfx`
(loudness floor, stereo phase correlation, post-encode true-peak check).
Runs natively on Python + SciPy + FFmpeg + Matplotlib with zero heavy model weights.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from scipy import signal

SAMPLE_RATE = 48000

BAND_DEFINITIONS: tuple[tuple[str, str, float, float], ...] = (
    ("sub_20_60", "Sub (20-60 Hz)", 20.0, 60.0),
    ("low_60_250", "Low (60-250 Hz)", 60.0, 250.0),
    ("lowmid_250_1000", "Low-Mid (250-1k Hz)", 250.0, 1000.0),
    ("mid_1k_4k", "Mid (1-4 kHz)", 1000.0, 4000.0),
    ("presence_4k_8k", "Presence (4-8 kHz)", 4000.0, 8000.0),
    ("air_8k_16k", "Air (8-16 kHz)", 8000.0, 16000.0),
)

BAND_FIX: dict[str, tuple[str, str]] = {
    "sub_20_60": (
        "Thin bottom: pick warmer music or add a subtle low hit under title reveals.",
        "Too much 20-60 Hz sub rumble eats headroom and muddies speakers: high-pass camera audio/SFX at 120 Hz and dip sub on bass-heavy music by 3-5 dB.",
    ),
    "low_60_250": (
        "Weak low body: choose a fuller music track with natural warm bass.",
        "Boomy 60-250 Hz energy: wind/engine drone or bass buildup is masking clarity; trim low shelf on camera audio and music.",
    ),
    "lowmid_250_1000": (
        "Hollow body: 250 Hz-1 kHz warmth is scooped.",
        "Muddy/boxy low-mids: cut 300-500 Hz by 2-3 dB on heavy stems.",
    ),
    "mid_1k_4k": (
        "Muffled clarity: 1-4 kHz detail is buried under low-end boom; clear bass or add crisp real foley cues.",
        "Harsh mids: tame 1.5-3 kHz on loud camera clips or voice.",
    ),
    "presence_4k_8k": (
        "Dull transients: foley clicks and crisp natural details lack bite.",
        "Sibilant/harsh presence: low-pass or de-ess bright hiss around 5-8 kHz.",
    ),
    "air_8k_16k": (
        "No air (>8 kHz): audio sounds dark or low-bitrate.",
        "Hissy top end (>8 kHz): gentle 11-12 kHz low-pass on camera wind or ambient beds.",
    ),
}


def decode_audio_pcm(media_path: Path | str, sample_rate: int = SAMPLE_RATE) -> tuple[np.ndarray, int]:
    """Decode any audio/video file to float32 stereo PCM ``(N, 2)`` via FFmpeg."""
    path = Path(media_path)
    if not path.is_file():
        raise FileNotFoundError(f"Audio/media file not found: {path}")

    cmd = [
        "ffmpeg", "-nostdin", "-v", "error",
        "-i", str(path),
        "-vn", "-ac", "2", "-ar", str(sample_rate),
        "-f", "f32le", "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg decode failed for {path.name}: {err}")
    if not proc.stdout:
        return np.zeros((0, 2), dtype=np.float32), sample_rate

    samples = np.frombuffer(proc.stdout, dtype=np.float32)
    frames = len(samples) // 2
    if frames == 0:
        return np.zeros((0, 2), dtype=np.float32), sample_rate
    return samples[: frames * 2].reshape(frames, 2), sample_rate


def _bs1770_k_weight(stereo: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Apply ITU-R BS.1770-4 K-weighting pre-filter (stage 1 shelf + stage 2 HPF at 48 kHz)."""
    if sr != 48000:
        stereo = signal.resample_poly(stereo, 48000, sr, axis=0)
    # Stage 1: high-shelf (+4 dB above ~1.7 kHz at 48 kHz)
    b1 = np.array([1.53512485958697, -2.69169618940638, 1.19839281085285], dtype=np.float64)
    a1 = np.array([1.0, -1.69065929318241, 0.73248077421585], dtype=np.float64)
    # Stage 2: RLB high-pass (~38 Hz at 48 kHz)
    b2 = np.array([1.0, -2.0, 1.0], dtype=np.float64)
    a2 = np.array([1.0, -1.99004745483398, 0.99007225036621], dtype=np.float64)
    y = signal.lfilter(b1, a1, stereo.astype(np.float64), axis=0)
    return signal.lfilter(b2, a2, y, axis=0)


def compute_integrated_lufs(stereo: np.ndarray, sr: int = SAMPLE_RATE) -> tuple[float, float]:
    """Return ``(integrated_lufs, lra_lu)`` following BS.1770 gating on 400 ms blocks."""
    if len(stereo) < int(0.4 * sr):
        rms = float(np.sqrt(np.mean(stereo.astype(np.float64) ** 2) + 1e-12))
        return round(-0.691 + 10.0 * np.log10(max(rms ** 2, 1e-12)), 2), 0.0

    k = _bs1770_k_weight(stereo, sr=sr)
    step = int(0.1 * 48000)
    win = int(0.4 * 48000)
    n = len(k)
    if n < win:
        return -70.0, 0.0

    sq = np.mean(k ** 2, axis=1)
    cs = np.concatenate(([0.0], np.cumsum(sq)))
    starts = np.arange(0, n - win + 1, step)
    energies = (cs[starts + win] - cs[starts]) / float(win)
    loudness = -0.691 + 10.0 * np.log10(np.maximum(energies, 1e-12))

    abs_mask = loudness >= -70.0
    if not np.any(abs_mask):
        return -70.0, 0.0
    rel_thresh = -0.691 + 10.0 * np.log10(max(float(np.mean(energies[abs_mask])), 1e-12)) - 10.0
    gated = energies[loudness >= rel_thresh]
    if len(gated) == 0:
        gated = energies[abs_mask]
    int_lufs = float(-0.691 + 10.0 * np.log10(max(float(np.mean(gated)), 1e-12)))

    # Short-term 3s blocks for LRA estimate (p95 - p10)
    win3 = int(3.0 * 48000)
    if n >= win3:
        st_starts = np.arange(0, n - win3 + 1, int(0.25 * 48000))
        st_e = (cs[st_starts + win3] - cs[st_starts]) / float(win3)
        st_l = -0.691 + 10.0 * np.log10(np.maximum(st_e, 1e-12))
        st_valid = st_l[st_l >= max(-70.0, int_lufs - 20.0)]
        lra = float(np.percentile(st_valid, 95) - np.percentile(st_valid, 10)) if len(st_valid) >= 3 else 0.0
    else:
        lra = 0.0
    return round(int_lufs, 2), round(max(0.0, lra), 2)


def compute_true_peak_dbtp(stereo: np.ndarray) -> tuple[float, float]:
    """Return ``(sample_peak_db, true_peak_4x_dbtp)``."""
    if len(stereo) == 0:
        return -90.0, -90.0
    sample_peak = float(np.max(np.abs(stereo)))
    sample_db = float(20.0 * np.log10(max(sample_peak, 1e-9)))
    # 4x oversample in chunks to keep memory tiny even on long mixes
    tp = sample_peak
    chunk = 48000 * 15
    for start in range(0, len(stereo), chunk):
        seg = stereo[start : start + chunk]
        up = signal.resample_poly(seg, 4, 1, axis=0)
        tp = max(tp, float(np.max(np.abs(up))))
    tp_db = float(20.0 * np.log10(max(tp, 1e-9)))
    return round(sample_db, 2), round(tp_db, 2)


def detect_audio_onsets(mono: np.ndarray, sr: int = SAMPLE_RATE, min_sep_s: float = 0.12) -> list[float]:
    """Fast model-free spectral-flux onset detector returning timestamps in seconds."""
    if len(mono) < 2048:
        return []
    n_fft = 2048
    hop = 480  # 10 ms at 48 kHz
    _, times, Zxx = signal.stft(mono, fs=sr, nperseg=n_fft, noverlap=n_fft - hop)
    mag = np.log1p(10.0 * np.abs(Zxx))
    diff = np.maximum(0.0, np.diff(mag, axis=1, prepend=mag[:, :1]))
    flux = np.sum(diff, axis=0)
    if np.max(flux) <= 1e-9:
        return []
    norm_flux = (flux - np.median(flux)) / (np.std(flux) + 1e-9)
    min_dist = max(1, int(round(min_sep_s * sr / hop)))
    peaks, _ = signal.find_peaks(norm_flux, height=1.35, distance=min_dist, prominence=0.8)
    return [round(float(times[p]), 3) for p in peaks]


def analyze_audio_track(
    media_path: Path | str,
    *,
    visual_cuts: Sequence[float] | None = None,
    cut_tolerance_s: float = 0.22,
) -> dict[str, Any]:
    """Extract objective broadcast, spectral, stereo, silence, and onset-sync metrics."""
    stereo, sr = decode_audio_pcm(media_path, sample_rate=SAMPLE_RATE)
    duration = float(len(stereo)) / float(sr) if len(stereo) else 0.0
    if len(stereo) == 0:
        return {
            "path": str(media_path),
            "duration_s": 0.0,
            "integrated_lufs": -70.0,
            "lra_lu": 0.0,
            "sample_peak_db": -90.0,
            "true_peak_dbtp": -90.0,
            "crest_db": 0.0,
            "lr_correlation": 1.0,
            "side_to_mid_db": -90.0,
            "start_silence_s": 0.0,
            "end_silence_s": 0.0,
            "max_gap_s": 0.0,
            "pct_digital_silence": 100.0,
            "quietest_tenth_db": -90.0,
            "ripple_db": 0.0,
            "spectral_centroid_hz": 0.0,
            "bands_pct": {k: 0.0 for k, _, _, _ in BAND_DEFINITIONS},
            "onset_count": 0,
            "cuts_evaluated": len(visual_cuts or []),
            "cuts_with_sound_pct": 0.0,
        }

    mono = stereo.mean(axis=1)
    lufs, lra = compute_integrated_lufs(stereo, sr=sr)
    sample_db, tp_db = compute_true_peak_dbtp(stereo)
    rms_all = float(np.sqrt(np.mean(mono ** 2) + 1e-12))
    rms_db = 20.0 * np.log10(max(rms_all, 1e-9))
    crest_db = round(max(0.0, tp_db - rms_db), 2)

    # Stereo correlation & width
    l_ch, r_ch = stereo[:, 0], stereo[:, 1]
    if np.std(l_ch) < 1e-8 or np.std(r_ch) < 1e-8:
        corr = 1.0
    else:
        corr = float(np.corrcoef(l_ch, r_ch)[0, 1])
        if np.isnan(corr):
            corr = 1.0
    mid = 0.5 * (l_ch + r_ch)
    side = 0.5 * (l_ch - r_ch)
    s2m = 20.0 * np.log10((float(np.sqrt(np.mean(side ** 2))) + 1e-9) / (float(np.sqrt(np.mean(mid ** 2))) + 1e-9))

    # Windowed level diagnostics (50 ms & 250 ms) for silence & bed steadiness
    win50 = int(0.05 * sr)
    if len(mono) >= win50:
        n_w50 = len(mono) // win50
        blk50 = mono[: n_w50 * win50].reshape(n_w50, win50)
        db50 = 20.0 * np.log10(np.maximum(np.sqrt(np.mean(blk50 ** 2, axis=1)), 1e-9))
    else:
        n_w50 = 1
        db50 = np.array([20.0 * np.log10(max(float(np.sqrt(np.mean(mono ** 2))), 1e-9))])

    active_idx = np.where(db50 > -45.0)[0]
    if len(active_idx) == 0:
        start_sil = round(duration, 2)
        end_sil = round(duration, 2)
        max_gap = round(duration, 2)
    else:
        start_sil = round(float(active_idx[0]) * 0.05, 2)
        end_sil = round(float(n_w50 - 1 - active_idx[-1]) * 0.05, 2)
        silent_mask = db50 <= -45.0
        # Measure interior gaps (excluding opening 1.0s fade-in and closing 2.5s fade-out)
        trim_s = min(n_w50, int(1.0 / 0.05))
        trim_e = max(trim_s, n_w50 - int(2.5 / 0.05))
        interior = silent_mask[trim_s:trim_e]
        max_run = 0
        run = 0
        for v in interior:
            run = run + 1 if v else 0
            if run > max_run:
                max_run = run
        max_gap = round(max_run * 0.05, 2)

    win250 = int(0.25 * sr)
    if len(mono) >= win250:
        n_w250 = len(mono) // win250
        blk250 = mono[: n_w250 * win250].reshape(n_w250, win250)
        db250 = 20.0 * np.log10(np.maximum(np.sqrt(np.mean(blk250 ** 2, axis=1)), 1e-9))
    else:
        db250 = np.array([20.0 * np.log10(max(float(np.sqrt(np.mean(mono ** 2))), 1e-9))])
    pct_dig_sil = round(float(100.0 * np.mean(db250 < -70.0)), 2)
    quietest_tenth = round(float(np.percentile(db250, 10)), 2)
    ripple_db = round(float(np.percentile(db50, 75) - np.percentile(db50, 25)), 2)

    # 6-band spectral distribution
    freqs, psd = signal.welch(mono, fs=sr, nperseg=min(8192, len(mono)))
    valid_mask = (freqs >= 20.0) & (freqs < 16000.0)
    total_e = float(np.sum(psd[valid_mask])) + 1e-18
    bands_pct: dict[str, float] = {}
    for key, _, lo, hi in BAND_DEFINITIONS:
        m = (freqs >= lo) & (freqs < hi)
        bands_pct[key] = round(float(100.0 * np.sum(psd[m]) / total_e), 2)
    centroid_hz = round(float(np.sum(freqs[valid_mask] * psd[valid_mask]) / total_e), 1)

    onsets = detect_audio_onsets(mono, sr=sr)
    cuts_list = [float(c) for c in (visual_cuts or []) if float(c) > 0.25 and float(c) < duration - 0.5]
    cuts_matched = 0
    if cuts_list and onsets:
        arr = np.asarray(onsets, dtype=np.float64)
        for c in cuts_list:
            if float(np.min(np.abs(arr - c))) <= cut_tolerance_s:
                cuts_matched += 1
    cuts_pct = round(cuts_matched / len(cuts_list), 3) if cuts_list else None

    return {
        "path": str(media_path),
        "duration_s": round(duration, 2),
        "integrated_lufs": lufs,
        "lra_lu": lra,
        "sample_peak_db": sample_db,
        "true_peak_dbtp": tp_db,
        "crest_db": crest_db,
        "lr_correlation": round(corr, 3),
        "side_to_mid_db": round(s2m, 2),
        "start_silence_s": start_sil,
        "end_silence_s": end_sil,
        "max_gap_s": max_gap,
        "pct_digital_silence": pct_dig_sil,
        "quietest_tenth_db": quietest_tenth,
        "ripple_db": ripple_db,
        "spectral_centroid_hz": centroid_hz,
        "bands_pct": bands_pct,
        "onset_count": len(onsets),
        "cuts_evaluated": len(cuts_list),
        "cuts_with_sound_pct": cuts_pct,
    }


def critique_audio_mix(
    metrics: Mapping[str, Any],
    *,
    target_lufs: float = -16.0,
    has_dialogue: bool = False,
) -> dict[str, Any]:
    """Score analyzed audio metrics and emit timestamped/band-specific fixes."""
    issues: list[dict[str, Any]] = []
    score = 100
    penalties = {"critical": 25, "major": 15, "minor": 6}

    def add_issue(severity: str, code: str, detail: str, fix: str) -> None:
        nonlocal score
        score -= penalties.get(severity, 5)
        issues.append({"severity": severity, "code": code, "detail": detail, "fix": fix})

    dur = float(metrics.get("duration_s", 0.0))
    if dur <= 0.1:
        return {
            "status": "fail",
            "score": 0,
            "verdict": "silent_or_missing",
            "issues": [{"severity": "critical", "code": "empty", "detail": "Audio stream is silent or empty", "fix": "Ensure audio inputs exist and are mapped."}],
            "metrics": dict(metrics),
        }

    bands = metrics.get("bands_pct") or {}
    sub_pct = float(bands.get("sub_20_60", 0.0))
    low_pct = float(bands.get("low_60_250", 0.0))
    mid_pct = float(bands.get("mid_1k_4k", 0.0))
    air_pct = float(bands.get("air_8k_16k", 0.0))

    if sub_pct > 34.0:
        add_issue("major", "sub_mud", f"Sub (20-60 Hz) dominates at {sub_pct:.1f}%", BAND_FIX["sub_20_60"][1])
    if (sub_pct + low_pct) > 72.0:
        add_issue("major", "low_end_heavy", f"Low end (<250 Hz) consumes {sub_pct + low_pct:.1f}% of mix energy", BAND_FIX["low_60_250"][1])
    min_mid = 5.0 if has_dialogue else 3.5
    if mid_pct < min_mid:
        add_issue("major", "buried_mids", f"Mid clarity (1-4 kHz) is only {mid_pct:.1f}%", BAND_FIX["mid_1k_4k"][0])
    if air_pct > 18.0:
        add_issue("minor", "excess_air_hiss", f"High air band (8-16 kHz) at {air_pct:.1f}% may hiss", BAND_FIX["air_8k_16k"][1])

    tp = float(metrics.get("true_peak_dbtp", -90.0))
    if tp > -0.3:
        add_issue("major", "true_peak_clip", f"True peak {tp:.2f} dBTP risks AAC distortion", "Set loudnorm TP=-1.5 or lower pre-limiter ceiling.")

    lufs = float(metrics.get("integrated_lufs", -70.0))
    if lufs < target_lufs - 3.5:
        add_issue("major", "too_quiet", f"Integrated loudness {lufs:.1f} LUFS is below target {target_lufs:.1f} LUFS", "Raise mix level or check loudnorm target.")
    elif lufs > target_lufs + 3.0:
        add_issue("minor", "too_loud", f"Integrated loudness {lufs:.1f} LUFS exceeds target {target_lufs:.1f} LUFS", "Lower music_volume or check target_lufs.")

    corr = float(metrics.get("lr_correlation", 1.0))
    if corr < -0.25:
        add_issue("critical", "phase_cancellation", f"L/R stereo correlation is {corr:.2f} (phase-inverted)", "Fold opposite-phase channels to mono/louder channel before mixing.")

    max_gap = float(metrics.get("max_gap_s", 0.0))
    if max_gap > 0.75:
        add_issue("major", "mid_silence_gap", f"Detected {max_gap:.2f}s silent gap mid-timeline", "Enable continuous room-tone ambient bed / sfx_floor.")

    start_sil = float(metrics.get("start_silence_s", 0.0))
    if start_sil > 1.25:
        add_issue("minor", "slow_audio_start", f"Opening stays below -45 dBFS for {start_sil:.2f}s", "Trim opening silence or start ambient/music fade-in immediately at 0.0s.")

    cuts_eval = int(metrics.get("cuts_evaluated", 0) or 0)
    cuts_pct = metrics.get("cuts_with_sound_pct")
    if cuts_eval >= 3 and cuts_pct is not None and cuts_pct < 0.35:
        add_issue("minor", "uncued_cuts", f"Only {cuts_pct * 100:.0f}% of visual cuts align with an audio onset", "Enable sfx_cues (subtle paper/shutter/whoosh hits) or snap cuts to music beats.")

    score = max(0, min(100, score))
    has_crit = any(i["severity"] == "critical" for i in issues)
    status = "fail" if has_crit or score < 60 else ("warn" if issues else "pass")
    verdict = "broadcast_ready" if score >= 88 and not has_crit else ("acceptable" if score >= 70 else "needs_work")

    return {
        "status": status,
        "score": score,
        "verdict": verdict,
        "target_lufs": target_lufs,
        "issues": issues,
        "metrics": dict(metrics),
    }


def generate_audio_qc_sheet(
    media_path: Path | str,
    output_png: Path | str,
    *,
    critique_result: Mapping[str, Any] | None = None,
    cuts: Sequence[float] | None = None,
    display_name: str | None = None,
) -> Path:
    """Render an annotated PNG with waveform, log spectrogram, 6-band EQ, and scorecard."""
    os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "videofy_mpl"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    stereo, sr = decode_audio_pcm(media_path, sample_rate=SAMPLE_RATE)
    if critique_result is None:
        metrics = analyze_audio_track(media_path, visual_cuts=cuts)
        critique_result = critique_audio_mix(metrics)
    else:
        metrics = critique_result.get("metrics") or analyze_audio_track(media_path, visual_cuts=cuts)

    output_png = Path(output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)
    mono = stereo.mean(axis=1) if len(stereo) else np.zeros(sr, dtype=np.float32)
    dur = len(mono) / float(sr)
    cuts_list = [float(c) for c in (cuts or []) if 0.0 < float(c) < dur]

    plt.rcParams.update({
        "figure.facecolor": "#0f1116",
        "axes.facecolor": "#161a22",
        "axes.edgecolor": "#2c3340",
        "text.color": "#e6edf3",
        "axes.labelcolor": "#9fb0c3",
        "xtick.color": "#9fb0c3",
        "ytick.color": "#9fb0c3",
    })
    fig = plt.figure(figsize=(14, 8), dpi=130)
    gs = fig.add_gridspec(3, 2, height_ratios=[1.1, 1.8, 1.3], width_ratios=[1.5, 1.0], hspace=0.38, wspace=0.22)

    # 1. Waveform + cuts
    ax_wav = fig.add_subplot(gs[0, :])
    ds = max(1, len(mono) // 2400)
    t_ax = np.linspace(0.0, dur, len(mono[::ds]))
    ax_wav.plot(t_ax, mono[::ds], color="#58a6ff", linewidth=0.65, alpha=0.9)
    ax_wav.fill_between(t_ax, -np.abs(mono[::ds]), np.abs(mono[::ds]), color="#58a6ff", alpha=0.18)
    for c in cuts_list:
        ax_wav.axvline(c, color="#f2cc60", linestyle="--", linewidth=0.8, alpha=0.65)
    score = critique_result.get("score", 0)
    verdict = critique_result.get("verdict", "").upper()
    title_name = display_name or Path(media_path).name
    ax_wav.set_title(
        f"Audio QC: {title_name}   |   Score: {score}/100 ({verdict})   |   "
        f"{metrics.get('integrated_lufs', 0):.1f} LUFS   TruePeak {metrics.get('true_peak_dbtp', 0):.1f} dBTP",
        fontsize=11, fontweight="bold", loc="left", pad=8,
    )
    ax_wav.set_xlim(0.0, max(0.1, dur))
    ax_wav.set_ylim(-1.05, 1.05)
    ax_wav.set_ylabel("Amplitude")

    # 2. Spectrogram
    ax_spec = fig.add_subplot(gs[1, :])
    f_s, t_s, Sxx = signal.spectrogram(mono, fs=sr, nperseg=2048, noverlap=1536)
    Sxx_db = 10.0 * np.log10(np.maximum(Sxx, 1e-11))
    freq_mask = (f_s >= 20.0) & (f_s <= 16000.0)
    ax_spec.pcolormesh(t_s, f_s[freq_mask], Sxx_db[freq_mask], shading="auto", cmap="magma", vmin=-95, vmax=-20)
    ax_spec.set_yscale("log")
    ax_spec.set_ylim(25, 16000)
    ax_spec.set_ylabel("Freq (Hz)")
    ax_spec.set_xlabel("Timeline (s)")
    for c in cuts_list:
        ax_spec.axvline(c, color="#7ee787", linestyle=":", linewidth=0.8, alpha=0.7)

    # 3a. 6-Band EQ bar chart
    ax_eq = fig.add_subplot(gs[2, 0])
    bands = metrics.get("bands_pct") or {}
    labels = ["Sub\n20-60", "Low\n60-250", "LowMid\n250-1k", "Mid\n1k-4k", "Pres\n4k-8k", "Air\n8k-16k"]
    vals = [float(bands.get(k, 0.0)) for k, _, _, _ in BAND_DEFINITIONS]
    colors = [
        "#f85149" if (vals[0] > 34.0) else "#3fb950",
        "#f85149" if (vals[0] + vals[1] > 72.0) else "#3fb950",
        "#58a6ff",
        "#f85149" if (vals[3] < 3.5) else "#3fb950",
        "#58a6ff",
        "#d29922" if (vals[5] > 18.0) else "#58a6ff",
    ]
    bars = ax_eq.bar(labels, vals, color=colors, width=0.58)
    for bar, v in zip(bars, vals):
        ax_eq.text(bar.get_x() + bar.get_width() / 2.0, v + 1.2, f"{v:.1f}%", ha="center", va="bottom", fontsize=8)
    ax_eq.set_ylim(0, max(45.0, max(vals) + 12.0))
    ax_eq.set_ylabel("Energy %")
    ax_eq.set_title("6-Band Spectral Balance", fontsize=10, loc="left")

    # 3b. Issues & Stats Box
    ax_txt = fig.add_subplot(gs[2, 1])
    ax_txt.axis("off")
    stat_lines = [
        f"LRA: {metrics.get('lra_lu', 0):.1f} LU   |   Crest: {metrics.get('crest_db', 0):.1f} dB",
        f"L/R Corr: {metrics.get('lr_correlation', 1):.3f}   |   Side/Mid: {metrics.get('side_to_mid_db', 0):.1f} dB",
        f"Max Interior Gap: {metrics.get('max_gap_s', 0):.2f}s   |   Centroid: {metrics.get('spectral_centroid_hz', 0):.0f} Hz",
        f"Cut Sync: {metrics.get('cuts_with_sound_pct') * 100:.0f}% ({metrics.get('cuts_evaluated')} cuts)"
        if metrics.get("cuts_with_sound_pct") is not None else f"Onsets Detected: {metrics.get('onset_count', 0)}",
        "",
        "Critique Findings:",
    ]
    iss = critique_result.get("issues") or []
    if not iss:
        stat_lines.append("  [PASS] Balanced spectrum, clean peaks, zero silent gaps.")
    else:
        for item in iss[:4]:
            stat_lines.append(f"  [{item['severity'].upper()}] {item['detail']}")
    ax_txt.text(0.02, 0.96, "\n".join(stat_lines), va="top", ha="left", fontsize=8.5, family="monospace")

    fig.savefig(output_png, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    return output_png


def audit_media_audio(
    media_path: Path | str,
    *,
    output_png: Path | str | None = None,
    visual_cuts: Sequence[float] | None = None,
    target_lufs: float = -16.0,
    has_dialogue: bool = False,
    display_name: str | None = None,
) -> dict[str, Any]:
    """Run full audio analysis, critique, and optional PNG report generation."""
    metrics = analyze_audio_track(media_path, visual_cuts=visual_cuts)
    critique = critique_audio_mix(metrics, target_lufs=target_lufs, has_dialogue=has_dialogue)
    if output_png:
        png = generate_audio_qc_sheet(
            media_path,
            output_png,
            critique_result=critique,
            cuts=visual_cuts,
            display_name=display_name,
        )
        critique["qc_png"] = str(png)
    return critique
