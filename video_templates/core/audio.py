"""
audio.py - Audio Mastering & Mixing Engine
Handles soundtrack resolution, ambient audio bed mixing,
smooth fade-ins/outs, and EBU R128 loudness normalization.
"""

import json
import subprocess  # nosec B404
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..config import REPO_ROOT, get_config

WORKSPACE_DIR = REPO_ROOT
AUDIO_LIB_DIR = WORKSPACE_DIR / "assets" / "audio"
AUDIO_SFX_DIR = AUDIO_LIB_DIR / "sfx"
AUDIO_BGM_DIR = AUDIO_LIB_DIR / "bg_music"
LEGACY_MUSIC_DIR = WORKSPACE_DIR / "bg_music"
LEGACY_SFX_DIR = WORKSPACE_DIR / "assets" / "ambient_sfx"


def get_audio_manifest():
    """Load the comprehensive audio library manifest with metadata & licenses."""
    cfg = get_config()
    candidates = [cfg.audio_dir / "manifest.json", AUDIO_LIB_DIR / "manifest.json"]
    for manifest_path in candidates:
        if manifest_path.is_file():
            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
    return {"sfx": [], "bg_music": []}


def resolve_audio(name_or_path, is_sfx=False):
    """
    Resolve an audio file by filename, relative path, or stem ID.
    Searches configured assets/audio library first, then falls back to workspace defaults.
    """
    if not name_or_path:
        return None
    p = Path(name_or_path)
    if p.is_file():
        return p.resolve()

    stem = p.stem.lower()
    cfg = get_config()

    # Priority directories depending on is_sfx
    if is_sfx:
        search_dirs = [
            cfg.sfx_dir,
            cfg.assets_dir / "ambient_sfx",
            cfg.bgm_dir,
            AUDIO_SFX_DIR,
            LEGACY_SFX_DIR,
            AUDIO_BGM_DIR,
            LEGACY_MUSIC_DIR,
        ]
    else:
        search_dirs = [
            cfg.bgm_dir,
            cfg.workspace_root / "bg_music",
            cfg.sfx_dir,
            AUDIO_BGM_DIR,
            LEGACY_MUSIC_DIR,
            AUDIO_SFX_DIR,
            LEGACY_SFX_DIR,
        ]

    seen_dirs: set[Path] = set()
    for s_dir in search_dirs:
        if s_dir in seen_dirs or not s_dir.exists():
            continue
        seen_dirs.add(s_dir)
        # Exact stem or filename match
        for f in s_dir.glob("**/*"):
            if f.is_file() and (f.name.lower() == name_or_path.lower() or f.stem.lower() == stem):
                return f.resolve()
        # Partial match
        matches = list(s_dir.glob(f"**/*{stem}*"))
        for m in matches:
            if m.is_file() and m.suffix.lower() in [".mp3", ".wav", ".ogg", ".aac", ".m4a", ".flac"]:
                return m.resolve()

    return None


def list_audio_items(kind="all", category=None):
    """
    Return filtered list of audio items from manifest or disk.
    kind: 'music', 'sfx', or 'all'
    category: optional filter like 'transitions', 'foley_ui', 'travel_upbeat', etc.
    """
    manifest = get_audio_manifest()
    results = []

    if kind in ["music", "all"]:
        for item in manifest.get("bg_music", []):
            if not category or category.lower() in item.get("category", "").lower():
                entry = dict(item)
                entry["type"] = "music"
                results.append(entry)

    if kind in ["sfx", "all"]:
        for item in manifest.get("sfx", []):
            if not category or category.lower() in item.get("category", "").lower():
                entry = dict(item)
                entry["type"] = "sfx"
                results.append(entry)

    return results


_AUDIO_CONFORM = "aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS"


def _loop_audio_prefix(stream_idx: int, duration: float) -> str:
    """Conform and infinitely loop an audio stream cleanly trimmed to ``duration``."""
    return f"[{stream_idx}:a]aloop=loop=-1:size=2e+09,{_AUDIO_CONFORM},apad,atrim=0:{float(duration):.3f}"


def build_audio_filter(
    total_duration,
    music_volume=1.0,
    sfx_volume=0.20,
    target_lufs=-16,
    has_sfx=True,
    voiceover_duration=None,
    voiceover_start=1.5,
    ducking_intervals=None,
    voiceover_is_timeline=False
):
    """
    Build FFmpeg audio filter complex string for:
    [1:a] Music track (with automatic dynamic ducking when voiceover is active)
    [2:a] Optional Ambient SFX track
    [3:a] Optional Voiceover track (spaced timeline or delayed single-block)
    Outputs: [aout] mastered to target LUFS.
    """
    fade_st = max(0.0, total_duration - 2.5)
    
    # Check if spaced multi-interval voiceover ducking is requested
    if ducking_intervals and len(ducking_intervals) > 0:
        # Keep music present under speech, with enough reduction for intelligibility.
        ramp_in = 0.55
        ramp_out = 1.0
        duck_val = 0.45 * music_volume
        diff = music_volume - duck_val

        # Sort and merge intervals that are close together
        sorted_ivs = sorted(ducking_intervals, key=lambda x: x[0])
        merged = []
        for s, e in sorted_ivs:
            if not merged:
                merged.append([s, e])
            else:
                prev_s, prev_e = merged[-1]
                if s <= prev_e + ramp_in + ramp_out:
                    merged[-1][1] = max(prev_e, e)
                else:
                    merged.append([s, e])

        parts = []
        for s, e in merged:
            r_in_s = max(0.0, s - ramp_in)
            r_out_e = min(total_duration, e + ramp_out)
            parts.append((f"between(t,{s:.2f},{e:.2f})", f"{duck_val:.2f}"))
            parts.append((f"between(t,{r_in_s:.2f},{s:.2f})", f"({music_volume:.2f}-{diff:.2f}*(t-{r_in_s:.2f})/{ramp_in:.2f})"))
            parts.append((f"between(t,{e:.2f},{r_out_e:.2f})", f"({duck_val:.2f}+{diff:.2f}*(t-{e:.2f})/{ramp_out:.2f})"))

        vol_expr = f"{music_volume:.2f}"
        for cond, val in reversed(parts):
            vol_expr = f"if({cond},{val},{vol_expr})"

        music_chain = (
            f"{_loop_audio_prefix(1, total_duration)},dynaudnorm=f=500:g=12:p=0.85,"
            f"afade=t=in:st=0:d=1.0,afade=t=out:st={fade_st:.2f}:d=2.5,"
            f"volume=eval=frame:volume='{vol_expr}'[mus];"
        )
        
        vox_idx = 3 if has_sfx else 2
        if voiceover_is_timeline:
            vox_chain = f"[{vox_idx}:a]{_AUDIO_CONFORM},apad,atrim=0:{total_duration:.2f},volume=1.35[vox];"
        else:
            delay_ms = int(voiceover_start * 1000)
            vox_chain = f"[{vox_idx}:a]{_AUDIO_CONFORM},adelay={delay_ms}|{delay_ms},volume=1.35[vox];"
            
        if has_sfx:
            sfx_chain = f"{_loop_audio_prefix(2, total_duration)},volume={sfx_volume},afade=t=in:st=0:d=2.0,afade=t=out:st={fade_st:.2f}:d=2.5[sfx];"
            mix_chain = "[mus][sfx][vox]amix=inputs=3:duration=first[amixed];"
            chains = music_chain + sfx_chain + vox_chain + mix_chain
        else:
            mix_chain = "[mus][vox]amix=inputs=2:duration=first[amixed];"
            chains = music_chain + vox_chain + mix_chain

    elif voiceover_duration and voiceover_duration > 0:
        d_in = max(0.0, voiceover_start - 0.25)
        d_out = min(total_duration, voiceover_start + voiceover_duration + 0.6)
        duck_vol = 0.45 * music_volume
        vol_expr = f"if(between(t,{d_in:.2f},{d_out:.2f}),{duck_vol:.2f},{music_volume:.2f})"
        
        music_chain = (
            f"{_loop_audio_prefix(1, total_duration)},dynaudnorm=f=500:g=12:p=0.85,"
            f"afade=t=in:st=0:d=1.0,afade=t=out:st={fade_st:.2f}:d=2.5,"
            f"volume=eval=frame:volume='{vol_expr}'[mus];"
        )
        
        vox_idx = 3 if has_sfx else 2
        delay_ms = int(voiceover_start * 1000)
        vox_chain = f"[{vox_idx}:a]{_AUDIO_CONFORM},adelay={delay_ms}|{delay_ms},volume=1.35[vox];"
        
        if has_sfx:
            sfx_chain = f"{_loop_audio_prefix(2, total_duration)},volume={sfx_volume},afade=t=in:st=0:d=2.0,afade=t=out:st={fade_st:.2f}:d=2.5[sfx];"
            mix_chain = "[mus][sfx][vox]amix=inputs=3:duration=first[amixed];"
            chains = music_chain + sfx_chain + vox_chain + mix_chain
        else:
            mix_chain = "[mus][vox]amix=inputs=2:duration=first[amixed];"
            chains = music_chain + vox_chain + mix_chain
            
    else:
        # Standard music + optional sfx mixing
        music_chain = f"{_loop_audio_prefix(1, total_duration)},dynaudnorm=f=500:g=12:p=0.85,afade=t=in:st=0:d=1.0,afade=t=out:st={fade_st:.2f}:d=2.5,volume={music_volume}[mus];"
        if has_sfx:
            sfx_chain = f"{_loop_audio_prefix(2, total_duration)},volume={sfx_volume},afade=t=in:st=0:d=2.0,afade=t=out:st={fade_st:.2f}:d=2.5[sfx];"
            mix_chain = "[mus][sfx]amix=inputs=2:duration=first[amixed];"
            chains = music_chain + sfx_chain + mix_chain
        else:
            mix_chain = "[mus]anull[amixed];"
            chains = music_chain + mix_chain

    norm_chain = (
        f"[amixed]loudnorm=I={target_lufs}:LRA=9:TP=-1.5,aresample=48000,"
        f"afade=t=out:st={fade_st:.2f}:d=2.5[aout]"
    )
    return chains + norm_chain


def _merge_intervals(intervals, gap=0.0):
    merged = []
    for s, e in sorted((float(a), float(b)) for a, b in intervals if float(b) > float(a)):
        if merged and s <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return merged


def interval_envelope(intervals, outside, inside, ramp_in=0.5, ramp_out=0.8, total_duration=None, merge_gap=None):
    """Build an FFmpeg ``volume=eval=frame`` expression that sits at ``outside`` and
    ramps linearly to ``inside`` across each interval (used for ducking and gating)."""
    gap = (ramp_in + ramp_out) if merge_gap is None else merge_gap
    merged = _merge_intervals(intervals, gap)
    if not merged:
        return f"{outside:.3f}"
    diff = inside - outside
    parts = []
    for s, e in merged:
        r_in_s = max(0.0, s - ramp_in)
        r_out_e = e + ramp_out if total_duration is None else min(total_duration, e + ramp_out)
        parts.append((f"between(t,{s:.2f},{e:.2f})", f"{inside:.3f}"))
        if s > r_in_s:
            parts.append((f"between(t,{r_in_s:.2f},{s:.2f})", f"({outside:.3f}+{diff:.3f}*(t-{r_in_s:.2f})/{s - r_in_s:.2f})"))
        if r_out_e > e:
            parts.append((f"between(t,{e:.2f},{r_out_e:.2f})", f"({inside:.3f}-{diff:.3f}*(t-{e:.2f})/{r_out_e - e:.2f})"))
    expr = f"{outside:.3f}"
    for cond, val in reversed(parts):
        expr = f"if({cond},{val},{expr})"
    return expr


def build_seamless_music_loop_chain(
    music_idx: int,
    total_duration: float,
    music_duration: float | None = None,
    crossfade_sec: float = 1.2,
) -> tuple[list[str], str]:
    """Build a deadlock-free FFmpeg audio chain that smoothly loops background music.

    Note: Using `asplit` + `acrossfade` on a single input stream overflows FFmpeg's
    internal filtergraph buffer queue after ~25-45s because `acrossfade` blocks its
    second input until the first input reaches EOF. Instead, when `music_duration`
    is shorter than `total_duration`, we shape the loop seam with triangular micro-fades
    before streaming through `aloop=loop=-1:size=2e+09`, guaranteeing 100% continuous
    playback with zero buffer-queue dropouts.
    """
    T = float(total_duration)
    if (
        music_duration is not None
        and float(music_duration) > crossfade_sec * 3.0
        and float(music_duration) < T - 0.25
    ):
        m_dur = float(music_duration)
        seam_d = min(float(crossfade_sec), max(0.4, m_dur * 0.04))
        fade_out_st = max(0.0, m_dur - seam_d)
        chain = (
            f"[{music_idx}:a]atrim=0:{m_dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={seam_d:.2f}:curve=tri,"
            f"afade=t=out:st={fade_out_st:.3f}:d={seam_d:.2f}:curve=tri,"
            f"aloop=loop=-1:size=2e+09,{_AUDIO_CONFORM},apad,atrim=0:{T:.3f}[mus_looped]"
        )
        return [chain], "[mus_looped]"

    return [f"{_loop_audio_prefix(music_idx, T)}[mus_looped]"], "[mus_looped]"


def build_layered_audio_filter(
    total_duration,
    *,
    music_idx=1,
    music_volume=0.30,
    music_duck_ratio=0.45,
    music_lowshelf_db=-8.0,
    music_presence_db=2.0,
    normalize_music=False,
    native_idx=None,
    native_volume=1.0,
    native_duck_ratio=0.55,
    sfx_idx=None,
    sfx_volume=0.30,
    sfx_floor_ratio=0.55,
    sfx_highpass_hz=130,
    sfx_gate_intervals=None,
    cue_idx=None,
    cue_volume=0.85,
    vox_idx=None,
    ducking_intervals=None,
    target_lufs=-16,
    music_duration=None,
):
    """Mix music, location sound, gated ambience, frame-accurate cues and voiceover.

    * ``native_idx``: timeline-aligned location sound (see ``native_audio.py``),
      ducked to ``native_volume * native_duck_ratio`` under narration.
    * ``sfx_gate_intervals``: when given, the library ambience bed maintains a continuous
      natural acoustic room-tone floor (``sfx_floor_ratio``) and swells to full volume
      during shots with no camera audio.
    * ``cue_idx``: frame-accurate transition/action/reveal SFX stem (``sfx_cues.py``).
    Output label: ``[aout]`` mastered to ``target_lufs``.
    """
    T = float(total_duration)
    fade_dur = 2.0
    fade_st = max(0.0, T - fade_dur)
    duck = ducking_intervals or []
    labels = []
    chains = []

    mus_expr = interval_envelope(duck, music_volume, music_volume * music_duck_ratio, 0.45, 0.50, T)
    loop_chains, loop_label = build_seamless_music_loop_chain(
        music_idx, T, music_duration=music_duration, crossfade_sec=2.5
    )
    chains.extend(loop_chains)
    mus_eq = ["highpass=f=50"]
    if abs(float(music_lowshelf_db)) > 0.05:
        mus_eq.append(f"lowshelf=g={float(music_lowshelf_db):.1f}:f=145:t=q:w=0.65")
    if abs(float(music_presence_db)) > 0.05:
        mus_eq.append(f"equalizer=f=2200:width_type=o:width=1.4:g={float(music_presence_db):.1f}")
    if normalize_music:
        mus_eq.append("dynaudnorm=f=500:g=11:p=0.85")
    mus_eq_str = ",".join(mus_eq)
    chains.append(
        f"{loop_label}{mus_eq_str},"
        f"afade=t=in:st=0:d=0.30,afade=t=out:st={fade_st:.2f}:d={fade_dur:.2f},"
        f"volume=eval=frame:volume='{mus_expr}'[mus]"
    )
    labels.append("[mus]")

    if native_idx is not None:
        nat_expr = interval_envelope(duck, native_volume, native_volume * native_duck_ratio, 0.35, 0.50, T)
        chains.append(
            f"[{native_idx}:a]{_AUDIO_CONFORM},apad,atrim=0:{T:.3f},volume=eval=frame:volume='{nat_expr}'[nat]"
        )
        labels.append("[nat]")

    if sfx_idx is not None:
        if sfx_gate_intervals is None:
            sfx_expr = f"{sfx_volume:.3f}"
        else:
            # Ambient bed never drops to zero: maintain a continuous room-tone acoustic floor
            # (default 55% volume) so there is never an unnatural vacuum of silence, and swell to 100%
            # during silent camera shots or gaps.
            sfx_floor = sfx_volume * float(sfx_floor_ratio)
            sfx_expr = interval_envelope(sfx_gate_intervals, sfx_floor, sfx_volume, 0.5, 0.5, T, merge_gap=0.05)
        hp_hz = max(20, int(sfx_highpass_hz))
        chains.append(
            f"{_loop_audio_prefix(sfx_idx, T)},highpass=f={hp_hz},lowpass=f=11000,"
            f"afade=t=in:st=0:d=0.30,volume=eval=frame:volume='{sfx_expr}'[sfx]"
        )
        labels.append("[sfx]")

    if cue_idx is not None:
        cue_expr = (
            interval_envelope(duck, cue_volume, cue_volume * 0.70, 0.15, 0.25, T)
            if duck
            else f"{cue_volume:.3f}"
        )
        chains.append(
            f"[{cue_idx}:a]{_AUDIO_CONFORM},apad,atrim=0:{T:.3f},volume=eval=frame:volume='{cue_expr}'[cue]"
        )
        labels.append("[cue]")

    if vox_idx is not None:
        chains.append(f"[{vox_idx}:a]{_AUDIO_CONFORM},apad,atrim=0:{T:.3f},volume=1.35[vox]")
        labels.append("[vox]")

    if len(labels) == 1:
        chains.append(f"{labels[0]}anull[amixed]")
    else:
        chains.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0[amixed]")
    # Gently tame excessive transient peaks pre-loudnorm so integrated LUFS reaches target cleanly,
    # and cap post-loudnorm output at -1.0 dBFS with auto-makeup disabled for clean AAC true peaks.
    chains.append(
        f"[amixed]atrim=0:{T:.3f},acompressor=threshold=-16dB:ratio=2.2:attack=10:release=120,"
        f"loudnorm=I={target_lufs}:LRA=11:TP=-1.5,aresample=48000,"
        f"alimiter=limit=0.891:attack=5:release=60:level=disabled,"
        f"afade=t=out:st={fade_st:.2f}:d={fade_dur:.2f},atrim=0:{T:.3f},asetpts=PTS-STARTPTS[aout]"
    )
    return ";".join(chains)


def _format_atempo_chain(speed: float) -> str:
    """Build a pitch-preserving FFmpeg `atempo` chain supporting 0.5x..2.0x safely."""
    spd = max(0.5, min(2.0, float(speed)))
    if abs(spd - 1.0) <= 1e-3:
        return ""
    return f"atempo={spd:.4f}"


def _format_music_mood_eq(mood: str | None) -> str:
    """Optional tonal shaping per musical cue ('warm', 'muffled', 'bright', 'driving')."""
    key = str(mood or "").strip().casefold()
    if key == "warm":
        return "lowpass=f=6800,equalizer=f=240:width_type=o:width=1.2:g=1.8"
    if key == "muffled":
        return "lowpass=f=1400"
    if key == "bright":
        return "highpass=f=80,treble=g=2.5"
    if key == "driving":
        return "bass=g=2.5:f=95,treble=g=1.5"
    return ""


def build_music_cues_from_shots(
    shot_music_rows: Sequence[Mapping[str, Any]],
    *,
    default_music: str | None,
    total_duration: float,
    resolve_fn=None,
) -> list[dict[str, Any]]:
    """Coalesce contiguous shot-level music/speed/mood settings into timeline cues."""
    resolve_impl = resolve_fn or resolve_audio
    default_resolved = resolve_impl(default_music) if default_music else None

    if not shot_music_rows:
        if not default_resolved:
            return []
        return [{
            "path": default_resolved,
            "start": 0.0,
            "end": float(total_duration),
            "speed": 1.0,
            "volume": 1.0,
            "mood": "",
            "crossfade": 1.8,
            "offset": None,
        }]

    raw_cues: list[dict[str, Any]] = []
    cur_track = default_music
    cur_speed = 1.0
    cur_vol = 1.0
    cur_mood = ""

    for row in shot_music_rows:
        st = float(row.get("start", 0.0))
        dur = max(0.1, float(row.get("duration", 0.0)))
        if row.get("music") is not None:
            cur_track = str(row["music"])
        if row.get("music_speed") is not None:
            cur_speed = max(0.65, min(1.50, float(row["music_speed"])))
        if row.get("music_volume") is not None:
            cur_vol = max(0.05, min(2.0, float(row["music_volume"])))
        if row.get("music_mood") is not None:
            cur_mood = str(row["music_mood"] or "")
        explicit_offset = row.get("music_offset")
        crossfade = float(row.get("music_crossfade", 1.8))

        resolved = resolve_impl(cur_track) if cur_track else default_resolved
        if not resolved:
            continue

        if raw_cues and explicit_offset is None:
            prev = raw_cues[-1]
            same_sig = (
                Path(prev["path"]).resolve() == Path(resolved).resolve()
                and abs(prev["speed"] - cur_speed) <= 1e-3
                and abs(prev["volume"] - cur_vol) <= 1e-2
                and prev["mood"] == cur_mood
            )
            if same_sig:
                prev["end"] = max(prev["end"], st + dur)
                continue

        raw_cues.append({
            "path": Path(resolved),
            "start": st,
            "end": st + dur,
            "speed": cur_speed,
            "volume": cur_vol,
            "mood": cur_mood,
            "crossfade": crossfade,
            "offset": float(explicit_offset) if explicit_offset is not None else None,
        })

    if not raw_cues:
        return []

    # Normalize boundaries continuously to [0.0 .. total_duration]
    raw_cues[0]["start"] = 0.0
    for idx in range(1, len(raw_cues)):
        raw_cues[idx]["start"] = raw_cues[idx - 1]["end"]
    raw_cues[-1]["end"] = max(raw_cues[-1]["start"] + 0.1, float(total_duration))
    return raw_cues


def render_dynamic_music_timeline(
    cues: Sequence[Mapping[str, Any]],
    total_duration: float,
    output_path: Path,
    *,
    default_crossfade: float = 1.8,
) -> Path | None:
    """Pre-render a multi-track, tempo-varied continuous 48 kHz WAV music stem."""
    if not cues:
        return None
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    T = max(0.5, float(total_duration))

    # Fast single-cue exact render if speed == 1.0 and no offset/mood overrides needed
    n_cues = len(cues)
    cue_list = [dict(c) for c in cues]

    # Compute exact acrossfade durations and half-overlap paddings so total == T
    xfs: list[float] = []
    for idx in range(1, n_cues):
        d_prev = max(0.2, float(cue_list[idx - 1]["end"]) - float(cue_list[idx - 1]["start"]))
        d_cur = max(0.2, float(cue_list[idx]["end"]) - float(cue_list[idx]["start"]))
        req_xf = float(cue_list[idx].get("crossfade", default_crossfade))
        xf = max(0.15, min(req_xf, d_prev * 0.42, d_cur * 0.42))
        xfs.append(xf)

    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error"]
    for c in cue_list:
        cmd.extend(["-i", str(c["path"])])

    chains: list[str] = []
    last_end_src: dict[str, float] = {}

    for idx, c in enumerate(cue_list):
        d_nom = max(0.2, float(c["end"]) - float(c["start"]))
        pad_head = 0.5 * xfs[idx - 1] if idx > 0 else 0.0
        pad_tail = 0.5 * xfs[idx] if idx < n_cues - 1 else 0.0
        seg_out_dur = d_nom + pad_head + pad_tail
        spd = max(0.65, min(1.50, float(c.get("speed", 1.0))))
        vol = max(0.05, min(2.0, float(c.get("volume", 1.0))))
        mood_flt = _format_music_mood_eq(c.get("mood"))
        tempo_flt = _format_atempo_chain(spd)

        p_str = str(Path(c["path"]).resolve())
        offset_s = c.get("offset")
        if offset_s is None:
            # Continue seamlessly through source time if reusing the same track across tempo shifts
            offset_s = last_end_src.get(p_str, 0.0)
        last_end_src[p_str] = float(offset_s) + d_nom * spd

        steps = [
            f"[{idx}:a]aloop=loop=-1:size=2e+09",
            _AUDIO_CONFORM,
        ]
        if float(offset_s) > 0.02:
            steps.append(f"atrim=start={float(offset_s):.3f},asetpts=PTS-STARTPTS")
        if tempo_flt:
            steps.append(tempo_flt)
        if mood_flt:
            steps.append(mood_flt)
        if abs(vol - 1.0) > 0.01:
            steps.append(f"volume={vol:.3f}")
        steps.append(f"apad,atrim=0:{seg_out_dur:.3f},asetpts=PTS-STARTPTS[mcue{idx}]")
        chains.append(",".join(steps))

    if n_cues == 1:
        chains.append(f"[mcue0]atrim=0:{T:.3f},asetpts=PTS-STARTPTS[mout]")
    else:
        cur_lbl = "[mcue0]"
        for idx in range(1, n_cues):
            out_lbl = "[mout]" if idx == n_cues - 1 else f"[mx{idx}]"
            chains.append(
                f"{cur_lbl}[mcue{idx}]acrossfade=d={xfs[idx - 1]:.3f}:c1=tri:c2=tri{out_lbl}"
            )
            cur_lbl = out_lbl

    cmd.extend([
        "-filter_complex", ";".join(chains),
        "-map", "[mout]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        "-t", f"{T:.3f}",
        str(output_path),
    ])
    subprocess.run(cmd, check=True)
    return output_path

