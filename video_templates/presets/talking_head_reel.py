"""
talking_head_reel.py - Preset: 9:16 Talking-Head Reel (Reels / Shorts / TikTok).

Combines:
- Transcript-first jump-cut A-roll spine with alternating 1.0x <-> 1.15x punch-ins
- Full-screen or split-top B-roll & slide overlays with subtle Ken Burns motion
- Hyperframes transparent motion-graphics overlay compositing with automatic
  fallback to built-in dark-glass FFmpeg callout cards
- 9:16 safe-zone kinetic word-highlighted Whisper ASS captions
- 6-stage broadcast vocal chain on real recorded A-roll voice + optional
  Qwen3-TTS voice-clone pickup patches (`voice_patches`)
- Subtle ducked background music + frame-accurate pop/whoosh SFX cues mastered to -14 LUFS
- Intel Arc QSV hardware encoding, SegmentCache, --preview mode, and 12-frame QC sheet
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..core.accel import get_encoder_args
from ..core.audio import _AUDIO_CONFORM, _loop_audio_prefix, resolve_audio
from ..core.conformer import probe_clip_duration
from ..core.grading import get_color_filter
from ..core.motion_graphics import render_cues_to_hyperframes_dir
from ..core.overlays import FONT_BOLD, FONT_REG, clean_text
from ..core.qc import generate_contact_sheet
from ..core.render_cache import SegmentCache, preview_encoder_args, segment_cache_key
from ..core.sfx_cues import build_automatic_shot_cues, render_sfx_cue_track
from ..core.silence_trim import has_audio_stream
from ..core.talking_head import (
    IMAGE_EXTENSIONS,
    build_jump_cut_segments,
    detect_retakes_and_fillers,
    discover_talking_head_assets,
    generate_talking_head_ass,
    remap_words_to_segments,
    split_into_utterances,
    transcribe_aroll_words,
)
from ..core.voiceover import generate_voiceover
from ..integrations.hyperframes import (
    discover_hyperframes_overlays,
    export_hyperframes_cues,
    normalize_hyperframes_config,
    render_hyperframes_overlays,
)

# 6-stage broadcast vocal shaping + pre-mix voice leveling (-16 LUFS) so even quiet phone mics sit cleanly over music
TALKING_HEAD_VOCAL_CHAIN = (
    "highpass=f=80,"
    "equalizer=f=220:width_type=o:width=1.0:g=-1.5,"
    "equalizer=f=3200:width_type=o:width=1.2:g=2.4,"
    "equalizer=f=10000:width_type=h:width=2000:g=1.5,"
    "dynaudnorm=f=150:g=11:p=0.90:m=16,"
    "acompressor=threshold=-18dB:ratio=2.0:attack=20:release=120:makeup=2.0,"
    "loudnorm=I=-16:TP=-1.5:LRA=11"
)


def _run_ffmpeg(cmd: list[str], *, label: str = "ffmpeg") -> None:
    proc = subprocess.run(  # nosec B603
        cmd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip()[-1200:]
        raise RuntimeError(f"[{label}] FFmpeg failed (exit {proc.returncode}):\n{err_tail}")


def _resolve_media_path(filename: str | Path, footage_dir: Path, project_dir: Path | None = None) -> Path:
    cand = Path(str(filename)).expanduser()
    if cand.is_absolute() and cand.is_file():
        return cand.resolve()
    for base in (footage_dir, project_dir):
        if base is not None:
            joined = (base / cand).resolve()
            if joined.is_file():
                return joined
    matches = list(footage_dir.rglob(cand.name))
    if matches:
        return matches[0].resolve()
    raise FileNotFoundError(f"Media file not found: {filename} (searched {footage_dir})")


def _build_aroll_segment_video_filter(
    *,
    width: int,
    height: int,
    fps: int,
    zoom: float,
    color_filter: str,
    effect: str = "normal",
    seg_duration: float = 3.0,
) -> str:
    eff = str(effect or "normal").strip().casefold()
    z = max(1.0, min(1.6, float(zoom)))
    if eff == "punch_in" and z < 1.22:
        z = 1.24

    steps: list[str] = [f"fps={int(fps)}"]

    if eff in {"slow_push", "bw_dramatic"}:
        # Smooth continuous camera push-in (z -> z + 0.14) using per-frame scale + fixed crop
        z_end = min(1.55, z + 0.14)
        dur = max(0.25, float(seg_duration))
        cur_z = f"({z:.3f}+({z_end - z:.3f})*min(1,t/{dur:.3f}))"
        steps.append(
            f"scale=w='trunc({width}*{cur_z}/2)*2':h='trunc({height}*{cur_z}/2)*2':"
            f"force_original_aspect_ratio=increase:eval=frame"
        )
        steps.append(f"crop={width}:{height}:(iw-{width})/2:(ih-{height})*0.34")
    else:
        sw = max(width, int(round(width * z / 2.0) * 2))
        sh = max(height, int(round(height * z / 2.0) * 2))
        # Frame slightly toward upper third (0.34) so punch-in zooms keep speaker eyes centered
        crop_x = f"(iw-{width})/2"
        crop_y = f"(ih-{height})*0.34"
        steps.append(f"scale={sw}:{sh}:force_original_aspect_ratio=increase")
        steps.append(f"crop={width}:{height}:{crop_x}:{crop_y}")

    if eff == "bw_dramatic":
        # High-contrast moody B&W comedic beat with heavy vignette
        steps.append("hue=s=0,eq=contrast=1.28:brightness=-0.04:gamma=0.92,vignette=PI/4.2")
    elif color_filter:
        steps.append(color_filter)

    steps.extend(["setsar=1", "format=yuv420p"])
    return ",".join(steps)


def _conform_aroll_segment(
    *,
    src_path: Path,
    dest_path: Path,
    start: float,
    end: float,
    zoom: float,
    width: int,
    height: int,
    fps: int,
    color_filter: str,
    src_has_audio: bool,
    preview: bool,
    accel: str,
    effect: str = "normal",
) -> Path:
    seg_dur = max(0.08, float(end) - float(start))
    vf = _build_aroll_segment_video_filter(
        width=width,
        height=height,
        fps=fps,
        zoom=zoom,
        color_filter=color_filter,
        effect=effect,
        seg_duration=seg_dur,
    )
    fade_d = min(0.015, seg_dur * 0.25)
    enc_args = preview_encoder_args() if preview else get_encoder_args(accel)

    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error"]
    cmd.extend(["-ss", f"{float(start):.3f}", "-t", f"{seg_dur:.3f}", "-i", str(src_path)])

    if src_has_audio:
        af = (
            f"{_AUDIO_CONFORM},"
            f"afade=t=in:st=0:d={fade_d:.4f},"
            f"afade=t=out:st={max(0.0, seg_dur - fade_d):.4f}:d={fade_d:.4f}"
        )
        cmd.extend(["-vf", vf, "-af", af, "-map", "0:v:0", "-map", "0:a:0"])
    else:
        cmd.extend(["-f", "lavfi", "-t", f"{seg_dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"])
        cmd.extend(["-vf", vf, "-map", "0:v:0", "-map", "1:a:0"])

    cmd.extend([*enc_args, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-shortest", str(dest_path)])
    _run_ffmpeg(cmd, label="talking_head_segment")
    return dest_path


def _prepare_broll_overlay_clip(
    *,
    media_path: Path,
    dest_path: Path,
    duration: float,
    mode: str,
    width: int,
    height: int,
    fps: int,
    ken_burns: bool,
    color_filter: str,
    preview: bool,
) -> tuple[Path, int, int]:
    """Conform a B-roll video or still slide into a timed overlay clip and return ``(path, x, y)``."""
    is_split = str(mode or "fullscreen").strip().casefold() in {"split_top", "card", "top_card", "pip_top"}
    scale = width / 1080.0
    if is_split:
        ow = int(round(920 * scale / 2.0) * 2)
        oh = int(round(620 * scale / 2.0) * 2)
        pos_x = int(round((width - ow) / 2.0))
        pos_y = int(round(170 * scale))
    else:
        ow = width
        oh = height
        pos_x = 0
        pos_y = 0

    is_still = media_path.suffix.lower() in IMAGE_EXTENSIONS
    dur = max(0.4, float(duration))
    total_frames = max(1, int(round(dur * fps)))

    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error"]
    if is_still:
        cmd.extend(["-loop", "1", "-t", f"{dur:.3f}", "-i", str(media_path)])
    else:
        cmd.extend(["-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", str(media_path)])

    steps: list[str] = []
    if is_still and ken_burns and not preview:
        # Smooth subtle push-in 1.00 -> 1.06 on still slides
        steps.append(f"scale={ow * 2}:{oh * 2}:force_original_aspect_ratio=increase")
        steps.append(f"crop={ow * 2}:{oh * 2}")
        steps.append(
            f"zoompan=z='min(1.06,1+0.06*on/{total_frames})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={ow}x{oh}:fps={fps}"
        )
    else:
        steps.append(f"fps={fps}")
        steps.append(f"scale={ow}:{oh}:force_original_aspect_ratio=increase")
        steps.append(f"crop={ow}:{oh}")

    if color_filter and not is_still:
        steps.append(color_filter)
    if is_split:
        pad_px = max(2, int(round(6 * scale)))
        steps.append(f"drawbox=x=0:y=0:w={ow}:h={oh}:color=0xE5A93C@0.90:t={pad_px}")

    steps.extend(["setsar=1", "format=yuv420p"])
    vf = ",".join(steps)

    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p"]
    cmd.extend(["-vf", vf, "-an", "-t", f"{dur:.3f}", *enc, str(dest_path)])
    _run_ffmpeg(cmd, label="talking_head_broll")
    return dest_path, pos_x, pos_y


def _build_builtin_callout_filters(
    callouts: Sequence[Mapping[str, Any]],
    *,
    width: int,
    height: int,
    suppressed_ids: set[str],
) -> list[str]:
    """Build crisp Jeff Su-style dark-glass callout pills for cues not handled by Hyperframes."""
    scale = width / 1080.0
    filters: list[str] = []

    for item in callouts:
        cid = str(item.get("id") or "").strip()
        if cid and cid in suppressed_ids:
            continue
        title_txt = clean_text(item.get("title") or item.get("text") or "")
        sub_txt = clean_text(item.get("subtitle") or "")
        if not title_txt and not sub_txt:
            continue

        at = max(0.0, float(item.get("at", item.get("start", 0.0))))
        dur = max(0.5, float(item.get("duration", 3.0)))
        end = float(item.get("end", at + dur))
        if end <= at:
            continue
        fade = min(0.22, (end - at) * 0.25)

        pos = str(item.get("position", "top")).strip().casefold()
        box_w = int(round(900 * scale))
        box_h = int(round((150 if sub_txt else 104) * scale))
        box_x = int(round((width - box_w) / 2.0))
        if pos == "center":
            box_y = int(round(height * 0.42))
        elif pos == "lower":
            box_y = int(round(height * 0.62))
        else:
            box_y = int(round(190 * scale))

        accent_h = max(3, int(round(5 * scale)))
        title_fs = max(18, int(round(38 * scale)))
        sub_fs = max(14, int(round(23 * scale)))
        title_y = box_y + int(round((28 if sub_txt else 32) * scale))
        sub_y = box_y + int(round(88 * scale))

        alpha_expr = (
            f"if(between(t,{at:.2f},{end:.2f}),"
            f"if(lt(t,{at + fade:.2f}),(t-{at:.2f})/{fade:.2f},"
            f"if(gt(t,{end - fade:.2f}),({end:.2f}-t)/{fade:.2f},1)),0)"
        )
        enable_expr = f"between(t,{at:.2f},{end:.2f})"

        filters.append(
            f"drawbox=x={box_x}:y={box_y}:w={box_w}:h={box_h}:color=0x0E1117@0.82:t=fill:enable='{enable_expr}'"
        )
        filters.append(
            f"drawbox=x={box_x}:y={box_y}:w={box_w}:h={accent_h}:color=0xF5B82E@0.95:t=fill:enable='{enable_expr}'"
        )
        if title_txt:
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{title_txt}':fontsize={title_fs}:"
                f"fontcolor=white:x=(w-text_w)/2:y={title_y}:alpha='{alpha_expr}'"
            )
        if sub_txt:
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{sub_txt}':fontsize={sub_fs}:"
                f"fontcolor=0xF5B82E:x=(w-text_w)/2:y={sub_y}:alpha='{alpha_expr}'"
            )

    return filters


def _synthetic_words_from_segments(segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Fallback word timings distributed across segment text when Whisper words aren't present."""
    words: list[dict[str, Any]] = []
    cursor = 0.0
    for seg in segments:
        if seg.get("keep", True) is False:
            continue
        dur = max(0.05, float(seg["end"]) - float(seg["start"]))
        tokens = [t for t in str(seg.get("text") or "").split() if t.strip()]
        if tokens:
            step = dur / len(tokens)
            for idx, tok in enumerate(tokens):
                w_s = cursor + idx * step
                w_e = cursor + (idx + 1) * step
                words.append({"word": tok, "start": round(w_s, 3), "end": round(w_e, 3)})
        cursor += dur
    return words


def _apply_voice_patches(
    *,
    voice_wav: Path,
    patched_wav: Path,
    voice_patches: Sequence[Mapping[str, Any]],
    total_duration: float,
    work_dir: Path,
    default_voice_sample: str | None,
    tts_backend: str,
    custom_pronunciations: Mapping[str, Any] | None,
    cache_dir: Path | str | None,
    use_cache: bool,
) -> Path:
    """Splice optional Qwen3-TTS voice-clone pickup lines onto specific timeline windows."""
    valid_patches = [p for p in voice_patches if isinstance(p, Mapping) and str(p.get("text", "")).strip()]
    if not valid_patches:
        return voice_wav

    patch_files: list[tuple[float, float, Path]] = []
    for idx, patch in enumerate(valid_patches):
        at = max(0.0, float(patch.get("at", patch.get("start", 0.0))))
        text = str(patch["text"]).strip()
        sample = patch.get("voice_sample") or default_voice_sample or "conversational"
        speed = float(patch.get("speed", 0.94))
        out_p = work_dir / f"voice_patch_{idx:02d}.wav"
        res = generate_voiceover(
            text=text,
            output_path=out_p,
            speed=speed,
            reference_audio=sample,
            tts_backend=tts_backend,
            custom_pronunciations=dict(custom_pronunciations or {}),
            cache_dir=cache_dir,
            use_cache=use_cache,
        )
        p_dur = float(res.get("duration") or probe_clip_duration(out_p) or 1.0)
        end = float(patch.get("end", at + p_dur))
        patch_files.append((at, max(at + 0.1, end), out_p))

    mute_conds = [f"between(t,{s:.3f},{e:.3f})" for s, e, _ in patch_files]
    mute_expr = f"if({'+'.join(mute_conds)},0,1)"

    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error", "-i", str(voice_wav)]
    for _, _, p_wav in patch_files:
        cmd.extend(["-i", str(p_wav)])

    chains = [f"[0:a]{_AUDIO_CONFORM},volume=eval=frame:volume='{mute_expr}'[base_v]"]
    mix_inputs = ["[base_v]"]
    for idx, (at, _, _) in enumerate(patch_files, start=1):
        delay_ms = max(0, int(round(at * 1000)))
        lbl = f"[vp{idx}]"
        chains.append(
            f"[{idx}:a]{_AUDIO_CONFORM},adelay={delay_ms}|{delay_ms},"
            f"apad=whole_dur={total_duration:.3f},atrim=0:{total_duration:.3f}{lbl}"
        )
        mix_inputs.append(lbl)

    chains.append(
        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=longest:normalize=0,"
        f"atrim=0:{total_duration:.3f}[vout]"
    )
    cmd.extend(["-filter_complex", ";".join(chains), "-map", "[vout]", "-ar", "48000", "-ac", "2", str(patched_wav)])
    _run_ffmpeg(cmd, label="talking_head_voice_patch")
    return patched_wav


def render(
    footage_dir,
    output_file,
    qc_file=None,
    *,
    a_roll=None,
    segments=None,
    b_roll_inserts=None,
    callouts=None,
    hyperframes=None,
    captions=None,
    voice_patches=None,
    auto_cut=None,
    title="",
    subtitle="",
    handle="",
    grade_preset="clean_landscape",
    lut_name=None,
    music_track="lofi_midnight_study.mp3",
    music_volume=None,
    sfx_cues=True,
    cue_volume=None,
    voice_sample="conversational",
    tts_backend="auto",
    custom_pronunciations=None,
    max_duration=90.0,
    fps=24,
    accel="auto",
    preview=False,
    cache_dir=None,
    use_segment_cache=True,
    project_name=None,
    _project_dir=None,
    **kwargs,
) -> dict[str, Any]:
    """Render a polished 9:16 talking-head Reel/Short with jump cuts, B-roll, Hyperframes, and Whisper captions."""
    del kwargs  # Accept shared runner kwargs cleanly without error

    footage_root = Path(footage_dir).resolve()
    out_path = Path(output_file).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proj_dir = Path(_project_dir).resolve() if _project_dir else None

    width, height = (540, 960) if preview else (1080, 1920)
    render_fps = 18 if preview else int(fps or 24)

    work_dir = out_path.parent / f"_tmp_{out_path.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)

    seg_cache = SegmentCache(cache_dir, enabled=bool(use_segment_cache))

    try:
        # 1. Discover A-roll
        assets = discover_talking_head_assets(footage_root, a_roll=a_roll)
        aroll_path: Path = assets["a_roll"]
        raw_dur = float(probe_clip_duration(aroll_path) or 0.0)
        src_has_audio = has_audio_stream(aroll_path)

        auto_cfg = dict(auto_cut) if isinstance(auto_cut, Mapping) else {}
        cap_cfg = dict(captions) if isinstance(captions, Mapping) else {"enabled": bool(captions if captions is not None else True)}
        captions_enabled = bool(cap_cfg.get("enabled", True))
        whisper_model = str(cap_cfg.get("whisper_model", "base"))

        # 2. Resolve kept A-roll segments + Whisper word timestamps
        raw_words: list[dict[str, Any]] = []
        active_segments: list[dict[str, Any]] = []

        if segments:
            for seg in segments:
                if not isinstance(seg, Mapping) or seg.get("keep", True) is False:
                    continue
                s = max(0.0, float(seg["start"]))
                e = min(raw_dur, float(seg["end"])) if raw_dur > 0 else float(seg["end"])
                if e <= s + 0.05:
                    continue
                active_segments.append(
                    {
                        "start": round(s, 3),
                        "end": round(e, 3),
                        "zoom": float(seg.get("zoom", 1.0)),
                        "effect": str(seg.get("effect", "normal")).strip().casefold(),
                        "sfx": seg.get("sfx"),
                        "text": str(seg.get("text", "")).strip(),
                        "keep": True,
                    }
                )

        needs_whisper = (not active_segments) or (
            captions_enabled and str(cap_cfg.get("source", "whisper")).strip().casefold() == "whisper"
        )
        if needs_whisper and src_has_audio and not cap_cfg.get("skip_whisper", False):
            try:
                asr = transcribe_aroll_words(
                    aroll_path,
                    model_size=whisper_model,
                    cache_dir=cache_dir,
                    use_cache=True,
                )
                raw_words = list(asr.get("words") or [])
            except Exception as exc:
                print(f"[TalkingHead] ⚠️ Whisper transcription unavailable ({exc}); falling back to segment text.")

        if not active_segments:
            if raw_words:
                utts = split_into_utterances(
                    raw_words,
                    pause_threshold_s=float(auto_cfg.get("pause_threshold_s", 0.45)),
                )
                annotated = detect_retakes_and_fillers(
                    utts,
                    drop_fillers=bool(auto_cfg.get("drop_fillers", True)),
                    retake_detection=bool(auto_cfg.get("retake_detection", True)),
                )
                built = build_jump_cut_segments(
                    annotated,
                    total_duration=raw_dur,
                    auto_punch_in=bool(auto_cfg.get("auto_punch_in", True)),
                    punch_zoom=float(auto_cfg.get("punch_zoom", 1.15)),
                )
                active_segments = built["segments"]

            if not active_segments:
                cap_end = min(raw_dur, float(max_duration or 90.0)) if raw_dur > 0 else 5.0
                active_segments = [{"start": 0.0, "end": round(cap_end, 3), "zoom": 1.0, "text": "", "keep": True}]

        # Enforce max_duration cap cleanly across segments
        max_dur_limit = float(max_duration) if max_duration else 90.0
        capped_segments: list[dict[str, Any]] = []
        running_dur = 0.0
        for seg in active_segments:
            seg_d = seg["end"] - seg["start"]
            if running_dur >= max_dur_limit:
                break
            if running_dur + seg_d > max_dur_limit:
                trimmed_end = round(seg["start"] + (max_dur_limit - running_dur), 3)
                if trimmed_end > seg["start"] + 0.15:
                    seg = dict(seg)
                    seg["end"] = trimmed_end
                    capped_segments.append(seg)
                    running_dur = max_dur_limit
                break
            capped_segments.append(seg)
            running_dur += seg_d
        active_segments = capped_segments
        total_duration = round(sum(s["end"] - s["start"] for s in active_segments), 3)

        print(
            f"[TalkingHead] 🎙️ A-Roll: {aroll_path.name} -> {len(active_segments)} kept jump-cut segment(s) "
            f"({total_duration:.2f}s @ {width}x{height} {render_fps}fps)"
        )

        # 3. Conform each kept A-roll segment with SegmentCache
        color_filter = get_color_filter(grade_type=grade_preset, lut_name=lut_name) if grade_preset or lut_name else ""
        conformed_segments: list[Path] = []
        seg_timeline_starts: list[float] = []
        seg_cursor = 0.0
        for idx, seg in enumerate(active_segments):
            seg_timeline_starts.append(round(seg_cursor, 3))
            seg_cursor += seg["end"] - seg["start"]
            seg_eff = str(seg.get("effect", "normal")).strip().casefold()
            seg_dest = work_dir / f"seg_{idx:03d}.mp4"
            key = segment_cache_key(
                "talking_head_aroll_seg",
                aroll_path,
                {
                    "start": seg["start"],
                    "end": seg["end"],
                    "zoom": seg["zoom"],
                    "effect": seg_eff,
                    "w": width,
                    "h": height,
                    "fps": render_fps,
                    "grade": grade_preset,
                    "lut": lut_name,
                    "preview": bool(preview),
                    "has_audio": src_has_audio,
                },
            )
            seg_cache.materialize(
                key,
                seg_dest,
                lambda target, _seg=seg, _eff=seg_eff: _conform_aroll_segment(
                    src_path=aroll_path,
                    dest_path=target,
                    start=_seg["start"],
                    end=_seg["end"],
                    zoom=_seg["zoom"],
                    width=width,
                    height=height,
                    fps=render_fps,
                    color_filter=color_filter,
                    src_has_audio=src_has_audio,
                    preview=bool(preview),
                    accel=accel,
                    effect=_eff,
                ),
            )
            conformed_segments.append(seg_dest)

        # Concatenate conformed A-roll spine
        concat_list = work_dir / "aroll_concat.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.resolve().as_posix()}'" for p in conformed_segments) + "\n",
            encoding="utf-8",
        )
        spine_mp4 = work_dir / "aroll_spine.mp4"
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(spine_mp4),
            ],
            label="talking_head_concat",
        )
        actual_spine_dur = float(probe_clip_duration(spine_mp4) or total_duration)
        total_duration = round(actual_spine_dur, 3)

        # Extract concatenated A-roll speech WAV for mastering + optional voice patches
        raw_voice_wav = work_dir / "aroll_voice.wav"
        _run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(spine_mp4),
                "-vn",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(raw_voice_wav),
            ],
            label="talking_head_extract_voice",
        )
        active_voice_wav = raw_voice_wav
        if voice_patches:
            active_voice_wav = _apply_voice_patches(
                voice_wav=raw_voice_wav,
                patched_wav=work_dir / "aroll_voice_patched.wav",
                voice_patches=voice_patches,
                total_duration=total_duration,
                work_dir=work_dir,
                default_voice_sample=voice_sample,
                tts_backend=tts_backend,
                custom_pronunciations=custom_pronunciations,
                cache_dir=cache_dir,
                use_cache=bool(use_segment_cache),
            )

        # 4. Prepare Whisper kinetic ASS captions in 9:16 safe zone
        ass_file: Path | None = None
        if captions_enabled:
            timeline_words = (
                remap_words_to_segments(raw_words, active_segments)
                if raw_words
                else _synthetic_words_from_segments(active_segments)
            )
            if timeline_words:
                scale = width / 1080.0
                ass_file = generate_talking_head_ass(
                    timeline_words,
                    work_dir / "talking_head_captions.ass",
                    play_res_x=width,
                    play_res_y=height,
                    words_per_chunk=int(cap_cfg.get("words_per_chunk", 4)),
                    font_size=max(24, int(round(int(cap_cfg.get("font_size", 64)) * scale))),
                    margin_v=max(120, int(round(int(cap_cfg.get("margin_v", 420)) * scale))),
                    margin_lr=max(32, int(round(int(cap_cfg.get("margin_lr", 84)) * scale))),
                    highlight_color=str(cap_cfg.get("highlight_color", "&H0000D7FF")),
                )

        # 5. Prepare Hyperframes hook (cue JSON export + optional auto-render + overlay discovery)
        hf_cfg = normalize_hyperframes_config(
            hyperframes,
            base_dir=proj_dir,
            output_file=out_path,
            footage_dir=footage_root,
        )
        hf_overlays: list[dict[str, Any]] = []
        hf_cues_exported: Path | None = None
        rendered_hf_ids: set[str] = set()
        if hf_cfg is not None:
            exported = export_hyperframes_cues(
                {
                    "name": project_name or title or out_path.stem,
                    "aspect": "9:16",
                    "footage_dir": str(footage_root),
                    "hyperframes": hf_cfg,
                    "_project_dir": str(proj_dir) if proj_dir else None,
                },
                cues_file=hf_cfg["cues_file"],
                overlays_dir=hf_cfg["overlays_dir"],
                timeline_duration=total_duration,
                width=1080,
                height=1920,
                fps=24 if preview else render_fps,
            )
            hf_cues_exported = exported["cues_file"]
            if hf_cfg.get("auto_render"):
                render_res = render_hyperframes_overlays(
                    hf_cues_exported,
                    hf_cfg["overlays_dir"],
                    cli_command=hf_cfg.get("cli_command"),
                )
                if render_res["status"] != "ok" and hf_cfg.get("cues"):
                    # Render crisp spring-animated transparent .mov overlays via Videofy's built-in engine
                    print("[Hyperframes] 🎬 Rendering spring-animated transparent motion-graphic overlays...")
                    render_cues_to_hyperframes_dir(
                        hf_cfg["cues"],
                        hf_cfg["overlays_dir"],
                        width=width,
                        height=height,
                        fps=render_fps,
                        overwrite=True,
                    )
            hf_overlays = discover_hyperframes_overlays(
                hf_cfg["overlays_dir"],
                cues=hf_cfg["cues"],
                fade_duration=hf_cfg["fade_duration"],
            )
            rendered_hf_ids = {item["id"] for item in hf_overlays}
            if hf_overlays:
                print(f"[Hyperframes] ✨ Compositing {len(hf_overlays)} rendered motion-graphic overlay(s)")

        # 6. Prepare B-roll & slide overlay clips
        overlay_inputs: list[dict[str, Any]] = []
        sfx_timeline_events: list[dict[str, Any]] = []

        # Per-segment editorial SFX accents (e.g. boom on B&W comedic cut, whoosh on snap-back)
        for seg_i, seg in enumerate(active_segments):
            if seg.get("sfx"):
                sfx_timeline_events.append(
                    {
                        "t": seg_timeline_starts[seg_i],
                        "kind": "explicit",
                        "file": str(seg["sfx"]),
                        "anchor": "arrive",
                        "gain_db": -14.0,
                    }
                )

        for idx, ins in enumerate(b_roll_inserts or []):
            if not isinstance(ins, Mapping) or not ins.get("file"):
                continue
            try:
                m_path = _resolve_media_path(ins["file"], footage_root, proj_dir)
            except FileNotFoundError as exc:
                print(f"[TalkingHead] ⚠️ Skipping missing B-roll insert: {exc}")
                continue
            at = max(0.0, float(ins.get("at", ins.get("start", 0.0))))
            dur = max(0.4, float(ins.get("duration", 3.2)))
            if at >= total_duration - 0.15:
                continue
            dur = min(dur, total_duration - at)
            clip_out = work_dir / f"broll_{idx:02d}.mp4"
            prepared_path, px, py = _prepare_broll_overlay_clip(
                media_path=m_path,
                dest_path=clip_out,
                duration=dur,
                mode=str(ins.get("mode", "fullscreen")),
                width=width,
                height=height,
                fps=render_fps,
                ken_burns=bool(ins.get("ken_burns", True)),
                color_filter=color_filter,
                preview=bool(preview),
            )
            overlay_inputs.append(
                {
                    "path": prepared_path,
                    "start": at,
                    "end": round(at + dur, 3),
                    "x": px,
                    "y": py,
                    "fade": min(0.15, dur * 0.2),
                    "is_still": False,
                    "scale_to_frame": False,
                }
            )
            if ins.get("sfx"):
                sfx_timeline_events.append(
                    {"t": at, "kind": "explicit", "file": str(ins["sfx"]), "anchor": "arrive", "gain_db": -16.0}
                )
            else:
                sfx_timeline_events.append(
                    {"t": at, "kind": "layout_reveal" if ins.get("mode") == "split_top" else "transition"}
                )

        # Add rendered Hyperframes alpha overlays (plus cascading SFX for notification stacks)
        scale = width / 1080.0
        cue_by_id = {str(c.get("id")): c for c in (hf_cfg.get("cues") or [])} if hf_cfg else {}
        for hf_ov in hf_overlays:
            if hf_ov["start"] >= total_duration - 0.1:
                continue
            ov_end = min(total_duration, float(hf_ov["end"]))
            overlay_inputs.append(
                {
                    "path": Path(hf_ov["path"]),
                    "start": float(hf_ov["start"]),
                    "end": round(ov_end, 3),
                    "x": int(round(float(hf_ov.get("x", 0)) * scale)) if isinstance(hf_ov.get("x", 0), (int, float)) else hf_ov["x"],
                    "y": int(round(float(hf_ov.get("y", 0)) * scale)) if isinstance(hf_ov.get("y", 0), (int, float)) else hf_ov["y"],
                    "fade": float(hf_ov.get("fade_duration", 0.15)),
                    "is_still": bool(hf_ov.get("is_still", False)),
                    "scale_to_frame": True,
                }
            )
            cue_meta = cue_by_id.get(str(hf_ov["id"]), {})
            cue_kind = str(cue_meta.get("kind", "")).casefold()
            if cue_kind in {"notification_stack", "checklist"}:
                n_items = max(1, len(cue_meta.get("items") or []))
                stagger = float(cue_meta.get("stagger", 0.55))
                lead_offset = 0.18 if cue_kind == "checklist" else 0.0
                for k in range(min(n_items, 5)):
                    pop_t = float(hf_ov["start"]) + lead_offset + k * stagger
                    if pop_t < ov_end - 0.2:
                        sfx_timeline_events.append(
                            {
                                "t": pop_t,
                                "kind": "explicit",
                                "file": "pop_bubble_ui.mp3",
                                "anchor": "arrive",
                                "gain_db": -14.0,
                            }
                        )
            elif cue_kind == "comparison":
                sfx_timeline_events.append(
                    {
                        "t": float(hf_ov["start"]),
                        "kind": "explicit",
                        "file": str(cue_meta.get("sfx") or "whoosh_fast.mp3"),
                        "anchor": "arrive",
                        "gain_db": -15.0,
                    }
                )
                if float(hf_ov["start"]) + 0.35 < ov_end - 0.2:
                    sfx_timeline_events.append(
                        {
                            "t": float(hf_ov["start"]) + 0.35,
                            "kind": "explicit",
                            "file": "pop_bubble_ui.mp3",
                            "anchor": "arrive",
                            "gain_db": -14.0,
                        }
                    )
            else:
                sfx_timeline_events.append(
                    {
                        "t": float(hf_ov["start"]),
                        "kind": "explicit",
                        "file": str(hf_ov.get("sfx") or "pop_bubble_ui.mp3"),
                        "anchor": "arrive",
                        "gain_db": -15.0,
                    }
                )

        # Built-in FFmpeg callouts (skipping any ID already rendered by Hyperframes)
        allow_builtin_fallback = True if hf_cfg is None else bool(hf_cfg.get("fallback_to_builtin", True))
        active_callouts = list(callouts or []) if allow_builtin_fallback else []
        callout_filters = _build_builtin_callout_filters(
            active_callouts,
            width=width,
            height=height,
            suppressed_ids=rendered_hf_ids,
        )
        for item in active_callouts:
            cid = str(item.get("id") or "").strip()
            if cid and cid in rendered_hf_ids:
                continue
            at = max(0.0, float(item.get("at", item.get("start", 0.0))))
            if at < total_duration - 0.2:
                sfx_timeline_events.append(
                    {
                        "t": at,
                        "kind": "explicit",
                        "file": str(item.get("sfx") or "pop_bubble_ui.mp3"),
                        "anchor": "arrive",
                        "gain_db": -16.0,
                    }
                )

        # 7. Render frame-accurate SFX cue track (if enabled and events exist)
        cue_wav: Path | None = None
        if sfx_cues and sfx_timeline_events:
            cues = build_automatic_shot_cues(
                sfx_timeline_events,
                resolve_sfx=lambda name: resolve_audio(name, is_sfx=True),
                min_spacing_s=0.60,
                level_offset_db=float(cue_volume) if cue_volume is not None else 0.0,
            )
            if cues:
                cue_res = render_sfx_cue_track(cues, total_duration, work_dir / "sfx_cues.wav")
                cue_wav = Path(cue_res["audio_file"])

        # 8. Resolve optional background music
        music_file = resolve_audio(music_track, is_sfx=False) if music_track else None
        mus_vol = float(music_volume) if music_volume is not None else 0.14

        # 9. Build final composite video + mastered -14 LUFS audio FFmpeg command
        cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error"]
        cmd.extend(["-i", str(spine_mp4)])  # input 0: A-roll spine video
        cmd.extend(["-i", str(active_voice_wav)])  # input 1: A-roll (or patched) speech

        next_idx = 2
        music_idx: int | None = None
        if music_file and music_file.is_file():
            cmd.extend(["-i", str(music_file)])
            music_idx = next_idx
            next_idx += 1

        cue_idx: int | None = None
        if cue_wav and cue_wav.is_file():
            cmd.extend(["-i", str(cue_wav)])
            cue_idx = next_idx
            next_idx += 1

        overlay_stream_indices: list[tuple[int, dict[str, Any]]] = []
        for ov in overlay_inputs:
            if ov["is_still"]:
                ov_dur = max(0.2, ov["end"] - ov["start"])
                cmd.extend(["-loop", "1", "-t", f"{ov_dur:.3f}", "-i", str(ov["path"])])
            else:
                cmd.extend(["-i", str(ov["path"])])
            overlay_stream_indices.append((next_idx, ov))
            next_idx += 1

        # Video filtergraph
        v_chains: list[str] = []
        cur_v = "[0:v]"
        for ov_i, (stream_idx, ov) in enumerate(overlay_stream_indices):
            ov_dur = max(0.1, ov["end"] - ov["start"])
            fade_d = min(float(ov["fade"]), ov_dur * 0.35)
            ov_steps = ["format=rgba"]
            if ov.get("scale_to_frame"):
                ov_steps.append(f"scale={width}:{height}:force_original_aspect_ratio=decrease")
            if fade_d > 0.01:
                ov_steps.append(f"fade=t=in:st=0:d={fade_d:.3f}:alpha=1")
                ov_steps.append(f"fade=t=out:st={max(0.0, ov_dur - fade_d):.3f}:d={fade_d:.3f}:alpha=1")
            ov_steps.append(f"setpts=PTS-STARTPTS+{ov['start']:.3f}/TB")
            ov_lbl = f"[ov{ov_i}]"
            next_v = f"[v{ov_i}]"
            v_chains.append(f"[{stream_idx}:v]{','.join(ov_steps)}{ov_lbl}")
            v_chains.append(
                f"{cur_v}{ov_lbl}overlay=x={ov['x']}:y={ov['y']}:eof_action=pass:"
                f"enable='between(t,{ov['start']:.3f},{ov['end']:.3f})'{next_v}"
            )
            cur_v = next_v

        post_steps: list[str] = []
        post_steps.extend(callout_filters)
        if ass_file and ass_file.is_file():
            ass_escaped = str(ass_file.resolve()).replace("\\", "/").replace(":", "\\:")
            post_steps.append(f"ass='{ass_escaped}'")

        # Subtle clean fade-in & tail fade-out
        fade_out_st = max(0.0, total_duration - 0.6)
        post_steps.append("fade=t=in:st=0:d=0.25")
        post_steps.append(f"fade=t=out:st={fade_out_st:.3f}:d=0.6")
        post_steps.append("format=yuv420p")

        v_chains.append(f"{cur_v}{','.join(post_steps)}[vout]")

        # Audio filtergraph (6-stage broadcast vocal chain + subtle ducked music + SFX -> -14 LUFS)
        a_chains: list[str] = []
        a_fade_st = max(0.0, total_duration - 1.2)
        if src_has_audio or voice_patches:
            a_chains.append(
                f"[1:a]{_AUDIO_CONFORM},{TALKING_HEAD_VOCAL_CHAIN},"
                f"atrim=0:{total_duration:.3f},asetpts=PTS-STARTPTS[vox]"
            )
        else:
            a_chains.append(f"[1:a]{_AUDIO_CONFORM},atrim=0:{total_duration:.3f},asetpts=PTS-STARTPTS[vox]")

        mix_streams = ["[vox]"]
        if music_idx is not None:
            a_chains.append(
                f"{_loop_audio_prefix(music_idx, total_duration)},"
                f"lowpass=f=6500,volume={mus_vol:.3f},"
                f"afade=t=in:st=0:d=0.6,afade=t=out:st={a_fade_st:.3f}:d=1.2[mus]"
            )
            mix_streams.append("[mus]")
        if cue_idx is not None:
            a_chains.append(f"[{cue_idx}:a]{_AUDIO_CONFORM},atrim=0:{total_duration:.3f}[sfx]")
            mix_streams.append("[sfx]")

        if len(mix_streams) == 1:
            a_chains.append("[vox]loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
        else:
            a_chains.append(
                f"{''.join(mix_streams)}amix=inputs={len(mix_streams)}:duration=first:normalize=0,"
                f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
            )

        filter_complex = ";".join([*v_chains, *a_chains])
        enc_args = preview_encoder_args() if preview else get_encoder_args(accel)
        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                *enc_args,
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-movflags",
                "+faststart",
                "-t",
                f"{total_duration:.3f}",
                str(out_path),
            ]
        )
        _run_ffmpeg(cmd, label="talking_head_master")

        qc_generated: Path | None = None
        if qc_file and not preview:
            qc_generated = generate_contact_sheet(out_path, qc_file, num_frames=12, aspect="9:16")

        return {
            "output_file": str(out_path),
            "duration": total_duration,
            "aspect": "9:16",
            "resolution": f"{width}x{height}",
            "fps": render_fps,
            "a_roll": str(aroll_path),
            "segments_count": len(active_segments),
            "b_roll_count": len([o for o in overlay_inputs if not o.get("scale_to_frame")]),
            "hyperframes_overlays_used": len(hf_overlays),
            "hyperframes_cues_file": str(hf_cues_exported) if hf_cues_exported else None,
            "subtitles_ass": str(ass_file) if ass_file else None,
            "qc_sheet": str(qc_generated) if qc_generated else None,
            "segment_cache": seg_cache.stats(),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
