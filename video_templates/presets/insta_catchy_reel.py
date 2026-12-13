"""
insta_catchy_reel.py - Preset: Instagram Catchy Reel (9:16 Portrait)
Interweaves live video clips + Polaroid photo snapshots with
shutter flashes, top progress bar, lower-thirds, upbeat music,
AI beat-drop synchronization, AI smart-crop, and GPU acceleration.
"""

import shutil
import subprocess
from pathlib import Path

from ..core.conformer import conform_clip, probe_clip_duration, resolve_shot_speed
from ..core.footage_catalog import is_auto_window_shot, select_best_window
from ..core.scene_split import expand_shots_with_scenes
from ..core.polaroids import create_polaroid_card, render_photo_motion_segment
from ..core.grading import get_color_filter
from ..core.overlays import build_timeline_overlays
from ..core.audio import resolve_audio, build_audio_filter
from ..core.qc import generate_contact_sheet
from ..core.accel import get_encoder_args
from ..core.render_cache import SegmentCache, preview_encoder_args, segment_cache_key
from ..core.beat_sync import detect_beats, snap_timeline_to_beats
from ..core.voiceover import (
    generate_spaced_story_voiceover,
    generate_voiceover,
    is_voiceover_available
)
from ..mcp_bridge import validate_deliverable
from ..integrations.drift import publish_finishing_package


def render(
    footage_dir,
    output_file,
    qc_file=None,
    title="EXPLORE THE COAST",
    subtitle="WILD ADVENTURES",
    outro_title="UNFORGETTABLE JOURNEY",
    outro_subtitle="Save this for your next trip 📍",
    handle="@travel.explore",
    lut_name="CINECOLOR_GOLDEN_HOUR.CUBE",
    grade_preset="summer_vibrant",
    music_track="happy_summer.mp3",
    sfx_track="ocean_waves_crashing.mp3",
    max_duration=60.0,
    video_clip_duration=4.5,
    photo_card_duration=2.4,
    accel="auto",
    beat_sync=False,
    smart_crop=False,
    voiceover_text=None,
    voiceover_speed=1.15,
    black_bars=False,
    shots=None,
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
    cards_dir = tmp_dir / "cards"
    cards_dir.mkdir(exist_ok=True)

    target_res = "540x960" if preview else "1080x1920"
    render_fps = 18 if preview else 24
    segment_cache = SegmentCache(cache_dir, enabled=use_segment_cache)

    music_file = resolve_audio(music_track) or resolve_audio("happy_summer.mp3")
    detected_beats = []
    if beat_sync and music_file:
        print("🎵 Analyzing audio rhythm and downbeats for beat-sync cuts...")
        beat_info = detect_beats(music_file, duration=max_duration)
        detected_beats = beat_info.get("beats", [])
        print(f"   Detected {len(detected_beats)} beat transients (Estimated {beat_info.get('tempo_estimate_bpm')} BPM)")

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
                cap = shot.get("caption", f"Exploring {footage_dir.name.replace('_', ' ').title()}")
                vox = shot.get("voiceover") or shot.get("narration")
            elif len(shot) >= 4:
                fn, st, et, cap = shot[:4]
                vox = None
            else:
                fn, st, et = shot[:3]
                cap = f"Exploring {footage_dir.name.replace('_', ' ').title()}"
                vox = None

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
                "smart_crop": smart_crop,
                "preview": preview,
            }
            if abs(base_speed - 1.0) > 1e-4:
                cache_settings["speed"] = round(base_speed, 4)
            if shot_ramp is not None:
                cache_settings["speed_ramp"] = shot_ramp
            cache_key = segment_cache_key(
                "insta-reel-shot",
                src_path,
                cache_settings,
            )

            def render_shot_segment(destination, src=src_path, s=st, e=et, sp=base_speed, sr=shot_ramp):
                conform_clip(
                    src,
                    start=s,
                    end=e,
                    out_path=destination,
                    target_res=target_res,
                    fps=render_fps,
                    color_filter=color_vf,
                    accel=accel,
                    smart_crop=smart_crop,
                    preview=preview,
                    speed=sp,
                    speed_ramp=sr,
                )

            segment_cache.materialize(cache_key, seg_out, render_shot_segment)
            timeline_segments.append(seg_out)
            shot_captions.append((dur, cap))
            drift_shot_rows.append({
                "index": len(drift_shot_rows),
                "timeline_start": round(curr_total, 3),
                "duration": round(dur, 3),
                "caption": cap,
                "voiceover": vox,
                "voiceover_start": None,
                "voiceover_end": None,
                "source": {"path": str(src_path.resolve()), "start": round(st, 3), "end": round(et, 3)},
            })
            curr_total += dur
            if max_duration and curr_total >= max_duration:
                break
    else:
        # 1. Discover Media
        vids = sorted(list(footage_dir.glob("*.mp4")) + list(footage_dir.glob("*.MP4")))
        imgs = sorted(list(footage_dir.glob("*.jpg")) + list(footage_dir.glob("*.JPG")))

        if not vids:
            raise ValueError(f"No video files found in {footage_dir}")

        # Determine timeline count based on max_duration
        pair_count = max(2, int(max_duration / 7.0))
        selected_vids = vids[:pair_count * 2] if len(vids) >= pair_count * 2 else vids
        selected_imgs = imgs[:pair_count] if len(imgs) >= pair_count else imgs

        # 2. Render Polaroid Cards
        polaroid_items = []
        for i, img_path in enumerate(selected_imgs):
            card_png = cards_dir / f"polaroid_{i:02d}.png"
            tilt = -2.5 if i % 2 == 0 else 2.5
            create_polaroid_card(
                img_path,
                title=img_path.stem.replace("_", " "),
                subtitle=subtitle,
                angle=tilt,
                out_png=card_png
            )
            polaroid_items.append((card_png, img_path, tilt))

        # Build sequence of segment durations
        raw_durations = []
        temp_total = 0.0
        v_idx = 0
        p_idx = 0
        actions = []  # ("video", v_path) or ("photo", (card_png, img_path, tilt))

        while temp_total < max_duration and (v_idx < len(selected_vids) or p_idx < len(polaroid_items)):
            for _ in range(2 if p_idx < len(polaroid_items) else 1):
                if v_idx < len(selected_vids) and temp_total < max_duration:
                    actions.append(("video", selected_vids[v_idx]))
                    raw_durations.append(video_clip_duration)
                    temp_total += video_clip_duration
                    v_idx += 1

            if p_idx < len(polaroid_items) and temp_total < max_duration:
                actions.append(("photo", polaroid_items[p_idx]))
                raw_durations.append(photo_card_duration)
                temp_total += photo_card_duration
                p_idx += 1

        if v_idx < len(selected_vids):
            actions.append(("video", selected_vids[v_idx]))
            raw_durations.append(min(4.5, video_clip_duration))

        if beat_sync and detected_beats:
            planned_durations, _ = snap_timeline_to_beats(raw_durations, detected_beats)
        else:
            planned_durations = raw_durations

        # 4. Render Conformed Timeline Segments
        for seg_idx, (act_type, act_data) in enumerate(actions):
            dur = planned_durations[seg_idx]
            seg_out = tmp_dir / f"seg_{seg_idx:02d}.mp4"

            if act_type == "video":
                v_path = act_data
                win = select_best_window(v_path, target_duration=dur, cache_dir=cache_dir)
                st, et = win.start, win.end
                dur = max(0.1, et - st)
                cache_key = segment_cache_key(
                    "insta-reel-video",
                    v_path,
                    {
                        "start": round(st, 4),
                        "end": round(et, 4),
                        "target_res": target_res,
                        "fps": render_fps,
                        "color_filter": color_vf,
                        "smart_crop": smart_crop,
                        "preview": preview,
                    },
                )

                def render_video_seg(destination, src=v_path, s=st, e=et):
                    conform_clip(
                        src,
                        start=s,
                        end=e,
                        out_path=destination,
                        target_res=target_res,
                        fps=render_fps,
                        color_filter=color_vf,
                        accel=accel,
                        smart_crop=smart_crop,
                        preview=preview,
                    )

                segment_cache.materialize(cache_key, seg_out, render_video_seg)
                cap = f"Exploring {footage_dir.name.replace('_', ' ').title()}"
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
            else:
                c_png, orig_img, tilt = act_data
                cache_key = segment_cache_key(
                    "insta-reel-polaroid",
                    orig_img,
                    {
                        "duration": round(dur, 4),
                        "canvas_res": target_res,
                        "fps": render_fps,
                        "subtitle": subtitle,
                        "tilt": tilt,
                        "preview": preview,
                    },
                )

                def render_polaroid_seg(destination, card=c_png, img=orig_img, d=dur):
                    render_photo_motion_segment(
                        card,
                        img,
                        duration=d,
                        out_video=destination,
                        canvas_res=target_res,
                        fps=render_fps,
                        accel=accel,
                        preview=preview,
                    )

                segment_cache.materialize(cache_key, seg_out, render_polaroid_seg)
                timeline_segments.append(seg_out)
                shot_captions.append((dur, f"{subtitle}"))
                drift_shot_rows.append({
                    "index": len(drift_shot_rows),
                    "timeline_start": round(curr_total, 3),
                    "duration": round(dur, 3),
                    "caption": str(subtitle),
                    "voiceover": None,
                    "voiceover_start": None,
                    "voiceover_end": None,
                    "source": {"path": str(orig_img.resolve()), "start": 0.0, "end": round(dur, 3)},
                })

            curr_total += dur

    # 5. Concatenate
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

    # 6. Voiceover & Kinetic Typography Synthesis
    vox_data = None
    if voiceover_text and (not preview or preview_voiceover) and is_voiceover_available():
        vox_dir = tmp_dir / "voiceover"
        vox_speed = voiceover_speed if voiceover_speed != 1.15 else 0.92
        sub_margin_v = 75 if black_bars else 360
        sub_font_size = 40 if black_bars else 50
        ref_sample = kwargs.get("voice_profile") or kwargs.get("reference_audio")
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


    # 7. Overlays & Audio Mastering
    # Suppress generic shot captions when kinetic voiceover subtitles are active to prevent visual clash
    display_shot_captions = [] if (vox_data and vox_data.get("subtitles_ass")) else shot_captions
    overlay_vf = build_timeline_overlays(
        total_dur,
        shot_captions=display_shot_captions,
        intro_title=title,
        intro_subtitle=subtitle,
        outro_title=outro_title,
        outro_subtitle=outro_subtitle,
        handle=handle,
        aspect="9:16",
        black_bars=black_bars
    )
    if preview:
        overlay_vf = f"scale=1080:1920:flags=fast_bilinear,{overlay_vf},scale=540:960:flags=fast_bilinear"

    # Burn kinetic ASS highlighted subtitles
    if vox_data and vox_data.get("subtitles_ass"):
        ass_path = str(vox_data["subtitles_ass"]).replace("\\", "/").replace(":", "\\:")
        overlay_vf = f"{overlay_vf},ass='{ass_path}'"

    disable_sfx = isinstance(sfx_track, str) and sfx_track.strip().casefold() in {"none", "off", "disabled"}
    waves_file = None if disable_sfx else (
        resolve_audio(sfx_track, is_sfx=True) or resolve_audio("ocean_waves_crashing.mp3", is_sfx=True)
    )
    has_sfx = waves_file is not None

    if vox_data and vox_data.get("ducking_intervals"):
        audio_vf = build_audio_filter(
            total_dur,
            music_volume=1.0,
            sfx_volume=0.20,
            target_lufs=-16,
            has_sfx=has_sfx,
            ducking_intervals=vox_data["ducking_intervals"],
            voiceover_is_timeline=True
        )
    else:
        vox_dur = vox_data.get("duration") if vox_data else None
        audio_vf = build_audio_filter(
            total_dur,
            music_volume=1.0,
            sfx_volume=0.20,
            target_lufs=-16,
            has_sfx=has_sfx,
            voiceover_duration=vox_dur,
            voiceover_start=1.5
        )

    # Output encoding with GPU acceleration
    out_enc_args = preview_encoder_args() if preview else get_encoder_args(preference=accel, crf=18, is_segment=False)

    mux_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(raw_master),
        "-i", str(music_file),
    ]
    if has_sfx:
        mux_cmd.extend(["-i", str(waves_file)])
    if vox_data:
        mux_cmd.extend(["-i", str(vox_data["audio_file"])])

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

    # 7. QC Contact Sheet
    if qc_file:
        generate_contact_sheet(output_file, qc_file, num_frames=12, aspect="9:16")

    # 8. Deliverable verification & optional Drift finishing package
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
            narration=Path(vox_data["audio_file"]) if vox_data and vox_data.get("audio_file") else None,
            subtitles=Path(vox_data["subtitles_ass"]) if vox_data and vox_data.get("subtitles_ass") else None,
            music=Path(music_file) if music_file else None,
            ambience=Path(waves_file) if waves_file else None,
        )

    # Cleanup tmp
    shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "output_file": str(output_file),
        "qc_file": str(qc_file) if qc_file else None,
        "qc_validation": qc_res,
        "preview": preview,
        "segment_cache": segment_cache.stats(),
        "finishing_manifest": str(finishing_manifest) if finishing_manifest else None,
    }
