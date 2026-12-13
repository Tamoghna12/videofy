"""
fast_cuts_short.py - Preset: Fast Cuts TikTok / Shorts Micro-Reel (9:16 Portrait)
15-20s rapid-fire cuts, beat drops, fast zoom motion, punchy typography,
AI beat-sync, and GPU hardware acceleration.
"""

import shutil
import subprocess
from pathlib import Path

from ..core.conformer import conform_clip, probe_clip_duration, resolve_shot_speed
from ..core.footage_catalog import is_auto_window_shot, select_best_window
from ..core.scene_split import expand_shots_with_scenes
from ..core.grading import get_color_filter
from ..core.overlays import build_timeline_overlays
from ..core.audio import resolve_audio, build_audio_filter
from ..core.accel import get_encoder_args
from ..core.beat_sync import detect_beats, snap_timeline_to_beats
from ..core.qc import generate_contact_sheet
from ..core.render_cache import SegmentCache, preview_encoder_args, segment_cache_key
from ..mcp_bridge import validate_deliverable
from ..integrations.drift import publish_finishing_package


def render(
    footage_dir,
    output_file,
    qc_file=None,
    title="EXPLORE QUICK",
    subtitle="Fast Travel Hook",
    outro_title="FOLLOW FOR MORE",
    outro_subtitle="Next stop coming soon",
    handle="@quick.shorts",
    lut_name="CINECOLOR_GOLDEN_HOUR.CUBE",
    grade_preset="summer_vibrant",
    music_track="memory_reboot.mp3",
    sfx_track="ocean_waves_crashing.mp3",
    max_duration=18.0,
    video_clip_duration=1.8,
    accel="auto",
    beat_sync=False,
    smart_crop=False,
    black_bars=False,
    shots=None,
    preview=False,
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

    target_res = "540x960" if preview else "1080x1920"
    render_fps = 18 if preview else 24
    segment_cache = SegmentCache(cache_dir, enabled=use_segment_cache)

    # Optional AI beat detection
    music_file = resolve_audio(music_track) or resolve_audio("memory_reboot.mp3")
    detected_beats = []
    if beat_sync and music_file:
        beat_info = detect_beats(music_file, duration=max_duration, min_interval=0.4)
        detected_beats = beat_info.get("beats", [])

    color_vf = get_color_filter(grade_type=grade_preset, lut_name=lut_name)
    timeline_segments = []
    shot_captions = []
    drift_shot_rows = []
    curr_total = 0.0

    if shots:
        shots = expand_shots_with_scenes(
            shots,
            footage_dir,
            default_scene_split=kwargs.get("scene_split"),
            default_silence_trim=kwargs.get("silence_trim"),
            default_clip_duration=video_clip_duration,
            cache_dir=cache_dir,
        )
        for i, shot in enumerate(shots):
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
                cap = shot.get("caption", f"Clip {i+1:02d}")
            elif len(shot) >= 4:
                fn, st, et, cap = shot[:4]
            else:
                fn, st, et = shot[:3]
                cap = f"Clip {i+1:02d}"

            src_path = footage_dir / fn if not Path(fn).is_absolute() else Path(fn)
            if not src_path.is_file():
                matches = list(footage_dir.glob(f"**/{src_path.name}"))
                if matches:
                    src_path = matches[0]
                else:
                    continue

            src_span = max(0.1, et - st)
            src_dur = probe_clip_duration(src_path)
            if auto_win:
                win = select_best_window(src_path, target_duration=src_span, cache_dir=cache_dir, clip_duration=src_dur)
                st, et = win.start, win.end
                src_span = max(0.1, et - st)
            elif st + src_span > src_dur:
                st = max(0.0, src_dur - src_span)
                et = min(src_dur, st + src_span)
                src_span = max(0.1, et - st)
            dur = max(0.1, src_span / shot_speed)

            seg_out = tmp_dir / f"seg_{i:02d}.mp4"
            cache_settings = {
                "start": round(st, 4),
                "end": round(et, 4),
                "target_res": target_res,
                "fps": render_fps,
                "color_filter": color_vf,
                "zoom_rate": 0.035,
                "smart_crop": smart_crop,
                "preview": preview,
            }
            if abs(base_speed - 1.0) > 1e-4:
                cache_settings["speed"] = round(base_speed, 4)
            if shot_ramp is not None:
                cache_settings["speed_ramp"] = shot_ramp
            cache_key = segment_cache_key(
                "fast-cuts-shot",
                src_path,
                cache_settings,
            )

            def render_shot_seg(destination, src=src_path, s=st, e=et, sp=base_speed, sr=shot_ramp):
                conform_clip(
                    src,
                    start=s,
                    end=e,
                    out_path=destination,
                    target_res=target_res,
                    fps=render_fps,
                    color_filter=color_vf,
                    zoom_rate=0.035,
                    accel=accel,
                    smart_crop=smart_crop,
                    preview=preview,
                    speed=sp,
                    speed_ramp=sr,
                )

            segment_cache.materialize(cache_key, seg_out, render_shot_seg)
            timeline_segments.append(seg_out)
            shot_captions.append((dur, cap))
            drift_shot_rows.append({
                "index": len(drift_shot_rows),
                "timeline_start": round(curr_total, 3),
                "duration": round(dur, 3),
                "caption": cap,
                "voiceover": None,
                "voiceover_start": None,
                "voiceover_end": None,
                "source": {"path": str(src_path.resolve()), "start": round(st, 3), "end": round(et, 3)},
            })
            curr_total += dur
            if max_duration and curr_total >= max_duration + 0.5:
                break
    else:
        vids = sorted(list(footage_dir.glob("*.mp4")) + list(footage_dir.glob("*.MP4")))
        if not vids:
            raise ValueError(f"No video files found in {footage_dir}")

        clip_count = min(len(vids), int(max_duration / 1.5))
        selected_vids = vids[:clip_count]
        raw_durs = [video_clip_duration] * len(selected_vids)

        if beat_sync and detected_beats:
            planned_durs, _ = snap_timeline_to_beats(raw_durs, detected_beats, tolerance=0.5)
        else:
            planned_durs = raw_durs

        for i, v_path in enumerate(selected_vids):
            req_dur = planned_durs[i]
            if curr_total + req_dur > max_duration + 0.5:
                break
            win = select_best_window(v_path, target_duration=req_dur, cache_dir=cache_dir)
            st, et = win.start, win.end
            dur = max(0.1, et - st)
            seg_out = tmp_dir / f"seg_{i:02d}.mp4"
            cache_key = segment_cache_key(
                "fast-cuts-auto",
                v_path,
                {
                    "start": round(st, 4),
                    "end": round(et, 4),
                    "target_res": target_res,
                    "fps": render_fps,
                    "color_filter": color_vf,
                    "zoom_rate": 0.035,
                    "smart_crop": smart_crop,
                    "preview": preview,
                },
            )

            def render_auto_seg(destination, src=v_path, s=st, e=et):
                conform_clip(
                    src,
                    start=s,
                    end=e,
                    out_path=destination,
                    target_res=target_res,
                    fps=render_fps,
                    color_filter=color_vf,
                    zoom_rate=0.035,
                    accel=accel,
                    smart_crop=smart_crop,
                    preview=preview,
                )

            segment_cache.materialize(cache_key, seg_out, render_auto_seg)
            cap = f"Clip {i+1:02d}"
            timeline_segments.append(seg_out)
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

    # Concatenate
    concat_txt = tmp_dir / "concat_list.txt"
    concat_txt.write_text("".join(f"file '{p.resolve()}'\n" for p in timeline_segments))
    raw_master = tmp_dir / "raw_master.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "concat", "-safe", "0",
        "-i", str(concat_txt),
        "-c", "copy",
        str(raw_master)
    ], check=True)

    dur_cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(raw_master)]
    total_dur = float(subprocess.check_output(dur_cmd).strip())

    # Overlays & Audio Mastering
    overlay_vf = build_timeline_overlays(
        total_dur,
        shot_captions=shot_captions,
        intro_title=title,
        intro_subtitle=subtitle,
        outro_title=outro_title,
        outro_subtitle=outro_subtitle,
        handle=handle,
        aspect="9:16",
        black_bars=black_bars,
    )
    if preview:
        overlay_vf = f"scale=1080:1920:flags=fast_bilinear,{overlay_vf},scale=540:960:flags=fast_bilinear"

    disable_sfx = isinstance(sfx_track, str) and sfx_track.strip().casefold() in {"none", "off", "disabled"}
    waves_file = None if disable_sfx else (
        resolve_audio(sfx_track, is_sfx=True) or resolve_audio("ocean_waves_crashing.mp3", is_sfx=True)
    )
    has_sfx = waves_file is not None
    audio_vf = build_audio_filter(total_dur, music_volume=1.0, sfx_volume=0.15, target_lufs=-16, has_sfx=has_sfx)

    out_enc_args = preview_encoder_args() if preview else get_encoder_args(preference=accel, crf=18, is_segment=False)
    mux_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(raw_master),
        "-i", str(music_file),
    ]
    if has_sfx:
        mux_cmd.extend(["-i", str(waves_file)])
    mux_cmd.extend([
        "-filter_complex", f"[0:v]{overlay_vf}[vout];{audio_vf}",
        "-map", "[vout]", "-map", "[aout]",
    ])
    mux_cmd.extend(out_enc_args)
    mux_cmd.extend([
        "-c:a", "aac", "-b:a", "128k" if preview else "256k",
        "-movflags", "+faststart",
        "-t", f"{total_dur:.2f}",
        str(output_file)
    ])
    subprocess.run(mux_cmd, check=True)

    if qc_file:
        generate_contact_sheet(output_file, qc_file, num_frames=12, aspect="9:16")

    qc_res = validate_deliverable(
        output_file,
        expected_aspect="9:16",
        expected_resolution=tuple(int(value) for value in target_res.split("x")),
    )
    finishing_manifest = None
    finishing_package_dir = kwargs.get("finishing_package_dir")
    if finishing_package_dir and not preview:
        finishing_manifest = publish_finishing_package(
            Path(finishing_package_dir),
            project_name=kwargs.get("project_name") or title,
            aspect="9:16",
            resolution=target_res,
            fps=render_fps,
            duration=total_dur,
            reference_mix=output_file,
            clean_master=raw_master,
            segments=timeline_segments,
            shot_rows=drift_shot_rows,
            music=Path(music_file) if music_file else None,
            ambience=Path(waves_file) if waves_file else None,
        )

    shutil.rmtree(tmp_dir, ignore_errors=True)
    return {
        "output_file": str(output_file),
        "qc_file": str(qc_file) if qc_file else None,
        "qc_validation": qc_res,
        "preview": preview,
        "segment_cache": segment_cache.stats(),
        "finishing_manifest": str(finishing_manifest) if finishing_manifest else None,
    }
