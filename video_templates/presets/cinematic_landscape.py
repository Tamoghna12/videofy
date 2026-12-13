"""
cinematic_landscape.py - Preset: 16:9 Widescreen Film Emulation
Applies Kodak 2383 D65 print film emulation, slow Ken Burns push-in,
cinematic title cards, top/bottom black letterboxing, cloned voiceover,
and kinetic highlighted ASS typography with GPU acceleration.
"""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..core.conformer import (
    HDR_TRANSFER_FUNCTIONS,
    conform_clip,
    probe_clip_color_transfer,
    probe_clip_duration,
    resolve_shot_speed,
)
from ..core.footage_catalog import is_auto_window_shot, select_best_window
from ..core.scene_split import expand_shots_with_scenes
from ..core.grading import get_color_filter, get_adaptive_color_filter
from ..core.layout_compositor import (
    SPLIT_SCREEN_LAYOUTS,
    normalize_layout_config,
    render_layout_segment,
    render_split_screen_segment,
)
from ..core.story_planner import subdivide_scene_duration_to_beats
from ..core.beat_sync import detect_beats
from ..core.overlays import (
    build_diary_overlays,
    build_kinetic_callouts_overlay,
    build_progress_hud_overlay,
    build_timeline_overlays,
    normalize_shot_callouts,
)
from ..core.audio import (
    resolve_audio,
    build_audio_filter,
    build_layered_audio_filter,
    build_music_cues_from_shots,
    render_dynamic_music_timeline,
)
from ..core.audio_qc import audit_media_audio
from ..core.native_audio import build_native_audio_timeline, normalize_native_audio_config
from ..core.sfx_cues import build_automatic_shot_cues, render_sfx_cue_track
from ..core.accel import get_encoder_args
from ..core.qc import generate_contact_sheet
from ..core.render_cache import SegmentCache, preview_encoder_args, segment_cache_key
from ..core.voiceover import (
    generate_voiceover,
    generate_spaced_story_voiceover,
    synthesize_phrases_batch,
    build_timeline_voiceover,
    is_voiceover_available
)
from ..mcp_bridge import validate_deliverable
from ..integrations.cavalry import (
    build_cavalry_overlay_filter,
    discover_cavalry_cards,
    normalize_cavalry_config,
)
from ..integrations.drift import publish_finishing_package
from ..integrations.openreel import stage_openreel_roughcut


_CAMERA_CYCLE = ("push_in", "pan_right", "pull_out", "pan_left")
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
_TRANSITION_ALIASES = {
    "true": "fade",
    "1": "fade",
    "yes": "fade",
    "crossfade": "fade",
    "cross_dissolve": "fade",
    "fade": "fade",
    "bloom": "fadewhite",
    "dip_to_white": "fadewhite",
    "diptowhite": "fadewhite",
    "flash": "fadewhite",
    "dip_black": "fadeblack",
    "dip_to_black": "fadeblack",
    "diptoblack": "fadeblack",
    "fade_black": "fadeblack",
    "fadeblack": "fadeblack",
    "whip_left": "smoothleft",
    "whipleft": "smoothleft",
    "swish_left": "smoothleft",
    "whip_right": "smoothright",
    "whipright": "smoothright",
    "swish_right": "smoothright",
    "whip_up": "smoothup",
    "whipup": "smoothup",
    "whip_down": "smoothdown",
    "whipdown": "smoothdown",
    "zoom_in": "zoomin",
    "zoom_punch": "zoomin",
    "zoomin": "zoomin",
    "blur": "hblur",
    "blur_dissolve": "hblur",
    "hblur": "hblur",
}


def _resolve_camera_motion(requested: Any, step_index: int) -> str:
    """Resolve `camera_motion` ('auto' rotates through push_in/pan_right/pull_out/pan_left)."""
    val = str(requested or "auto").strip().casefold().replace("-", "_")
    if val in ("auto", "cycle", ""):
        return _CAMERA_CYCLE[step_index % len(_CAMERA_CYCLE)]
    return val


def _normalize_transition_spec(
    shot_trans: Any,
    trans_dur: float,
    cur_dur: float,
    timeline_durations: list[float],
    max_cur_ratio: float = 0.45,
) -> tuple[dict[str, Any] | None, float]:
    """Normalize a shot transition name/alias and safely clamp overlap duration."""
    if not shot_trans or not timeline_durations:
        return None, 0.0
    raw = str(shot_trans).strip().casefold().replace("-", "_")
    if raw in ("cut", "none", "false", "0", ""):
        return None, 0.0
    tt = _TRANSITION_ALIASES.get(raw, raw)
    prev_dur = timeline_durations[-1]
    clamped = min(float(trans_dur), max(0.05, float(cur_dur)) * max_cur_ratio, prev_dur * 0.45)
    return {"type": tt, "duration": round(clamped, 3)}, clamped


def date_label_from_filename(filename: str) -> str:
    """Extract a human-friendly date string like '22 Dec 2023' from '20231222_134627.mp4'."""
    match = re.search(r"(\d{4})(\d{2})(\d{2})", filename)
    if match:
        year, month, day = match.groups()
        months = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        m_idx = int(month)
        m_name = months[m_idx] if 1 <= m_idx <= 12 else month
        return f"{int(day)} {m_name} {year}"
    return ""


def assemble_timeline_with_transitions(
    segments: list[Path],
    transitions: list[dict[str, Any] | None],
    target_res: str,
    fps: int,
    raw_master: Path,
    tmp_dir: Path,
    accel: str = "auto",
    preview: bool = False,
) -> Path:
    """
    Concatenate conformed video segments using copy-mode concat demuxer for cut points,
    and FFmpeg xfade filtergraphs for shot transitions (fade, dissolve, fadewhite, etc.).
    """
    if not segments:
        raise ValueError("No video segments to assemble")

    # If zero transitions requested, perform ultra-fast stream copy concat
    if not transitions or not any(transitions):
        concat_txt = tmp_dir / "concat_list.txt"
        concat_txt.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in segments))
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            str(raw_master)
        ], check=True)
        return raw_master

    # Group contiguous segments into clusters:
    # A cluster with 1 segment is a cut; a cluster with >1 segments is an xfade chain.
    clusters: list[list[int]] = []
    current_cluster = [0]
    for i in range(1, len(segments)):
        trans = transitions[i] if i < len(transitions) else None
        if trans is not None:
            current_cluster.append(i)
        else:
            clusters.append(current_cluster)
            current_cluster = [i]
    if current_cluster:
        clusters.append(current_cluster)

    cluster_outputs: list[Path] = []
    for c_idx, cluster in enumerate(clusters):
        if len(cluster) == 1:
            cluster_outputs.append(segments[cluster[0]])
            continue

        c_out = tmp_dir / f"cluster_{c_idx:02d}.mp4"
        chain_segs = [segments[idx] for idx in cluster]
        chain_durs = [probe_clip_duration(p) for p in chain_segs]

        fg_parts = []
        cur_stream = "[0:v]"
        cur_dur = chain_durs[0]

        for step in range(1, len(cluster)):
            seg_idx = cluster[step]
            trans_spec = transitions[seg_idx] or {}
            trans_type = trans_spec.get("type", "fade")
            t_dur = float(trans_spec.get("duration", 0.6))
            next_seg_dur = chain_durs[step]

            offset = cur_dur - t_dur
            next_stream = f"[{step}:v]"
            out_stream = f"[v_{step:02d}]" if step < len(cluster) - 1 else "[vout]"

            fg_parts.append(
                f"{cur_stream}{next_stream}xfade=transition={trans_type}:duration={t_dur:.3f}:offset={offset:.3f}{out_stream}"
            )
            cur_stream = out_stream
            cur_dur = offset + next_seg_dur

        fg_filter = ";".join(fg_parts)
        cmd = ["ffmpeg", "-y", "-v", "error"]
        for p in chain_segs:
            cmd.extend(["-i", str(p)])

        enc_args = preview_encoder_args() if preview else get_encoder_args(preference=accel, crf=14, is_segment=True)
        cmd.extend(["-filter_complex", fg_filter, "-map", "[vout]"])
        cmd.extend(enc_args)
        cmd.append(str(c_out))
        subprocess.run(cmd, check=True)
        cluster_outputs.append(c_out)

    concat_txt = tmp_dir / "concat_list.txt"
    concat_txt.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in cluster_outputs))
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "concat", "-safe", "0",
        "-i", str(concat_txt),
        "-c", "copy",
        str(raw_master)
    ], check=True)
    return raw_master


def render(
    footage_dir,
    output_file,
    qc_file=None,
    title="CINEMATIC JOURNEY",
    subtitle="YORKSHIRE & THE ATLANTIC",
    outro_title="DISCOVER THE LANDSCAPE",
    outro_subtitle="Full 4K Widescreen Edition",
    handle="@landscape.cinematic",
    lut_name="Rec709 Kodak 2383 D65.cube",
    grade_preset="clean_landscape",
    music_track="experience_einaudi.mp3",
    sfx_track="ocean_waves_crashing.mp3",
    max_duration=60.0,
    video_clip_duration=5.5,
    accel="auto",
    beat_sync=False,
    smart_crop=False,
    voiceover_text=None,
    voiceover_speed=0.92,
    black_bars=False,
    shots=None,
    aspect="16:9",
    preview=False,
    preview_voiceover=False,
    cache_dir=None,
    use_segment_cache=True,
    **kwargs
):
    footage_dir = Path(footage_dir)
    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    
    tmp_dir = output_file.parent / f"_tmp_{output_file.stem}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    is_portrait = str(aspect).strip() in ["9:16", "portrait"]
    design_res = "1080x1920" if is_portrait else "1920x1080"
    target_res = ("540x960" if is_portrait else "960x540") if preview else design_res
    render_fps = 18 if preview else 24
    play_x = 1080 if is_portrait else 1920
    play_y = 1920 if is_portrait else 1080
    segment_cache = SegmentCache(cache_dir, enabled=use_segment_cache)

    if is_portrait:
        sub_margin_v = int(kwargs.get("sub_margin_v", 110 if black_bars else 140))
        sub_font_size = int(kwargs.get("sub_font_size", 38 if black_bars else 44))
        sub_margin_lr = int(kwargs.get("sub_margin_lr", 60))
    else:
        sub_margin_v = int(kwargs.get("sub_margin_v", 45 if black_bars else 70))
        sub_font_size = int(kwargs.get("sub_font_size", 32 if black_bars else 36))
        sub_margin_lr = int(kwargs.get("sub_margin_lr", 120))

    ref_sample = kwargs.get("reference_audio") or kwargs.get("voice_sample") or kwargs.get("voice_profile")
    vox_speed = voiceover_speed if voiceover_speed != 1.15 else 0.92
    vox_dir = tmp_dir / "voiceover"
    vox_data = None

    # Resolve audio & optional beat transients for musical synchronization
    music_file = resolve_audio(music_track) or resolve_audio("experience_einaudi.mp3")
    waves_file = resolve_audio(sfx_track, is_sfx=True) or resolve_audio("ocean_waves_crashing.mp3", is_sfx=True)

    detected_beats = []
    if beat_sync and music_file:
        print("🎵 Analyzing audio rhythm and downbeats for widescreen cinematic cuts...")
        beat_info = detect_beats(music_file, duration=max_duration)
        detected_beats = beat_info.get("beats", [])
        print(f"   Detected {len(detected_beats)} beat transients (Estimated {beat_info.get('tempo_estimate_bpm')} BPM)")

    if shots:
        shots = expand_shots_with_scenes(
            shots,
            footage_dir,
            default_scene_split=kwargs.get("scene_split"),
            default_silence_trim=kwargs.get("silence_trim"),
            default_clip_duration=video_clip_duration,
            cache_dir=cache_dir,
        )

    # Pre-synthesize per-shot voiceovers so visual cuts are 100% audio-synchronized
    has_shot_voiceovers = shots and any(isinstance(s, dict) and s.get("voiceover") for s in shots)
    phrase_data = None
    shot_to_phrase_map = {}

    if has_shot_voiceovers and (not preview or preview_voiceover) and is_voiceover_available():
        vox_dir.mkdir(parents=True, exist_ok=True)
        phrases_to_synth = []
        for s_idx, s in enumerate(shots):
            vox_str = s.get("voiceover") if isinstance(s, dict) else None
            if vox_str and vox_str.strip():
                shot_to_phrase_map[s_idx] = len(phrases_to_synth)
                phrases_to_synth.append(vox_str.strip())

        if phrases_to_synth:
            print(f"\n[Voiceover] Pre-synthesizing {len(phrases_to_synth)} shot voiceovers for 100% audio-visual sync...")
            phrase_data = synthesize_phrases_batch(
                phrases=phrases_to_synth,
                output_dir=vox_dir,
                reference_audio=ref_sample,
                speed=vox_speed,
                tts_backend=kwargs.get("tts_backend", "auto"),
                custom_pronunciations=kwargs.get("pronunciations") or kwargs.get("custom_pronunciations"),
                cache_dir=cache_dir,
                use_cache=use_segment_cache,
            )


    color_vf = get_color_filter(grade_type=grade_preset, lut_name=lut_name)
    adaptive_color = bool(kwargs.get("adaptive_color", True))
    default_vignette = float(kwargs.get("vignette") or 0.0)
    default_film_grain = float(kwargs.get("film_grain") or 0.0)
    default_border_style = str(kwargs.get("border_style") or "matte").strip().casefold()
    default_camera_motion = kwargs.get("camera_motion", "auto")
    default_optical_flow = bool(kwargs.get("optical_flow", True))
    default_motion_blur = bool(kwargs.get("motion_blur", True))
    default_hdr_tonemap = str(kwargs.get("hdr_tonemap", "auto"))
    music_file = resolve_audio(music_track) or resolve_audio("kmacleod_vadodara.mp3") or resolve_audio("experience_einaudi.mp3")
    detected_beats: list[float] = []
    if music_file and shots and any(
        isinstance(s, dict) and (s.get("clips") or s.get("layout") or s.get("cards") or s.get("photos"))
        for s in shots
    ):
        try:
            beat_info = detect_beats(music_file, duration=max(120.0, float(max_duration or 120.0)))
            detected_beats = beat_info.get("beats", [])
        except Exception:
            detected_beats = []

    timeline_segments = []
    timeline_transitions = []
    timeline_durations = []
    segment_provenance: list[dict[str, Any]] = []
    scene_next_trans_durs = []
    native_rows = []
    shot_tags = []
    shot_captions = []
    shot_voiceover_starts = []
    drift_shot_rows = []
    sfx_events = []
    shot_music_rows: list[dict[str, Any]] = []
    curr_total = 0.0

    def _record_shot_music(shot_obj: Any, t_start: float, t_dur: float) -> None:
        if not isinstance(shot_obj, dict):
            shot_music_rows.append({"start": t_start, "duration": t_dur})
            return
        shot_music_rows.append({
            "start": t_start,
            "duration": t_dur,
            "music": shot_obj.get("music"),
            "music_speed": shot_obj.get("music_speed"),
            "music_volume": shot_obj.get("music_volume"),
            "music_mood": shot_obj.get("music_mood"),
            "music_offset": shot_obj.get("music_offset"),
            "music_crossfade": shot_obj.get("music_crossfade", 1.8),
        })

    def _resolve_media(fn_val):
        p = footage_dir / fn_val if not Path(str(fn_val)).is_absolute() else Path(str(fn_val))
        if p.is_file():
            return p
        matches = list(footage_dir.glob(f"**/{p.name}"))
        return matches[0] if matches else None

    callout_events: list[dict] = []

    def _record_shot_callouts(shot_obj, s_start: float, s_dur: float) -> None:
        if not isinstance(shot_obj, dict):
            return
        for c_item in normalize_shot_callouts(shot_obj):
            c_t0 = s_start + float(c_item["start_offset"])
            max_dur = max(0.8, (s_start + s_dur - 0.25) - c_t0)
            c_dur = min(float(c_item["duration"]), max_dur)
            if c_dur >= 0.8:
                callout_events.append({
                    **c_item,
                    "start": round(c_t0, 3),
                    "duration": round(c_dur, 3),
                })

    if shots:
        # Use curated shot sequence with audio-driven visual pacing
        for i, shot in enumerate(shots):
            lead = float(shot.get("voiceover_lead", 0.4)) if isinstance(shot, dict) else 0.4
            tail = float(shot.get("voiceover_tail", 0.8)) if isinstance(shot, dict) else 0.8
            shot_trans = shot.get("transition") if isinstance(shot, dict) else None
            trans_dur = float(shot.get("transition_duration", 0.5)) if isinstance(shot, dict) else 0.5

            # Branch A: Multi-Clip B-Roll Scene Block (`clips: [...]`, excluding declarative `layout:` blocks)
            if isinstance(shot, dict) and shot.get("layout") is None and isinstance(shot.get("clips"), list) and shot.get("clips"):
                sub_clips = shot["clips"]
                cap = shot.get("caption", f"Scene {i+1:02d}")
                vox = shot.get("voiceover") or shot.get("narration")
                user_dur = 0.0
                for sub in sub_clips:
                    if isinstance(sub, dict):
                        _, _, s_spd = resolve_shot_speed(sub)
                        s_def = float(sub.get("duration", 3.0))
                        if is_auto_window_shot(sub):
                            user_dur += s_def
                        else:
                            s_st = float(sub.get("start", 0.0))
                            s_et = float(sub.get("end", s_st + s_def * s_spd))
                            user_dur += max(0.5, (s_et - s_st) / s_spd)
                    else:
                        user_dur += 3.0

                trans_spec, clamped_tdur = _normalize_transition_spec(
                    shot_trans, trans_dur, user_dur, timeline_durations, max_cur_ratio=0.35
                )
                if scene_next_trans_durs:
                    scene_next_trans_durs[-1] = clamped_tdur

                shot_start = max(0.0, curr_total - clamped_tdur) if trans_spec else curr_total
                if i in shot_to_phrase_map and phrase_data:
                    p_item = phrase_data[shot_to_phrase_map[i]]
                    needed_dur = p_item["duration"] + lead + tail
                    if shot_to_phrase_map[i] == len(phrase_data) - 1:
                        needed_dur += 3.5
                    scene_dur = max(user_dur, needed_dur)
                    vox_t_start = shot_start + lead
                    shot_voiceover_starts.append(vox_t_start)
                else:
                    scene_dur = user_dur
                    vox_t_start = None

                sub_durs = subdivide_scene_duration_to_beats(
                    scene_dur, sub_clips, beat_times=detected_beats, scene_start_time=shot_start
                )
                sub_cursor = shot_start
                if trans_spec and shot_start > 0.25:
                    sfx_events.append({
                        "t": shot_start + trans_spec["duration"] * 0.5,
                        "kind": "transition",
                        "transition": trans_spec["type"],
                        "label": cap,
                    })
                if shot.get("sfx"):
                    sfx_events.append({
                        "t": shot_start + float(shot.get("sfx_offset", 0.0)),
                        "kind": "explicit",
                        "file": shot["sfx"],
                        "anchor": shot.get("sfx_anchor", "start"),
                        "gain_db": float(shot.get("sfx_db", -8.0)),
                        "label": cap,
                    })
                for sub_idx, (sub, sub_dur) in enumerate(zip(sub_clips, sub_durs)):
                    sub_dict = sub if isinstance(sub, dict) else {"file": str(sub), "auto_window": True}
                    s_fn = sub_dict.get("file") or sub_dict.get("filename") or sub_dict.get("path")
                    s_path = _resolve_media(s_fn)
                    if not s_path:
                        continue
                    s_base_spd, s_ramp, s_spd = resolve_shot_speed(sub_dict)
                    s_src_dur = probe_clip_duration(s_path)
                    s_span = sub_dur * s_spd
                    max_s_start = max(0.0, s_src_dur - max(1.0, s_span))
                    if is_auto_window_shot(sub_dict):
                        win = select_best_window(s_path, target_duration=s_span, cache_dir=cache_dir, clip_duration=s_src_dur)
                        s_st = max(0.0, min(win.start, max_s_start))
                    else:
                        s_st = max(0.0, min(float(sub_dict.get("start", 0.0)), max_s_start))
                    s_et = min(s_src_dur, s_st + s_span) if s_src_dur > 0 else (s_st + s_span)

                    s_lut = sub_dict.get("lut", shot.get("lut", lut_name))
                    s_grade = sub_dict.get("grade", shot.get("grade", grade_preset))
                    s_vig = float(sub_dict.get("vignette", shot.get("vignette", default_vignette)))
                    s_grain = float(sub_dict.get("film_grain", shot.get("film_grain", default_film_grain)))
                    s_color_vf = get_adaptive_color_filter(
                        grade_type=s_grade, lut_name=s_lut, media_path=s_path,
                        start=s_st, end=s_et, adaptive=adaptive_color,
                        vignette=s_vig, film_grain=s_grain,
                    )
                    s_is_img = Path(s_path).suffix.lower() in _IMAGE_EXTS
                    s_default_zoom = 0.042 if s_is_img else 0.015
                    s_zoom = float(sub_dict.get("zoom_rate", shot.get("zoom_rate", s_default_zoom)))
                    s_motion = _resolve_camera_motion(
                        sub_dict.get("camera_motion", shot.get("camera_motion", default_camera_motion)),
                        len(timeline_segments),
                    )
                    s_smart_crop = bool(sub_dict.get("smart_crop", shot.get("smart_crop", smart_crop)))
                    s_opt_flow = bool(sub_dict.get("optical_flow", shot.get("optical_flow", default_optical_flow)))
                    s_mblur = bool(sub_dict.get("motion_blur", shot.get("motion_blur", default_motion_blur)))
                    s_hdr = str(sub_dict.get("hdr_tonemap", shot.get("hdr_tonemap", default_hdr_tonemap)))
                    seg_out = tmp_dir / f"seg_{i:02d}_sub_{sub_idx:02d}.mp4"
                    c_settings = {
                        "start": round(s_st, 4),
                        "end": round(s_et, 4),
                        "target_res": target_res,
                        "fps": render_fps,
                        "color_filter": s_color_vf,
                        "zoom_rate": round(s_zoom, 4),
                        "camera_motion": s_motion,
                        "smart_crop": s_smart_crop,
                        "optical_flow": s_opt_flow,
                        "motion_blur": s_mblur,
                        "preview": preview,
                    }
                    if s_hdr.strip().casefold() != "auto" or probe_clip_color_transfer(s_path) in HDR_TRANSFER_FUNCTIONS:
                        c_settings["hdr_tonemap"] = s_hdr
                    if abs(s_base_spd - 1.0) > 1e-4:
                        c_settings["speed"] = round(s_base_spd, 4)
                    if s_ramp is not None:
                        c_settings["speed_ramp"] = s_ramp
                    c_key = segment_cache_key("cinematic-subshot", s_path, c_settings)

                    def _render_sub(
                        dest, p=s_path, st_v=s_st, et_v=s_et, cf=s_color_vf,
                        zm=s_zoom, sp=s_base_spd, rp=s_ramp, mot=s_motion,
                        sc=s_smart_crop, ofl=s_opt_flow, mb=s_mblur, htm=s_hdr,
                    ):
                        conform_clip(
                            p, start=st_v, end=et_v, out_path=dest, target_res=target_res,
                            fps=render_fps, color_filter=cf, zoom_rate=zm, accel=accel,
                            smart_crop=sc, preview=preview, speed=sp, speed_ramp=rp,
                            camera_motion=mot, optical_flow=ofl, motion_blur=mb,
                            hdr_tonemap=htm,
                        )
                    segment_cache.materialize(c_key, seg_out, _render_sub)
                    actual_sub_dur = probe_clip_duration(seg_out)
                    # Two-Tier Cut Grammar: Scene transition on sub-clip 0; hard cuts (None) inside scene!
                    timeline_segments.append(seg_out)
                    timeline_transitions.append(trans_spec if sub_idx == 0 else None)
                    timeline_durations.append(actual_sub_dur)
                    segment_provenance.append({
                        "shot_index": i,
                        "sub_index": sub_idx,
                        "caption": cap,
                        "place": shot.get("place", ""),
                        "source": {
                            "path": str(Path(s_path).resolve()),
                            "start": round(s_st, 3),
                            "end": round(s_et, 3),
                            "speed": round(s_spd, 4),
                        },
                    })
                    native_rows.append({
                        "source": s_path,
                        "src_start": s_st,
                        "src_end": s_et,
                        "source_duration": s_src_dur,
                        "timeline_start": sub_cursor,
                        "duration": actual_sub_dur,
                        "speed": s_spd,
                        "volume": float(sub_dict.get("native_volume", shot.get("native_volume", 1.0))),
                        "enabled": sub_dict.get("native_audio", shot.get("native_audio", True)) is not False,
                    })
                    if Path(s_path).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and sub_cursor > 0.25:
                        sfx_events.append({
                            "t": sub_cursor,
                            "kind": "still_cut",
                            "sfx": sub_dict.get("sfx"),
                            "label": f"{cap} #{sub_idx + 1}",
                        })
                    elif sub_dict.get("sfx"):
                        sfx_events.append({
                            "t": sub_cursor + float(sub_dict.get("sfx_offset", 0.0)),
                            "kind": "explicit",
                            "file": sub_dict["sfx"],
                            "anchor": sub_dict.get("sfx_anchor", "start"),
                            "gain_db": float(sub_dict.get("sfx_db", -9.0)),
                            "label": f"{cap} #{sub_idx + 1}",
                        })
                    sub_cursor += actual_sub_dur

                actual_scene_dur = max(0.5, sub_cursor - shot_start)
                # Unified caption & tag for the entire multi-clip scene
                shot_captions.append((actual_scene_dur, cap))
                scene_next_trans_durs.append(0.0)
                shot_tags.append((shot_start, actual_scene_dur, shot.get("place") or cap, shot.get("date") or ""))
                drift_shot_rows.append({
                    "index": len(drift_shot_rows),
                    "timeline_start": round(shot_start, 3),
                    "duration": round(actual_scene_dur, 3),
                    "caption": cap,
                    "voiceover": vox,
                    "voiceover_start": round(vox_t_start, 3) if vox_t_start is not None else None,
                    "voiceover_end": (
                        round(vox_t_start + phrase_data[shot_to_phrase_map[i]]["duration"], 3)
                        if vox_t_start is not None and phrase_data else None
                    ),
                    "source": {"path": "multi_clip_scene", "start": 0.0, "end": round(actual_scene_dur, 3)},
                })
                _record_shot_music(shot, shot_start, actual_scene_dur)
                _record_shot_callouts(shot, shot_start, actual_scene_dur)
                curr_total = shot_start + actual_scene_dur
                continue

            # Branch B: Declarative Layout & Staggered Collage Scene Block (`layout:` / `cards:`)
            if isinstance(shot, dict) and (shot.get("layout") is not None or shot.get("cards") or shot.get("photos")):
                layout_cfg = normalize_layout_config(shot)
                card_paths = [p for f in (layout_cfg["files"] if layout_cfg else []) if (p := _resolve_media(f))]
                if not card_paths:
                    print(f"⚠️ Warning: layout cards not found for shot #{i+1}, skipping...")
                    continue
                cap = shot.get("caption", f"Scene {i+1:02d}")
                vox = shot.get("voiceover") or shot.get("narration")
                s_st = float(shot.get("start", 0.0))
                s_et = float(shot.get("end", s_st + float(shot.get("duration", video_clip_duration))))
                user_dur = max(1.0, s_et - s_st)

                trans_spec, clamped_tdur = _normalize_transition_spec(
                    shot_trans, trans_dur, user_dur, timeline_durations, max_cur_ratio=0.45
                )
                if scene_next_trans_durs:
                    scene_next_trans_durs[-1] = clamped_tdur

                shot_start = max(0.0, curr_total - clamped_tdur) if trans_spec else curr_total
                if i in shot_to_phrase_map and phrase_data:
                    p_item = phrase_data[shot_to_phrase_map[i]]
                    needed_dur = p_item["duration"] + lead + tail
                    if shot_to_phrase_map[i] == len(phrase_data) - 1:
                        needed_dur += 3.5
                    dur = max(user_dur, needed_dur)
                    vox_t_start = shot_start + lead
                    shot_voiceover_starts.append(vox_t_start)
                else:
                    dur = user_dur
                    vox_t_start = None

                shot_lut = shot.get("lut", lut_name)
                shot_grade = shot.get("grade", grade_preset)
                shot_vig = float(shot.get("vignette", default_vignette))
                shot_grain = float(shot.get("film_grain", default_film_grain))
                shot_bstyle = str(
                    shot.get("border_style", (layout_cfg.get("border_style") if layout_cfg else None) or default_border_style)
                ).strip().casefold()
                shot_color_vf = get_adaptive_color_filter(
                    grade_type=shot_grade, lut_name=shot_lut, media_path=card_paths[0],
                    adaptive=adaptive_color, vignette=shot_vig, film_grain=shot_grain,
                )
                rel_beats = [b - shot_start for b in detected_beats if shot_start <= b <= shot_start + dur]
                w_px, h_px = [int(x) for x in target_res.split("x")]
                seg_out = tmp_dir / f"seg_{i:02d}_layout.mp4"
                is_split = layout_cfg["style"] in SPLIT_SCREEN_LAYOUTS
                if is_split:
                    resolved_split_specs = []
                    for sp in (layout_cfg.get("clips_spec") or [])[:2]:
                        p_res = _resolve_media(sp["file"])
                        if p_res:
                            resolved_split_specs.append({**sp, "path": str(p_res)})
                    if len(resolved_split_specs) < 2:
                        print(f"⚠️ Warning: split-screen requires 2 resolved clips for shot #{i+1}, skipping...")
                        continue
                    split_orient = "vertical" if (layout_cfg["style"] == "split_vertical" or is_portrait) else "horizontal"
                    c_key = segment_cache_key(
                        "cinematic-split-v1",
                        Path(resolved_split_specs[0]["path"]),
                        {
                            "clips": [
                                {
                                    "name": Path(sp["path"]).name,
                                    "start": round(sp.get("start", 0.0), 3),
                                    "speed": round(sp.get("speed", 1.0), 3),
                                    "label": sp.get("label", ""),
                                }
                                for sp in resolved_split_specs
                            ],
                            "orientation": split_orient,
                            "duration": round(dur, 3),
                            "target_res": target_res,
                            "fps": render_fps,
                            "color_filter": shot_color_vf,
                            "stagger": round(layout_cfg.get("stagger", 0.0), 3),
                            "divider_px": layout_cfg.get("divider_px", 6),
                            "preview": preview,
                        },
                    )

                    def _render_layout(
                        dest, specs=resolved_split_specs, orient=split_orient, d_val=dur,
                        w_v=w_px, h_v=h_px, cf=shot_color_vf, l_cfg=layout_cfg,
                    ):
                        render_split_screen_segment(
                            specs, dest, orientation=orient, duration=d_val,
                            width=w_v, height=h_v, fps=render_fps, grade_filter=cf,
                            accel=accel, crf=28 if preview else 14,
                            divider_px=l_cfg.get("divider_px", 6),
                            stagger=l_cfg.get("stagger", 0.0),
                        )
                else:
                    c_key = segment_cache_key(
                        "cinematic-layout-v2",
                        card_paths[0],
                        {
                            "cards": [str(p.name) for p in card_paths],
                            "style": layout_cfg["style"],
                            "border_style": shot_bstyle,
                            "duration": round(dur, 3),
                            "target_res": target_res,
                            "fps": render_fps,
                            "color_filter": shot_color_vf,
                            "zoom_rate": round(layout_cfg["zoom_rate"], 4),
                            "preview": preview,
                        },
                    )

                    def _render_layout(
                        dest, c_paths=card_paths, l_cfg=layout_cfg, d_val=dur,
                        w_v=w_px, h_v=h_px, cf=shot_color_vf, rb=rel_beats, bs=shot_bstyle,
                    ):
                        render_layout_segment(
                            c_paths, dest, style=l_cfg["style"], duration=d_val,
                            width=w_v, height=h_v, fps=render_fps, grade_filter=cf,
                            beat_offsets=rb, stagger_beats=l_cfg["stagger_beats"],
                            stagger_interval=l_cfg["stagger_interval"], zoom_rate=l_cfg["zoom_rate"],
                            accel=accel, crf=28 if preview else 14, border_style=bs,
                        )
                segment_cache.materialize(c_key, seg_out, _render_layout)
                timeline_segments.append(seg_out)
                timeline_transitions.append(trans_spec)
                timeline_durations.append(dur)
                segment_provenance.append({
                    "shot_index": i,
                    "sub_index": None,
                    "caption": cap,
                    "place": shot.get("place", ""),
                    "layout": layout_cfg["style"],
                    "source": None,
                })
                if trans_spec and shot_start > 0.25:
                    sfx_events.append({
                        "t": shot_start + trans_spec["duration"] * 0.5,
                        "kind": "transition",
                        "transition": trans_spec["type"],
                        "label": cap,
                    })
                sfx_events.append({
                    "t": shot_start,
                    "kind": "layout_reveal",
                    "sfx": shot.get("sfx") if isinstance(shot, dict) else None,
                    "label": cap,
                })
                shot_captions.append((dur, cap))
                scene_next_trans_durs.append(0.0)
                shot_tags.append((shot_start, dur, shot.get("place") or cap, shot.get("date") or date_label_from_filename(card_paths[0].name)))
                drift_shot_rows.append({
                    "index": len(drift_shot_rows),
                    "timeline_start": round(shot_start, 3),
                    "duration": round(dur, 3),
                    "caption": cap,
                    "voiceover": vox,
                    "voiceover_start": round(vox_t_start, 3) if vox_t_start is not None else None,
                    "voiceover_end": (
                        round(vox_t_start + phrase_data[shot_to_phrase_map[i]]["duration"], 3)
                        if vox_t_start is not None and phrase_data else None
                    ),
                    "source": {"path": str(card_paths[0].resolve()), "start": 0.0, "end": round(dur, 3)},
                })
                _record_shot_music(shot, shot_start, dur)
                _record_shot_callouts(shot, shot_start, dur)
                curr_total = shot_start + dur
                continue

            # Branch C: Single-Clip Shot (`file:`)
            auto_win = is_auto_window_shot(shot)
            base_speed, shot_ramp, shot_speed = resolve_shot_speed(shot)
            if isinstance(shot, dict):
                fn = shot.get("file") or shot.get("filename") or shot.get("path")
                default_dur = float(shot.get("duration", video_clip_duration))
                if auto_win:
                    st = 0.0
                    et = default_dur * shot_speed
                else:
                    st = float(shot.get("start", 0.0))
                    et = float(shot.get("end", st + default_dur * shot_speed))
                cap = shot.get("caption", f"Scene {i+1:02d}")
                vox = shot.get("voiceover") or shot.get("narration")
            elif len(shot) >= 4:
                fn, st, et, cap = shot[:4]
                vox = None
            else:
                fn, st, et = shot[:3]
                cap = f"Scene {i+1:02d}"
                vox = None
            
            src_path = _resolve_media(fn)
            if not src_path:
                print(f"⚠️ Warning: shot file not found {fn}, skipping...")
                continue
            
            user_dur = max(0.1, (et - st) / shot_speed)

            # Transition handling (shot i transitions from shot i-1)
            trans_spec, clamped_tdur = _normalize_transition_spec(
                shot_trans, trans_dur, user_dur, timeline_durations, max_cur_ratio=0.45
            )
            if scene_next_trans_durs:
                scene_next_trans_durs[-1] = clamped_tdur

            shot_start = max(0.0, curr_total - clamped_tdur) if trans_spec else curr_total

            if i in shot_to_phrase_map and phrase_data:
                p_item = phrase_data[shot_to_phrase_map[i]]
                vox_dur = p_item["duration"]
                needed_dur = vox_dur + lead + tail
                if shot_to_phrase_map[i] == len(phrase_data) - 1:
                    needed_dur += 3.5
                dur = max(user_dur, needed_dur)
                vox_t_start = shot_start + lead
                shot_voiceover_starts.append(vox_t_start)
            else:
                dur = user_dur

            # Validate against source video file duration (or auto-select optimal window)
            src_dur = probe_clip_duration(src_path)
            src_span = dur * shot_speed
            if auto_win:
                win = select_best_window(
                    src_path,
                    target_duration=src_span,
                    cache_dir=cache_dir,
                    clip_duration=src_dur,
                )
                st = win.start
                if not (i in shot_to_phrase_map and phrase_data):
                    et = win.end
                    dur = max(0.1, (et - st) / shot_speed)
                else:
                    st = max(0.0, min(st, max(0.0, src_dur - 1.0)))
                    et = st + src_span
            elif not (i in shot_to_phrase_map and phrase_data):
                # Standard shot without voiceover: clamp to available source footage
                if st + src_span > src_dur:
                    st = max(0.0, src_dur - src_span)
                    et = min(src_dur, st + src_span)
                    dur = max(0.1, (et - st) / shot_speed)
                else:
                    et = st + src_span
            else:
                # Shot has voiceover: preserve full needed duration (conformer holds frame if needed)
                st = max(0.0, min(st, max(0.0, src_dur - 1.0)))
                et = st + src_span

            # Two-Stage Adaptive Color Grade + Filmic Texture Finish
            shot_lut = shot.get("lut", lut_name) if isinstance(shot, dict) else lut_name
            shot_grade = shot.get("grade", grade_preset) if isinstance(shot, dict) else grade_preset
            shot_vig = float(shot.get("vignette", default_vignette)) if isinstance(shot, dict) else default_vignette
            shot_grain = float(shot.get("film_grain", default_film_grain)) if isinstance(shot, dict) else default_film_grain
            shot_color_vf = get_adaptive_color_filter(
                grade_type=shot_grade,
                lut_name=shot_lut,
                media_path=src_path,
                start=st,
                end=et,
                adaptive=adaptive_color,
                vignette=shot_vig,
                film_grain=shot_grain,
            )

            seg_out = tmp_dir / f"seg_{i:02d}.mp4"
            c_is_img = Path(src_path).suffix.lower() in _IMAGE_EXTS
            default_zoom = 0.042 if c_is_img else 0.015
            shot_zoom = float(shot.get("zoom_rate", default_zoom)) if isinstance(shot, dict) else default_zoom
            shot_motion = _resolve_camera_motion(
                shot.get("camera_motion", default_camera_motion) if isinstance(shot, dict) else default_camera_motion,
                len(timeline_segments),
            )
            shot_sc = bool(shot.get("smart_crop", smart_crop)) if isinstance(shot, dict) else smart_crop
            shot_of = bool(shot.get("optical_flow", default_optical_flow)) if isinstance(shot, dict) else default_optical_flow
            shot_mb = bool(shot.get("motion_blur", default_motion_blur)) if isinstance(shot, dict) else default_motion_blur
            shot_hdr = str(shot.get("hdr_tonemap", default_hdr_tonemap)) if isinstance(shot, dict) else default_hdr_tonemap
            cache_settings = {
                "start": round(st, 4),
                "end": round(et, 4),
                "target_res": target_res,
                "fps": render_fps,
                "color_filter": shot_color_vf,
                "zoom_rate": round(shot_zoom, 4),
                "camera_motion": shot_motion,
                "smart_crop": shot_sc,
                "optical_flow": shot_of,
                "motion_blur": shot_mb,
                "preview": preview,
            }
            if shot_hdr.strip().casefold() != "auto" or probe_clip_color_transfer(src_path) in HDR_TRANSFER_FUNCTIONS:
                cache_settings["hdr_tonemap"] = shot_hdr
            if abs(base_speed - 1.0) > 1e-4:
                cache_settings["speed"] = round(base_speed, 4)
            if shot_ramp is not None:
                cache_settings["speed_ramp"] = shot_ramp
            cache_key = segment_cache_key(
                "cinematic-shot",
                src_path,
                cache_settings,
            )

            def render_segment(
                destination,
                s_speed=base_speed,
                s_ramp=shot_ramp,
                s_zoom=shot_zoom,
                s_mot=shot_motion,
                s_sc=shot_sc,
                s_of=shot_of,
                s_mb=shot_mb,
                s_hdr=shot_hdr,
            ):
                conform_clip(
                    src_path,
                    start=st,
                    end=et,
                    out_path=destination,
                    target_res=target_res,
                    fps=render_fps,
                    color_filter=shot_color_vf,
                    zoom_rate=s_zoom,
                    accel=accel,
                    smart_crop=s_sc,
                    preview=preview,
                    speed=s_speed,
                    speed_ramp=s_ramp,
                    camera_motion=s_mot,
                    optical_flow=s_of,
                    motion_blur=s_mb,
                    hdr_tonemap=s_hdr,
                )
            segment_cache.materialize(cache_key, seg_out, render_segment)
            timeline_segments.append(seg_out)
            timeline_transitions.append(trans_spec)
            timeline_durations.append(dur)
            segment_provenance.append({
                "shot_index": i,
                "sub_index": None,
                "caption": cap,
                "place": shot.get("place", "") if isinstance(shot, dict) else "",
                "source": {
                    "path": str(Path(src_path).resolve()),
                    "start": round(st, 3),
                    "end": round(et, 3),
                    "speed": round(shot_speed, 4),
                },
            })
            shot_captions.append((dur, cap))
            scene_next_trans_durs.append(0.0)
            shot_dict = shot if isinstance(shot, dict) else {}
            if trans_spec and shot_start > 0.25:
                sfx_events.append({
                    "t": shot_start + trans_spec["duration"] * 0.5,
                    "kind": "transition",
                    "transition": trans_spec["type"],
                    "label": cap,
                })
            elif src_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and shot_start > 0.25:
                sfx_events.append({
                    "t": shot_start,
                    "kind": "still_cut",
                    "sfx": shot_dict.get("sfx"),
                    "label": cap,
                })
            if shot_dict.get("sfx") and not (src_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and shot_start > 0.25):
                sfx_events.append({
                    "t": shot_start + float(shot_dict.get("sfx_offset", 0.0)),
                    "kind": "explicit",
                    "file": shot_dict["sfx"],
                    "anchor": shot_dict.get("sfx_anchor", "start"),
                    "gain_db": float(shot_dict.get("sfx_db", -8.0)),
                    "label": cap,
                })
            native_rows.append({
                "source": src_path,
                "src_start": st,
                "src_end": et,
                "source_duration": src_dur,
                "timeline_start": shot_start,
                "duration": dur,
                "speed": shot_speed,
                "volume": float(shot_dict.get("native_volume", 1.0)),
                "enabled": shot_dict.get("native_audio", True) is not False,
            })
            shot_tags.append((
                shot_start,
                dur,
                shot_dict.get("place") or cap,
                shot_dict.get("date") or date_label_from_filename(src_path.name),
            ))
            drift_shot_rows.append({
                "index": len(drift_shot_rows),
                "timeline_start": round(shot_start, 3),
                "duration": round(dur, 3),
                "caption": cap,
                "voiceover": vox,
                "voiceover_start": round(vox_t_start, 3) if i in shot_to_phrase_map and phrase_data else None,
                "voiceover_end": (
                    round(vox_t_start + phrase_data[shot_to_phrase_map[i]]["duration"], 3)
                    if i in shot_to_phrase_map and phrase_data else None
                ),
                "source": {
                    "path": str(src_path.resolve()),
                    "start": round(st, 3),
                    "end": round(et, 3),
                },
            })
            _record_shot_music(shot, shot_start, dur)
            _record_shot_callouts(shot, shot_start, dur)
            curr_total = shot_start + dur
            # Only apply max_duration break if shots do NOT have planned voiceovers
            if (not has_shot_voiceovers) and max_duration and curr_total >= max_duration:
                break

        # Adjust caption durations so captions disappear cleanly before transitions into next scene
        adjusted_captions = []
        for idx, (cdur, ccap) in enumerate(shot_captions):
            next_tdur = scene_next_trans_durs[idx] if idx < len(scene_next_trans_durs) else 0.0
            adjusted_captions.append((max(0.5, cdur - next_tdur), ccap))
        shot_captions = adjusted_captions

    else:
        vids = sorted(list(footage_dir.glob("*.mp4")) + list(footage_dir.glob("*.MP4")))
        if not vids:
            raise ValueError(f"No video files found in {footage_dir}")

        planned_vids = []
        raw_durations = []
        temp_total = 0.0
        v_idx = 0
        while temp_total < max_duration and v_idx < len(vids):
            v_path = vids[v_idx]
            dur = min(video_clip_duration, max_duration - temp_total)
            planned_vids.append(v_path)
            raw_durations.append(dur)
            temp_total += dur
            v_idx += 1

        if beat_sync and detected_beats:
            planned_durations, _ = snap_timeline_to_beats(raw_durations, detected_beats)
        else:
            planned_durations = raw_durations

        for seg_counter, (v_path, dur) in enumerate(zip(planned_vids, planned_durations)):
            seg_out = tmp_dir / f"seg_{seg_counter:02d}.mp4"
            req_dur = min(video_clip_duration, max_duration - curr_total)
            win = select_best_window(v_path, target_duration=req_dur, cache_dir=cache_dir)
            st, et = win.start, win.end
            dur = max(0.1, et - st)
            cache_key = segment_cache_key(
                "cinematic-auto",
                v_path,
                {
                    "start": round(st, 4),
                    "end": round(et, 4),
                    "target_res": target_res,
                    "fps": render_fps,
                    "color_filter": color_vf,
                    "zoom_rate": 0.018,
                    "smart_crop": smart_crop,
                    "preview": preview,
                },
            )

            def render_segment(destination, src=v_path, s=st, e=et):
                conform_clip(
                    src,
                    start=s,
                    end=e,
                    out_path=destination,
                    target_res=target_res,
                    fps=render_fps,
                    color_filter=color_vf,
                    zoom_rate=0.018,
                    accel=accel,
                    smart_crop=smart_crop,
                    preview=preview,
                )
            segment_cache.materialize(cache_key, seg_out, render_segment)
            cap = f"Scene {seg_counter+1:02d}"
            timeline_segments.append(seg_out)
            timeline_transitions.append(None)
            timeline_durations.append(dur)
            segment_provenance.append({
                "shot_index": seg_counter,
                "sub_index": None,
                "caption": cap,
                "place": "",
                "source": {
                    "path": str(v_path.resolve()),
                    "start": round(st, 3),
                    "end": round(et, 3),
                    "speed": 1.0,
                },
            })
            shot_captions.append((dur, cap))
            drift_shot_rows.append({
                "index": len(drift_shot_rows),
                "timeline_start": round(curr_total, 3),
                "duration": round(dur, 3),
                "caption": cap,
                "voiceover": None,
                "voiceover_start": None,
                "voiceover_end": None,
                "source": {"path": str(v_path.resolve()), "start": round(st, 3), "end": round(et, 3)},
            })
            curr_total += dur
            if max_duration and curr_total >= max_duration:
                break

    # Assemble timeline segments (using copy concat demuxer for cuts, xfade for transitions)
    raw_master = tmp_dir / "raw_master.mp4"
    assemble_timeline_with_transitions(
        segments=timeline_segments,
        transitions=timeline_transitions,
        target_res=target_res,
        fps=render_fps,
        raw_master=raw_master,
        tmp_dir=tmp_dir,
        accel=accel,
        preview=preview,
    )

    dur_cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(raw_master)]
    total_dur = float(subprocess.check_output(dur_cmd).strip())

    # Assemble timeline voiceover & kinetic subtitles
    if has_shot_voiceovers and phrase_data:
        vox_data = build_timeline_voiceover(
            phrase_data=phrase_data,
            start_times=shot_voiceover_starts,
            total_duration=total_dur,
            output_dir=vox_dir,
            font_size=sub_font_size,
            margin_v=sub_margin_v,
            play_res_x=play_x,
            play_res_y=play_y,
            margin_lr=sub_margin_lr
        )
    elif voiceover_text and (not preview or preview_voiceover) and is_voiceover_available():
        backend = kwargs.get("tts_backend", "auto")
        pron_overrides = kwargs.get("pronunciations") or kwargs.get("custom_pronunciations")
        try:
            vox_data = generate_spaced_story_voiceover(
                narration=voiceover_text,
                total_duration=total_dur,
                output_dir=vox_dir,
                speed=vox_speed,
                reference_audio=ref_sample,
                font_size=sub_font_size,
                margin_v=sub_margin_v,
                play_res_x=play_x,
                play_res_y=play_y,
                margin_lr=sub_margin_lr,
                tts_backend=backend,
                custom_pronunciations=pron_overrides,
                cache_dir=cache_dir,
                use_cache=use_segment_cache,
            )
        except Exception as e:
            print(f"⚠️ Spaced voiceover synthesis failed, using single-block fallback: {e}")
            vox_path = tmp_dir / "voiceover.wav"
            vox_info = generate_voiceover(
                voiceover_text,
                output_path=vox_path,
                speed=vox_speed,
                reference_audio=ref_sample,
                tts_backend=backend,
                custom_pronunciations=pron_overrides,
                cache_dir=cache_dir,
                use_cache=use_segment_cache,
            )
            vox_data = {
                "audio_file": vox_info["audio_file"],
                "subtitles_ass": None,
                "ducking_intervals": None,
                "duration": vox_info["duration"]
            }


    # Cavalry GUI / Dynamic Rendering card discovery
    raw_cavalry = kwargs.get("cavalry")
    if raw_cavalry is None and kwargs.get("cavalry_cards_dir"):
        raw_cavalry = {"enabled": True, "cards_dir": kwargs.get("cavalry_cards_dir")}
    cavalry_cfg = normalize_cavalry_config(
        raw_cavalry,
        base_dir=Path(kwargs["_project_dir"]) if kwargs.get("_project_dir") else None,
        output_file=output_file,
        footage_dir=Path(footage_dir) if footage_dir else None,
    )
    if cavalry_cfg and kwargs.get("cavalry_cards_dir"):
        cavalry_cfg["cards_dir"] = Path(kwargs["cavalry_cards_dir"]).resolve()
    if cavalry_cfg and kwargs.get("cavalry_cues_file"):
        cavalry_cfg["cues_file"] = Path(kwargs["cavalry_cues_file"]).resolve()

    cavalry_cards: list[dict[str, Any]] = []
    if cavalry_cfg:
        fallback_cues: list[dict[str, Any]] = []
        dyn_i = 0
        if title or subtitle:
            fallback_cues.append({
                "dynamic_index": dyn_i,
                "id": "intro",
                "role": "intro",
                "shot_index": None,
                "start_seconds": 0.4,
                "duration_seconds": min(4.2, max(1.5, total_dur - 1.0)) if total_dur > 1.5 else max(1.0, total_dur),
                "expected_file": f"card_{dyn_i:02d}_intro.mov",
            })
            dyn_i += 1
        for s_idx, r_row in enumerate(drift_shot_rows):
            fallback_cues.append({
                "dynamic_index": dyn_i,
                "id": f"shot_{s_idx + 1:02d}",
                "role": "shot",
                "shot_index": s_idx,
                "start_seconds": float(r_row.get("timeline_start", 0.0)),
                "duration_seconds": float(r_row.get("timeline_duration", 3.0)),
                "expected_file": f"card_{dyn_i:02d}_shot_{s_idx + 1:02d}.mov",
            })
            dyn_i += 1
        if outro_title or outro_subtitle:
            o_start = max(0.0, total_dur - 4.5)
            o_end = max(o_start + 1.0, total_dur - 0.3)
            fallback_cues.append({
                "dynamic_index": dyn_i,
                "id": "outro",
                "role": "outro",
                "shot_index": None,
                "start_seconds": o_start,
                "duration_seconds": o_end - o_start,
                "expected_file": f"card_{dyn_i:02d}_outro.mov",
            })
        cues_path_cand = cavalry_cfg["cues_file"] if Path(cavalry_cfg["cues_file"]).is_file() else None
        cavalry_cards = discover_cavalry_cards(
            cavalry_cfg["cards_dir"],
            cues_data=None if cues_path_cand else {"cues": fallback_cues},
            cues_path=cues_path_cand,
            total_duration=total_dur,
            fade_duration=float(cavalry_cfg.get("fade_duration", 0.25)),
        )
        if cavalry_cards:
            print(f"\n[Cavalry] Discovered {len(cavalry_cards)} alpha title card(s) in {cavalry_cfg['cards_dir']}")

    suppressed_overlay_roles: set[str] = set()
    if cavalry_cards and cavalry_cfg:
        rep_mode = cavalry_cfg.get("replace_overlays", "auto")
        if rep_mode == "all":
            suppressed_overlay_roles = {"intro", "shot", "outro"}
        elif rep_mode == "auto":
            suppressed_overlay_roles = {str(card["role"]) for card in cavalry_cards}

    # Overlays & Audio Mastering
    overlay_style = str(kwargs.get("overlay_style", "cinema")).strip().lower()
    if overlay_style == "diary":
        overlay_vf = build_diary_overlays(
            total_dur,
            shot_tags=shot_tags,
            title=title,
            subtitle=subtitle,
            outro_title=outro_title,
            handle=handle,
            aspect="9:16" if is_portrait else "16:9",
            black_bars=black_bars,
            suppress_roles=suppressed_overlay_roles,
        )
    else:
        display_shot_captions = shot_captions if black_bars else ([] if (vox_data and vox_data.get("subtitles_ass")) else shot_captions)
        overlay_vf = build_timeline_overlays(
            total_dur,
            shot_captions=display_shot_captions,
            intro_title=title,
            intro_subtitle=subtitle,
            outro_title=outro_title,
            outro_subtitle=outro_subtitle,
            handle=handle,
            aspect="9:16" if is_portrait else "16:9",
            black_bars=black_bars,
            suppress_roles=suppressed_overlay_roles,
        )

    # Layer viral retention mechanics: Chapter Progress HUD & Kinetic Callout Badges
    extra_overlays: list[str] = []
    hud_vf = build_progress_hud_overlay(
        total_dur,
        shot_tags=shot_tags,
        aspect="9:16" if is_portrait else "16:9",
        black_bars=black_bars,
        config=kwargs.get("progress_hud"),
    )
    if hud_vf and hud_vf != "null":
        extra_overlays.append(hud_vf)
    if callout_events:
        callouts_vf = build_kinetic_callouts_overlay(
            callout_events,
            aspect="9:16" if is_portrait else "16:9",
            black_bars=black_bars,
        )
        if callouts_vf and callouts_vf != "null":
            extra_overlays.append(callouts_vf)
    if extra_overlays:
        overlay_vf = (
            ",".join(extra_overlays)
            if overlay_vf == "null"
            else f"{overlay_vf},{','.join(extra_overlays)}"
        )

    if preview:
        preview_width, preview_height = target_res.split("x")
        overlay_vf = f"scale={design_res}:flags=fast_bilinear,{overlay_vf},scale={preview_width}:{preview_height}:flags=fast_bilinear"

    post_overlay_steps: list[str] = []
    # Burn kinetic ASS highlighted subtitles
    if vox_data and vox_data.get("subtitles_ass"):
        ass_path = str(vox_data["subtitles_ass"]).replace("\\", "/").replace(":", "\\:")
        post_overlay_steps.append(f"ass='{ass_path}'")

    # Master video fade-in from black and fade-out to black
    fade_out_st = max(0.0, total_dur - 2.5)
    post_overlay_steps.append(f"fade=t=in:st=0:d=1.0,fade=t=out:st={fade_out_st:.2f}:d=2.5")
    post_overlay_vf = ",".join(post_overlay_steps)
    base_overlay_vf = overlay_vf
    overlay_vf = f"{base_overlay_vf},{post_overlay_vf}"

    # Check for location sound (native audio from camera clips)
    native_cfg = normalize_native_audio_config(kwargs.get("native_audio"))
    native_data = None
    if native_cfg and native_rows:
        print("\n[Audio] Extracting and mastering location audio from camera tracks (J/L-cuts)...")
        native_out = tmp_dir / "native_audio.wav"
        native_data = build_native_audio_timeline(
            shots=native_rows,
            total_duration=total_dur,
            output_path=native_out,
            j_lead=float(native_cfg.get("j_lead", 0.5)),
            l_tail=float(native_cfg.get("l_tail", 0.4)),
            target_mean_db=float(native_cfg.get("target_mean_db", -30.0)),
            max_gain_db=float(native_cfg.get("max_gain_db", 18.0)),
            highpass_hz=int(native_cfg.get("highpass_hz", 90)),
            work_dir=tmp_dir / "native_audio_parts",
        )
        print(f"  [+] Location sound active on {len(native_data['active_intervals'])} shots ({len(native_data['silent_intervals'])} silent gaps)")

    music_file = resolve_audio(music_track) or resolve_audio("kmacleod_vadodara.mp3") or resolve_audio("experience_einaudi.mp3")
    explicit_segments = kwargs.get("music_segments")
    top_music_speed = float(kwargs.get("music_speed", 1.0)) if kwargs.get("music_speed") is not None else 1.0
    top_music_mood = str(kwargs.get("music_mood") or "")
    has_shot_music_overrides = any(
        r.get("music") is not None
        or r.get("music_speed") is not None
        or r.get("music_mood") is not None
        or r.get("music_volume") is not None
        or r.get("music_offset") is not None
        for r in shot_music_rows
    )
    dynamic_cues: list[dict[str, Any]] = []
    if isinstance(explicit_segments, list) and explicit_segments:
        for seg in explicit_segments:
            if not isinstance(seg, dict):
                continue
            seg_path = resolve_audio(seg.get("music") or music_track) or music_file
            if not seg_path:
                continue
            dynamic_cues.append({
                "path": seg_path,
                "start": float(seg.get("start", 0.0)),
                "end": float(seg.get("end", total_dur)),
                "speed": float(seg.get("music_speed", seg.get("speed", top_music_speed))),
                "volume": float(seg.get("music_volume", seg.get("volume", 1.0))),
                "mood": str(seg.get("music_mood", seg.get("mood", top_music_mood)) or ""),
                "crossfade": float(seg.get("music_crossfade", seg.get("crossfade", 1.8))),
                "offset": float(seg["music_offset"]) if seg.get("music_offset") is not None else None,
            })
    elif has_shot_music_overrides or abs(top_music_speed - 1.0) > 1e-3 or top_music_mood:
        dynamic_cues = build_music_cues_from_shots(
            shot_music_rows,
            default_music=music_track,
            total_duration=total_dur,
        )
        if not has_shot_music_overrides and dynamic_cues:
            for cue in dynamic_cues:
                cue["speed"] = top_music_speed
                cue["mood"] = top_music_mood

    if dynamic_cues and (
        len(dynamic_cues) > 1
        or abs(dynamic_cues[0]["speed"] - 1.0) > 1e-3
        or bool(dynamic_cues[0].get("mood"))
        or abs(dynamic_cues[0]["volume"] - 1.0) > 1e-2
        or dynamic_cues[0].get("offset") is not None
        or (music_file and Path(dynamic_cues[0]["path"]).resolve() != Path(music_file).resolve())
    ):
        dynamic_music_wav = render_dynamic_music_timeline(
            dynamic_cues,
            total_dur,
            tmp_dir / "dynamic_music.wav",
        )
        if dynamic_music_wav and dynamic_music_wav.is_file():
            cue_desc = ", ".join(
                f"{Path(c['path']).stem}@{c['speed']:.2f}x"
                + (f"[{c['mood']}]" if c.get("mood") else "")
                for c in dynamic_cues
            )
            print(f"\n[Music] Rendered {len(dynamic_cues)} dynamic music cue(s): {cue_desc}")
            music_file = dynamic_music_wav

    disable_sfx = isinstance(sfx_track, str) and sfx_track.strip().casefold() in {"none", "off", "disabled"}
    waves_file = None if disable_sfx else (
        resolve_audio(sfx_track, is_sfx=True) or resolve_audio("forest_birds_wind.mp3", is_sfx=True)
    )
    has_sfx = waves_file is not None

    user_music_vol = float(kwargs.get("music_volume") if kwargs.get("music_volume") is not None else (0.35 if native_data else 0.95))
    user_sfx_vol = float(kwargs.get("sfx_volume") if kwargs.get("sfx_volume") is not None else (0.15 if native_data else 0.12))
    target_lufs = -14 if is_portrait else -16
    duck_intervals = vox_data.get("ducking_intervals") if vox_data else None

    cue_file = None
    cue_res = None
    if kwargs.get("sfx_cues", True) and sfx_events and not disable_sfx:
        cues = build_automatic_shot_cues(
            sfx_events,
            lambda name: resolve_audio(name, is_sfx=True),
            min_spacing_s=float(kwargs.get("sfx_cue_min_spacing", 0.70)),
            level_offset_db=float(kwargs.get("sfx_cue_level_offset_db", -2.0)),
        )
        if cues:
            cue_path = tmp_dir / "sfx_cues.wav"
            cue_res = render_sfx_cue_track(
                cues,
                total_dur,
                cue_path,
                ducking_intervals=duck_intervals,
            )
            if cue_res and Path(cue_path).is_file():
                cue_file = cue_path
                print(f"  [+] Frame-accurate SFX cues placed: {cue_res.get('cue_count', 0)} cue(s)")

    # Step 1: Pre-render complete mastered 48 kHz PCM audio timeline cleanly (prevents
    # infinite aloop/amix filtergraph backpressure from desyncing MP4 AAC packet PTS).
    audio_cmd = [
        "ffmpeg", "-y", "-nostdin", "-v", "error",
        "-f", "lavfi", "-t", "0.1", "-i", "anullsrc=r=48000:cl=stereo",
        "-i", str(music_file),
    ]
    cur_in_idx = 2

    native_input_idx = None
    if native_data:
        audio_cmd.extend(["-i", str(native_data["audio_file"])])
        native_input_idx = cur_in_idx
        cur_in_idx += 1

    sfx_input_idx = None
    if has_sfx:
        audio_cmd.extend(["-i", str(waves_file)])
        sfx_input_idx = cur_in_idx
        cur_in_idx += 1

    cue_input_idx = None
    if cue_file:
        audio_cmd.extend(["-i", str(cue_file)])
        cue_input_idx = cur_in_idx
        cur_in_idx += 1

    vox_input_idx = None
    if vox_data and vox_data.get("audio_file"):
        audio_cmd.extend(["-i", str(vox_data["audio_file"])])
        vox_input_idx = cur_in_idx
        cur_in_idx += 1

    music_dur = None
    if music_file:
        try:
            music_dur = probe_clip_duration(music_file)
        except Exception:
            music_dur = None

    native_cfg_safe = native_cfg or {}
    music_lowshelf_db = float(kwargs.get("music_lowshelf_db", -8.0) if kwargs.get("music_lowshelf_db") is not None else -8.0)
    music_presence_db = float(kwargs.get("music_presence_db", 2.0) if kwargs.get("music_presence_db") is not None else 2.0)
    sfx_floor_ratio = float(
        native_cfg_safe.get(
            "sfx_floor_ratio",
            kwargs.get("sfx_floor_ratio") if kwargs.get("sfx_floor_ratio") is not None else (0.22 if native_data else 0.55),
        )
    )
    sfx_highpass_hz = int(kwargs.get("sfx_highpass_hz", 130) if kwargs.get("sfx_highpass_hz") is not None else 130)
    cue_vol = float(kwargs.get("cue_volume", 0.85) if kwargs.get("cue_volume") is not None else 0.85)

    if native_data or cue_input_idx is not None:
        gate_intervals = native_data["silent_intervals"] if (native_data and native_cfg_safe.get("gap_fill")) else None
        audio_vf = build_layered_audio_filter(
            total_dur,
            music_idx=1,
            music_volume=user_music_vol,
            music_duck_ratio=float(
                native_cfg_safe.get(
                    "music_duck_ratio",
                    kwargs.get("music_duck_ratio") if kwargs.get("music_duck_ratio") is not None else 0.45,
                )
            ),
            music_lowshelf_db=music_lowshelf_db,
            music_presence_db=music_presence_db,
            normalize_music=bool(kwargs.get("normalize_music", False)),
            native_idx=native_input_idx,
            native_volume=float(native_cfg_safe.get("volume", 1.0)) if native_data else 1.0,
            native_duck_ratio=float(native_cfg_safe.get("duck", 0.55)),
            sfx_idx=sfx_input_idx,
            sfx_volume=user_sfx_vol,
            sfx_floor_ratio=sfx_floor_ratio,
            sfx_highpass_hz=sfx_highpass_hz,
            sfx_gate_intervals=gate_intervals,
            cue_idx=cue_input_idx,
            cue_volume=cue_vol,
            vox_idx=vox_input_idx,
            ducking_intervals=duck_intervals,
            target_lufs=target_lufs,
            music_duration=music_dur,
        )
    elif duck_intervals:
        audio_vf = build_audio_filter(
            total_dur,
            music_volume=user_music_vol,
            sfx_volume=user_sfx_vol,
            target_lufs=target_lufs,
            has_sfx=has_sfx,
            ducking_intervals=duck_intervals,
            voiceover_is_timeline=True
        )
    else:
        vox_dur = vox_data.get("duration") if vox_data else None
        audio_vf = build_audio_filter(
            total_dur,
            music_volume=user_music_vol,
            sfx_volume=user_sfx_vol,
            target_lufs=target_lufs,
            has_sfx=has_sfx,
            voiceover_duration=vox_dur,
            voiceover_start=1.5
        )

    master_audio_wav = tmp_dir / "master_audio.wav"
    audio_cmd.extend([
        "-filter_complex", audio_vf,
        "-map", "[aout]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        "-t", f"{total_dur:.2f}",
        str(master_audio_wav),
    ])
    subprocess.run(audio_cmd, check=True)

    # Step 2: Encode overlay video (including Cavalry alpha title cards if present) and cleanly mux with master audio
    out_enc_args = preview_encoder_args() if preview else get_encoder_args(preference=accel, crf=18, is_segment=False)
    mux_cmd = [
        "ffmpeg", "-y", "-nostdin", "-v", "error",
        "-i", str(raw_master),
        "-i", str(master_audio_wav),
    ]
    if cavalry_cards:
        cav_inputs, cav_filter, cav_out_label = build_cavalry_overlay_filter(
            cavalry_cards,
            base_label="[vcav_base]",
            target_res=target_res,
            fps=render_fps,
            first_card_input_idx=2,
        )
        mux_cmd.extend(cav_inputs)
        full_video_filter = f"[0:v]{base_overlay_vf}[vcav_base];{cav_filter};{cav_out_label}{post_overlay_vf}[vout]"
    else:
        full_video_filter = f"[0:v]{overlay_vf}[vout]"
    mux_cmd.extend([
        "-filter_complex", full_video_filter,
        "-map", "[vout]", "-map", "1:a",
    ])
    mux_cmd.extend(out_enc_args)
    mux_cmd.extend([
        "-c:a", "aac", "-b:a", "128k" if preview else "320k",
        "-movflags", "+faststart",
        "-shortest",
        "-t", f"{total_dur:.2f}",
        str(output_file)
    ])
    subprocess.run(mux_cmd, check=True)

    if qc_file:
        generate_contact_sheet(output_file, qc_file, num_frames=12, aspect="9:16" if is_portrait else "16:9")

    expected_asp = "9:16" if is_portrait else "16:9"
    qc_res = validate_deliverable(
        output_file,
        expected_aspect=expected_asp,
        expected_resolution=tuple(int(value) for value in target_res.split("x")),
    )
    audio_audit = None
    if kwargs.get("audio_qc", True):
        explicit_audio_qc = kwargs.get("audio_qc_file")
        audio_qc_png = (
            Path(explicit_audio_qc)
            if explicit_audio_qc
            else (
                qc_file.with_name(f"audio_{qc_file.stem}.png")
                if qc_file
                else output_file.with_name(f"audio_qc_{output_file.stem}.png")
            )
        )
        visual_cut_times = sorted(
            {float(r["timeline_start"]) for r in drift_shot_rows if float(r.get("timeline_start", 0.0)) > 0.0}
        )
        try:
            disp_name = Path(explicit_audio_qc).stem.removeprefix("audio_qc_") + ".mp4" if explicit_audio_qc else None
            audio_audit = audit_media_audio(
                output_file,
                output_png=audio_qc_png,
                visual_cuts=visual_cut_times,
                target_lufs=float(target_lufs),
                has_dialogue=bool(vox_data and vox_data.get("audio_file")),
                display_name=disp_name,
            )
            met = audio_audit.get("metrics", {})
            print(
                f"\n[Audio QC] Score: {audio_audit.get('score', '?')}/100 ({audio_audit.get('verdict', '?')}) | "
                f"LUFS={met.get('integrated_lufs', 0):.1f} | Peak={met.get('true_peak_dbtp', 0):.2f} dBTP | "
                f"Dur={met.get('duration_s', 0):.2f}s"
            )
            for iss in audio_audit.get("issues", [])[:3]:
                print(f"  [!] {iss.get('code')}: {iss.get('detail')}")
        except Exception as exc:
            audio_audit = {"error": str(exc)}
            print(f"[Audio QC] Warning: audit skipped ({exc})")

    finishing_manifest = None
    finishing_package_dir = kwargs.get("finishing_package_dir")
    if finishing_package_dir and not preview:
        finishing_manifest = publish_finishing_package(
            Path(finishing_package_dir),
            project_name=kwargs.get("project_name") or title,
            aspect=expected_asp,
            resolution=target_res,
            fps=render_fps,
            duration=total_dur,
            reference_mix=output_file,
            clean_master=raw_master,
            segments=timeline_segments,
            shot_rows=drift_shot_rows,
            narration=Path(vox_data["audio_file"]) if vox_data and vox_data.get("audio_file") else None,
            subtitles=Path(vox_data["subtitles_ass"]) if vox_data and vox_data.get("subtitles_ass") else None,
            music=Path(music_file) if music_file else None,
            ambience=Path(waves_file) if waves_file else None,
        )
    openreel_manifest = None
    openreel_stage_dir = kwargs.get("openreel_stage_dir")
    if openreel_stage_dir:
        openreel_manifest = stage_openreel_roughcut(
            Path(openreel_stage_dir),
            project_name=kwargs.get("openreel_project_name") or kwargs.get("project_name") or title,
            aspect=expected_asp,
            resolution=target_res,
            fps=render_fps,
            duration=total_dur,
            segments=timeline_segments,
            transitions=timeline_transitions,
            durations=timeline_durations,
            shot_rows=segment_provenance,
            shot_tags=shot_tags,
            title=title,
            subtitle=subtitle,
            narration=Path(vox_data["audio_file"]) if vox_data and vox_data.get("audio_file") else None,
            native_audio=Path(native_data["audio_file"]) if native_data and native_data.get("audio_file") else None,
            subtitles_ass=Path(vox_data["subtitles_ass"]) if vox_data and vox_data.get("subtitles_ass") else None,
            music=Path(music_file) if music_file else None,
            ambience=Path(waves_file) if waves_file else None,
            sfx_cues=Path(cue_file) if cue_file else None,
        )
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return {
        "output_file": str(output_file),
        "qc_file": str(qc_file) if qc_file else None,
        "qc_validation": qc_res,
        "audio_qc": audio_audit,
        "preview": preview,
        "segment_cache": segment_cache.stats(),
        "finishing_manifest": str(finishing_manifest) if finishing_manifest else None,
        "openreel_manifest": str(openreel_manifest) if openreel_manifest else None,
        "cavalry_cards": [
            {"id": card["id"], "role": card["role"], "path": str(card["path"]), "start": card["start"], "end": card["end"]}
            for card in cavalry_cards
        ],
    }

