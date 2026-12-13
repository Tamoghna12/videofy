"""
photo_trendy_reel.py - Preset: Trending Photo Reel (9:16 Portrait)

Creates viral, aesthetic photo reels from a collection of still photographs:
- Auto EXIF transposition (upright orientation)
- Dynamic vertical framing (portrait photos full-bleed, landscape photos styled with aesthetic blurred background)
- Smooth Ken Burns motion (subtle push-in / pull-out drift on every photo)
- Camera shutter snap flashes (white flash + shutter SFX on transitions)
- Rhythmic cuts (snappy 0.8s - 2.0s pacing or beat-synced cuts)
- Film tone curve grading (analog warm / vintage / cinematic maritime)
- Minimalist retro location badges & top gold progress line
- Intro & outro cards with smooth fading
"""

import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageOps

import numpy as np

from ..core.grading import get_color_filter
from ..core.overlays import build_timeline_overlays
from ..core.audio import resolve_audio, build_audio_filter
from ..core.accel import get_encoder_args
from ..core.beat_sync import detect_beats, snap_timeline_to_beats, extract_audio_samples
from ..core.qc import generate_contact_sheet
from ..core.render_cache import SegmentCache, preview_encoder_args, segment_cache_key
from ..mcp_bridge import validate_deliverable
from ..integrations.drift import publish_finishing_package


def render_photo_segment(
    photo_path,
    duration,
    out_video,
    canvas_res="1080x1920",
    fps=24,
    color_filter=None,
    zoom_in=True,
    add_flash=True,
    preview=False,
):
    """Conforms a still photo to a 9:16 portrait video segment with Ken Burns drift and optional shutter flash."""
    w, h = [int(x) for x in canvas_res.split("x")]
    tmp_upright = out_video.parent / f"upright_{out_video.stem}.jpg"

    with Image.open(photo_path) as im:
        im_fixed = ImageOps.exif_transpose(im).convert("RGB")
        im_fixed.save(tmp_upright, quality=95)
        img_w, img_h = im_fixed.size

    is_tall = img_h >= img_w

    z_start = "1" if zoom_in else "1.04"
    z_end = "1.04" if zoom_in else "1"

    extra_filters = []
    if color_filter:
        extra_filters.append(color_filter)
    if add_flash:
        extra_filters.append("fade=t=in:st=0:d=0.08:color=white")
    extra_str = ("," + ",".join(extra_filters)) if extra_filters else ""

    if is_tall:
        # Portrait photo: conform full bleed with subtle Ken Burns drift
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(iw-ow)/2:(ih-oh)/2,"
            f"scale=eval=frame:w='{w}*({z_start}+({z_end}-{z_start})*t/{duration:.3f})':h='{h}*({z_start}+({z_end}-{z_start})*t/{duration:.3f})',"
            f"crop={w}:{h}:(iw-ow)/2:(ih-oh)/2{extra_str}"
        )
        filter_spec = ["-vf", vf]
    else:
        # Landscape photo: aesthetic blurred contextual background + sharp centered photo card
        fc = (
            f"[0:v]split=2[in_bg][in_fg];"
            f"[in_bg]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}:(iw-ow)/2:(ih-oh)/2,boxblur=24:3,eq=brightness=-0.16[bg];"
            f"[in_fg]scale=980:1360:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,"
            f"scale=eval=frame:w='{w}*({z_start}+({z_end}-{z_start})*t/{duration:.3f})':h='{h}*({z_start}+({z_end}-{z_start})*t/{duration:.3f})',"
            f"crop={w}:{h}:(iw-ow)/2:(ih-oh)/2{extra_str}[vfinal]"
        )
        filter_spec = ["-filter_complex", fc, "-map", "[vfinal]"]

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-loop", "1", "-t", f"{duration:.3f}", "-i", str(tmp_upright),
    ]
    cmd.extend(filter_spec)
    cmd.extend(preview_encoder_args() if preview else [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
    ])
    cmd.extend(["-r", str(fps), "-t", f"{duration:.3f}", str(out_video)])
    subprocess.run(cmd, check=True)
    tmp_upright.unlink(missing_ok=True)
    return out_video


def render(
    footage_dir,
    output_file,
    qc_file=None,
    title="MOMENTS IN FOCUS",
    subtitle="PHOTO REEL",
    outro_title="PHOTO DUMP COMPLETE",
    outro_subtitle="Save for travel inspiration 📍",
    handle="",
    lut_name=None,
    grade_preset="maritime_film",
    music_track="memory_reboot.mp3",
    sfx_track="camera_shutter_snap.mp3",
    max_duration=25.0,
    photo_duration=1.2,
    accel="auto",
    beat_sync=False,
    black_bars=False,
    photos=None,
    preview=False,
    cache_dir=None,
    use_segment_cache=True,
    **kwargs
):
    footage_dir = Path(footage_dir)
    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    tmp_dir = output_file.parent / f"_tmp_photo_reel_{output_file.stem}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    canvas_res = "540x960" if preview else "1080x1920"
    render_fps = 18 if preview else 24
    segment_cache = SegmentCache(cache_dir, enabled=use_segment_cache)

    # 1. Discover or filter photos
    if photos and len(photos) > 0:
        raw_photos = []
        for p in photos:
            p_path = footage_dir / p if not Path(p).is_absolute() else Path(p)
            if p_path.is_file():
                raw_photos.append(p_path)
    else:
        raw_photos = sorted(list(set(footage_dir.glob("*.jpg")) | set(footage_dir.glob("*.JPG")) | set(footage_dir.glob("*.png")) | set(footage_dir.glob("*.jpeg"))))

    if not raw_photos:
        raise ValueError(f"No photo files found in {footage_dir}")

    # Determine photo count and durations
    target_count = max(4, min(len(raw_photos), int(max_duration / photo_duration)))
    # Sample photos evenly if there are more than target_count
    if len(raw_photos) > target_count:
        step = len(raw_photos) / target_count
        selected_photos = [raw_photos[int(i * step)] for i in range(target_count)]
    else:
        selected_photos = raw_photos[:target_count]

    # Beat sync if requested
    music_file = resolve_audio(music_track) or resolve_audio("memory_reboot.mp3")
    raw_durs = [photo_duration] * len(selected_photos)
    if beat_sync and music_file:
        beat_info = detect_beats(music_file, duration=max_duration, min_interval=0.6)
        detected_beats = beat_info.get("beats", [])
        if detected_beats:
            planned_durs, _ = snap_timeline_to_beats(raw_durs, detected_beats, tolerance=0.4)
        else:
            planned_durs = raw_durs
    else:
        planned_durs = raw_durs

    color_vf = get_color_filter(grade_type=grade_preset, lut_name=lut_name)

    # 2. Render photo video segments
    timeline_segments = []
    shot_captions = []
    drift_shot_rows = []
    curr_total = 0.0

    for i, p_path in enumerate(selected_photos):
        dur = planned_durs[i]
        if curr_total + dur > max_duration + 0.5:
            break
        seg_out = tmp_dir / f"pseg_{i:02d}.mp4"
        zoom_dir = (i % 2 == 0)
        cache_key = segment_cache_key(
            "photo-trendy",
            p_path,
            {
                "duration": round(dur, 4),
                "canvas_res": canvas_res,
                "fps": render_fps,
                "color_filter": color_vf,
                "zoom_in": zoom_dir,
                "add_flash": True,
                "preview": preview,
            },
        )

        def render_segment(destination):
            render_photo_segment(
                p_path,
                duration=dur,
                out_video=destination,
                canvas_res=canvas_res,
                fps=render_fps,
                color_filter=color_vf,
                zoom_in=zoom_dir,
                add_flash=True,
                preview=preview,
            )
        segment_cache.materialize(cache_key, seg_out, render_segment)
        cap = p_path.stem.replace("_", " ")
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
            "source": {"path": str(p_path.resolve()), "start": 0.0, "end": round(dur, 3)},
        })
        curr_total += dur

    # Concatenate segments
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

    # Build Overlays
    overlay_vf = build_timeline_overlays(
        total_dur,
        shot_captions=shot_captions if black_bars else [],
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

    fade_out_st = max(0.0, total_dur - 1.2)
    overlay_vf = f"{overlay_vf},fade=t=in:st=0:d=0.8,fade=t=out:st={fade_out_st:.2f}:d=1.2"

    # Build optional shutter SFX track aligned to photo cuts
    sfx_file = resolve_audio(sfx_track, is_sfx=True) if sfx_track else None
    sfx_wav = None
    if sfx_file and Path(sfx_file).is_file():
        try:
            import scipy.io.wavfile
            snap_samples, sr = extract_audio_samples(sfx_file, sr=44100)
            total_samples = int((total_dur + 2.0) * sr)
            sfx_buffer = np.zeros(total_samples, dtype=np.float32)
            
            curr_pos = 0.0
            for dur in planned_durs[:len(timeline_segments)]:
                idx = int(curr_pos * sr)
                end_idx = min(len(sfx_buffer), idx + len(snap_samples))
                sfx_buffer[idx:end_idx] += snap_samples[:end_idx - idx] * 0.8
                curr_pos += dur
            
            sfx_buffer = np.clip(sfx_buffer, -1.0, 1.0)
            sfx_int16 = (sfx_buffer * 32767).astype(np.int16)
            sfx_wav = tmp_dir / "shutter_sfx_track.wav"
            scipy.io.wavfile.write(str(sfx_wav), sr, sfx_int16)
        except Exception as e:
            print(f"[photo_trendy_reel] SFX synthesis warning: {e}")
            sfx_wav = None

    # Audio Filter: Music track (+ optional shutter SFX) + master normalization
    if sfx_wav and sfx_wav.is_file():
        audio_vf = (
            f"[1:a]atrim=0:{total_dur:.2f},afade=t=in:st=0:d=0.8,afade=t=out:st={max(0.0, total_dur - 2.5):.2f}:d=2.5,volume=0.92[m_clean];"
            f"[2:a]atrim=0:{total_dur:.2f},volume=0.85[s_clean];"
            f"[m_clean][s_clean]amix=inputs=2:duration=first:dropout_transition=0,loudnorm=I=-16:LRA=9:TP=-1.5[aout]"
        )
        audio_inputs = ["-i", str(music_file), "-i", str(sfx_wav)]
    else:
        audio_vf = (
            f"[1:a]atrim=0:{total_dur:.2f},"
            f"afade=t=in:st=0:d=1.0,afade=t=out:st={max(0.0, total_dur - 3.0):.2f}:d=3.0,"
            f"loudnorm=I=-16:LRA=9:TP=-1.5[aout]"
        )
        audio_inputs = ["-i", str(music_file)]

    out_enc_args = preview_encoder_args() if preview else get_encoder_args(preference=accel, crf=18, is_segment=False)
    mux_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(raw_master),
    ]
    mux_cmd.extend(audio_inputs)
    mux_cmd.extend([
        "-filter_complex", f"[0:v]{overlay_vf}[vout];{audio_vf}",
        "-map", "[vout]", "-map", "[aout]",
    ])
    mux_cmd.extend(out_enc_args)
    mux_cmd.extend([
        "-c:a", "aac", "-b:a", "128k" if preview else "320k",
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
        expected_resolution=tuple(int(value) for value in canvas_res.split("x")),
    )
    finishing_manifest = None
    finishing_package_dir = kwargs.get("finishing_package_dir")
    if finishing_package_dir and not preview:
        finishing_manifest = publish_finishing_package(
            Path(finishing_package_dir),
            project_name=kwargs.get("project_name") or title,
            aspect="9:16",
            resolution=canvas_res,
            fps=render_fps,
            duration=total_dur,
            reference_mix=output_file,
            clean_master=raw_master,
            segments=timeline_segments,
            shot_rows=drift_shot_rows,
            music=Path(music_file) if music_file else None,
            ambience=Path(sfx_wav) if sfx_wav and sfx_wav.is_file() else None,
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
