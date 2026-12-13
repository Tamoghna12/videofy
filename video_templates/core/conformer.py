"""
conformer.py - Video conforming engine
Handles 9:16 portrait and 16:9 landscape video scaling, aspect crop,
AI smart-cropping auto-framing, Ken Burns camera motion, speed ramping,
optional silence trimming, and hardware acceleration.
"""

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Mapping
from .accel import get_encoder_args
from .render_cache import preview_encoder_args


HDR_TRANSFER_FUNCTIONS = frozenset({"arib-std-b67", "smpte2084"})
VALID_HDR_TONEMAP_MODES = frozenset({"auto", "hable", "mobius", "reinhard", "none", "off"})
_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"})


SPEED_RAMP_PRESETS: dict[str, dict[str, Any]] = {
    "fast_in": {"start_speed": 2.2, "end_speed": 1.0, "curve": "ease_out"},
    "ease_out": {"start_speed": 2.2, "end_speed": 1.0, "curve": "ease_out"},
    "fast_out": {"start_speed": 1.0, "end_speed": 2.2, "curve": "ease_in"},
    "ease_in": {"start_speed": 1.0, "end_speed": 2.2, "curve": "ease_in"},
    "fast_in_out": {"start_speed": 2.4, "mid_speed": 0.9, "end_speed": 2.4, "curve": "ease_in_out"},
    "whip": {"start_speed": 2.4, "mid_speed": 0.9, "end_speed": 2.4, "curve": "ease_in_out"},
    "hero_slowmo": {"start_speed": 1.25, "mid_speed": 0.5, "end_speed": 1.25, "curve": "hero_slowmo"},
    "bullet_time": {"start_speed": 1.25, "mid_speed": 0.5, "end_speed": 1.25, "curve": "hero_slowmo"},
    "smooth_accel": {"start_speed": 1.0, "end_speed": 2.0, "curve": "linear"},
    "smooth_decel": {"start_speed": 2.0, "end_speed": 1.0, "curve": "linear"},
}

VALID_RAMP_CURVES = frozenset({
    "linear",
    "ease_in",
    "ease_out",
    "ease_in_out",
    "hero_slowmo",
    "fast_in",
    "fast_out",
    "fast_in_out",
    "whip",
    "bullet_time",
    "smooth_accel",
    "smooth_decel",
})


def _validate_speed_number(val: Any, label: str = "speed") -> float:
    if isinstance(val, bool):
        raise ValueError(f"{label} must be a number between 0.2 and 8.0, not a boolean")
    try:
        num = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a number between 0.2 and 8.0") from exc
    if not (0.2 <= num <= 8.0):
        raise ValueError(f"{label} must be between 0.2 and 8.0 (got {num})")
    return round(num, 4)


def normalize_speed_ramp(speed: Any = 1.0, speed_ramp: Any = None) -> dict[str, Any]:
    """Normalize constant `speed` and/or dynamic `speed_ramp` into a canonical ramp descriptor.

    Raises ValueError on out-of-range speeds or unknown presets/curves.
    """
    base_speed = _validate_speed_number(speed if speed is not None else 1.0, "speed")

    if speed_ramp is None or speed_ramp is False:
        return {
            "mode": "constant",
            "start_speed": base_speed,
            "mid_speed": None,
            "end_speed": base_speed,
            "effective_speed": base_speed,
            "curve": "linear",
        }

    if speed_ramp is True:
        spec_dict: Mapping[str, Any] = SPEED_RAMP_PRESETS["fast_in"]
    elif isinstance(speed_ramp, (int, float)) and not isinstance(speed_ramp, bool):
        const_val = _validate_speed_number(speed_ramp, "speed_ramp")
        return {
            "mode": "constant",
            "start_speed": const_val,
            "mid_speed": None,
            "end_speed": const_val,
            "effective_speed": const_val,
            "curve": "linear",
        }
    elif isinstance(speed_ramp, str):
        preset_key = speed_ramp.strip().casefold().replace("-", "_").replace(" ", "_")
        if preset_key not in SPEED_RAMP_PRESETS:
            raise ValueError(
                f"Unknown speed_ramp preset '{speed_ramp}'. Available: {sorted(SPEED_RAMP_PRESETS)}"
            )
        spec_dict = SPEED_RAMP_PRESETS[preset_key]
    elif isinstance(speed_ramp, Mapping):
        if speed_ramp.get("enabled", True) is False:
            return {
                "mode": "constant",
                "start_speed": base_speed,
                "mid_speed": None,
                "end_speed": base_speed,
                "effective_speed": base_speed,
                "curve": "linear",
            }
        preset_name = speed_ramp.get("preset")
        base_preset: dict[str, Any] = {}
        if preset_name is not None:
            pkey = str(preset_name).strip().casefold().replace("-", "_")
            if pkey not in SPEED_RAMP_PRESETS:
                raise ValueError(
                    f"Unknown speed_ramp preset '{preset_name}'. Available: {sorted(SPEED_RAMP_PRESETS)}"
                )
            base_preset = dict(SPEED_RAMP_PRESETS[pkey])
        merged = dict(base_preset)
        merged.update(speed_ramp)
        spec_dict = merged
    else:
        raise ValueError("speed_ramp must be a preset string, number, boolean, or mapping")

    raw_start = spec_dict.get("start_speed", spec_dict.get("from", spec_dict.get("start", base_speed)))
    raw_end = spec_dict.get("end_speed", spec_dict.get("to", spec_dict.get("end", base_speed)))
    raw_mid = spec_dict.get("mid_speed", spec_dict.get("mid"))

    start_s = _validate_speed_number(raw_start, "speed_ramp.start_speed")
    end_s = _validate_speed_number(raw_end, "speed_ramp.end_speed")
    mid_s = _validate_speed_number(raw_mid, "speed_ramp.mid_speed") if raw_mid is not None else None

    curve = str(spec_dict.get("curve", "linear")).strip().casefold().replace("-", "_")
    if curve not in VALID_RAMP_CURVES:
        raise ValueError(f"Unsupported speed_ramp.curve '{curve}'. Available: {sorted(VALID_RAMP_CURVES)}")

    if mid_s is not None and (abs(mid_s - start_s) > 1e-3 or abs(mid_s - end_s) > 1e-3):
        eff = 4.0 / ((1.0 / start_s) + (2.0 / mid_s) + (1.0 / end_s))
        return {
            "mode": "ramp_3pt",
            "start_speed": start_s,
            "mid_speed": mid_s,
            "end_speed": end_s,
            "effective_speed": round(eff, 4),
            "curve": curve,
        }

    if abs(start_s - end_s) <= 1e-3:
        return {
            "mode": "constant",
            "start_speed": start_s,
            "mid_speed": None,
            "end_speed": start_s,
            "effective_speed": start_s,
            "curve": curve,
        }

    eff = 2.0 / ((1.0 / start_s) + (1.0 / end_s))
    return {
        "mode": "ramp_2pt",
        "start_speed": start_s,
        "mid_speed": None,
        "end_speed": end_s,
        "effective_speed": round(eff, 4),
        "curve": curve,
    }


def resolve_shot_speed(shot: Any) -> tuple[float, dict[str, Any] | None, float]:
    """Extract `(base_speed, ramp_descriptor_or_None, effective_speed)` from a recipe shot."""
    if not isinstance(shot, Mapping):
        return 1.0, None, 1.0

    raw_speed = shot.get("speed", shot.get("playback_speed", 1.0))
    raw_ramp = shot.get("speed_ramp")
    desc = normalize_speed_ramp(raw_speed, raw_ramp)
    ramp_out = desc if desc["mode"] != "constant" else None
    return desc["start_speed"], ramp_out, desc["effective_speed"]


def build_speed_filter(
    src_duration: float,
    speed: Any = 1.0,
    speed_ramp: Any = None,
) -> tuple[str, float, dict[str, Any]]:
    """Build a strictly monotonic FFmpeg `setpts` filter prefix and output duration."""
    src_dur = max(0.1, float(src_duration))
    desc = normalize_speed_ramp(speed, speed_ramp)
    eff_speed = desc["effective_speed"]
    out_dur = max(0.1, src_dur / eff_speed)

    if desc["mode"] == "constant":
        if abs(eff_speed - 1.0) <= 1e-3:
            return "", out_dur, desc
        return f"setpts=(PTS-STARTPTS)/{eff_speed:.6f},", out_dur, desc

    if desc["mode"] == "ramp_2pt":
        sigma0 = 1.0 / desc["start_speed"]
        sigma1 = 1.0 / desc["end_speed"]
        half_dsigma = 0.5 * (sigma1 - sigma0)
        expr = (
            f"setpts='((T-STARTT)*({sigma0:.6f}+({half_dsigma:.6f})*clip((T-STARTT)/{src_dur:.4f},0,1)))/TB',"
        )
        return expr, out_dur, desc

    # 3-point piecewise linear slowness ramp (start_speed -> mid_speed -> end_speed)
    sigma0 = 1.0 / desc["start_speed"]
    sigmam = 1.0 / float(desc["mid_speed"])
    sigma1 = 1.0 / desc["end_speed"]
    half_dur = max(0.05, 0.5 * src_dur)
    half_dsigma1 = 0.5 * (sigmam - sigma0)
    half_dsigma2 = 0.5 * (sigma1 - sigmam)
    t_half = half_dur * 0.5 * (sigma0 + sigmam)
    expr = (
        f"setpts='(if(lte(T-STARTT,{half_dur:.4f}),"
        f"(T-STARTT)*({sigma0:.6f}+({half_dsigma1:.6f})*clip((T-STARTT)/{half_dur:.4f},0,1)),"
        f"{t_half:.6f}+((T-STARTT)-{half_dur:.4f})*({sigmam:.6f}+({half_dsigma2:.6f})*clip(((T-STARTT)-{half_dur:.4f})/{half_dur:.4f},0,1))"
        f"))/TB',"
    )
    return expr, out_dur, desc


def probe_clip_color_transfer(clip_path) -> str:
    """Return lowercased FFprobe ``color_transfer`` for video files, or ``""`` on stills/fallback."""
    p = Path(clip_path)
    if p.suffix.lower() in _IMAGE_EXTENSIONS or not p.is_file():
        return ""

    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=color_transfer",
        "-of", "csv=p=0", str(clip_path),
    ]
    try:
        out = subprocess.check_output(cmd, timeout=15)
        return out.decode("utf-8", errors="replace").strip().casefold()
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        return ""


def build_hdr_tonemap_filter(color_transfer: str | None, *, mode: str = "auto") -> str:
    """Build an FFmpeg ``zscale`` + ``tonemap`` chain converting HLG/PQ HDR video to BT.709."""
    mode_norm = str(mode or "auto").strip().casefold()
    if mode_norm in {"none", "off", "false"}:
        return ""
    if mode_norm not in VALID_HDR_TONEMAP_MODES:
        raise ValueError(f"Unknown hdr_tonemap mode '{mode}'. Valid: {sorted(VALID_HDR_TONEMAP_MODES)}")

    transfer_norm = str(color_transfer or "").strip().casefold()
    if transfer_norm not in HDR_TRANSFER_FUNCTIONS:
        return ""

    algo = "hable" if mode_norm == "auto" else mode_norm
    return (
        f"zscale=t=linear:npl=100,format=gbrpf32le,"
        f"zscale=p=bt709,tonemap=tonemap={algo}:desat=0,"
        f"zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
    )


def probe_clip_dimensions(clip_path):
    """Return display width and height from ffprobe, accounting for Display Matrix rotation."""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height:stream_side_data=rotation",
        "-of", "json", str(clip_path)
    ]
    try:
        data = json.loads(subprocess.check_output(cmd, timeout=30))
        stream = data["streams"][0]
        width = int(stream["width"])
        height = int(stream["height"])
        if width <= 0 or height <= 0:
            raise ValueError("non-positive dimensions")
        rotation = 0
        for sd in stream.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rotation = int(round(float(sd["rotation"])))
                    break
                except (TypeError, ValueError):
                    pass
        if abs(rotation) in (90, 270):
            return height, width
        return width, height
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Unable to probe video dimensions for {clip_path}: {exc}") from exc


VALID_CAMERA_MOTIONS = frozenset({
    "push_in",
    "pull_out",
    "pan_left",
    "pan_right",
    "tilt_up",
    "tilt_down",
    "none",
})


def build_camera_motion_filter(
    w: int,
    h: int,
    dur: float,
    *,
    zoom_rate: float = 0.04,
    camera_motion: str | None = "push_in",
    supersample: bool = True,
) -> str:
    """Build a smooth camera motion chain (`push_in`, `pull_out`, `pan_*`, `tilt_*`)."""
    motion = str(camera_motion or "push_in").strip().casefold().replace("-", "_")
    if motion == "none" or float(zoom_rate) <= 0.0005:
        return ""

    dur_safe = max(0.1, float(dur))
    rate = max(0.005, min(0.18, float(zoom_rate)))
    sw = w * 2 if supersample else w
    sh = h * 2 if supersample else h
    down_step = f",scale={w}:{h}:flags=lanczos" if supersample else ""

    if motion in ("pan_left", "pan_right", "tilt_up", "tilt_down"):
        pad_scale = 1.0 + max(0.05, rate * 1.45)
        ow = ((int(round(sw * pad_scale))) // 2) * 2
        oh = ((int(round(sh * pad_scale))) // 2) * 2
        if motion == "pan_left":
            x_expr = f"'(iw-ow)*(1-min(1,t/{dur_safe:.3f}))'"
            y_expr = "(ih-oh)/2"
        elif motion == "pan_right":
            x_expr = f"'(iw-ow)*min(1,t/{dur_safe:.3f})'"
            y_expr = "(ih-oh)/2"
        elif motion == "tilt_up":
            x_expr = "(iw-ow)/2"
            y_expr = f"'(ih-oh)*(1-min(1,t/{dur_safe:.3f}))'"
        else:
            x_expr = "(iw-ow)/2"
            y_expr = f"'(ih-oh)*min(1,t/{dur_safe:.3f})'"
        return (
            f"scale={ow}:{oh}:flags=lanczos,"
            f"crop={sw}:{sh}:{x_expr}:{y_expr}"
            f"{down_step}"
        )

    # push_in or pull_out
    if motion == "pull_out":
        z_expr = f"(1+{rate:.4f}*(1-min(1,t/{dur_safe:.3f})))"
    else:
        z_expr = f"(1+{rate:.4f}*min(1,t/{dur_safe:.3f}))"
    flags_part = ":flags=lanczos" if supersample else ":flags=fast_bilinear"
    return (
        f"scale=eval=frame:w='trunc({sw}*{z_expr}/2)*2':h='trunc({sh}*{z_expr}/2)*2'{flags_part},"
        f"crop={sw}:{sh}:(iw-ow)/2:(ih-oh)/2"
        f"{down_step}"
    )


def probe_clip_duration(clip_path):
    """Returns duration in seconds of video or audio file (returns 9999.0 for still images)."""
    p = Path(clip_path)
    if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}:
        return 9999.0

    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "csv=p=0", str(clip_path)
    ]
    try:
        duration = float(subprocess.check_output(cmd, timeout=30).decode().strip())
        if duration <= 0:
            raise ValueError("non-positive duration")
        return duration
    except (OSError, subprocess.SubprocessError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Unable to probe media duration for {clip_path}: {exc}") from exc


def conform_clip(
    src_path,
    start,
    end,
    out_path,
    target_res="1080x1920",
    fps=24,
    color_filter=None,
    zoom_rate=0.022,
    accel="auto",
    smart_crop=False,
    preview=False,
    speed=1.0,
    speed_ramp=None,
    silence_trim=False,
    cache_dir=None,
    camera_motion="push_in",
    optical_flow=True,
    motion_blur=True,
    hdr_tonemap="auto",
):
    """
    Conforms a video segment to target resolution with varied camera motion,
    optional 2D AI smart-crop subject tracking, constant speed or dynamic speed_ramp,
    optional optical-flow slow-mo / speed-ramp motion blur, and GPU acceleration.
    """
    w, h = [int(x) for x in target_res.split("x")]
    out_path = Path(out_path)

    # Check if input is a still photograph
    is_img = Path(src_path).suffix.lower() in [".jpg", ".jpeg", ".png", ".webp"]
    if not is_img and silence_trim:
        from .silence_trim import trim_clip_silence

        trimmed = trim_clip_silence(
            src_path,
            start=start,
            end=end,
            silence_trim=silence_trim,
            cache_dir=cache_dir,
        )
        start, end = float(trimmed["start"]), float(trimmed["end"])

    src_dur = max(0.1, float(end) - float(start))
    speed_prefix, dur, ramp_desc = build_speed_filter(src_dur, speed=speed, speed_ramp=speed_ramp)

    if is_img:
        from PIL import Image, ImageOps
        tmp_upright = out_path.parent / f"upright_{out_path.stem}.jpg"
        with Image.open(src_path) as im:
            im_fixed = ImageOps.exif_transpose(im).convert("RGB")
            im_fixed.save(tmp_upright, quality=95)
            img_w, img_h = im_fixed.size

        is_portrait_canvas = (h > w)
        is_tall_photo = (img_h >= img_w)

        if (is_portrait_canvas and is_tall_photo) or (not is_portrait_canvas and not is_tall_photo):
            # Photo aspect matches canvas orientation: full bleed with camera motion (enabled in preview at 1x)
            motion_chain = build_camera_motion_filter(
                w, h, dur,
                zoom_rate=zoom_rate,
                camera_motion=camera_motion,
                supersample=not preview,
            )
            if motion_chain:
                base_w, base_h = (w * 2, h * 2) if not preview else (w, h)
                scale_flags = ":flags=lanczos" if not preview else ":flags=fast_bilinear"
                vf = (
                    f"scale={base_w}:{base_h}:force_original_aspect_ratio=increase{scale_flags},"
                    f"crop={base_w}:{base_h}:(iw-ow)/2:(ih-oh)/2,"
                    f"{motion_chain},setsar=1"
                )
            else:
                vf = (
                    f"scale={w}:{h}:force_original_aspect_ratio=increase,"
                    f"crop={w}:{h}:(iw-ow)/2:(ih-oh)/2,setsar=1"
                )
            if color_filter:
                vf = f"{vf},{color_filter}"
            filter_spec = ["-vf", vf]
        else:
            # Aspect mismatch: aesthetic blurred backdrop + subtitle-safe sharp photo card
            card_w = (int(w * 0.92) // 2) * 2
            card_h = (int(h * 0.76) // 2) * 2
            fit_scale = min(card_w / max(1, img_w), card_h / max(1, img_h))
            fg_w = max(64, (int(img_w * fit_scale) // 2) * 2)
            fg_h = max(64, (int(img_h * fit_scale) // 2) * 2)
            safe_y_offset = int(h * 0.04)
            motion_chain = build_camera_motion_filter(
                fg_w, fg_h, dur,
                zoom_rate=zoom_rate,
                camera_motion=camera_motion,
                supersample=not preview,
            )
            if motion_chain:
                fg_base_w, fg_base_h = (fg_w * 2, fg_h * 2) if not preview else (fg_w, fg_h)
                fc = (
                    f"[0:v]split=2[in_bg][in_fg];"
                    f"[in_bg]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}:(iw-ow)/2:(ih-oh)/2,boxblur=24:3,eq=brightness=-0.16[bg];"
                    f"[in_fg]scale={fg_base_w}:{fg_base_h}:flags=lanczos,{motion_chain}[fg];"
                    f"[bg][fg]overlay=(W-w)/2:max(24\\,(H-h)/2-{safe_y_offset}),setsar=1"
                    + (f",{color_filter}" if color_filter else "")
                    + "[vfinal]"
                )
            else:
                fc = (
                    f"[0:v]split=2[in_bg][in_fg];"
                    f"[in_bg]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}:(iw-ow)/2:(ih-oh)/2,boxblur=24:3,eq=brightness=-0.16[bg];"
                    f"[in_fg]scale={card_w}:{card_h}:force_original_aspect_ratio=decrease[fg];"
                    f"[bg][fg]overlay=(W-w)/2:max(24\\,(H-h)/2-{safe_y_offset}),setsar=1"
                    + (f",{color_filter}" if color_filter else "")
                    + "[vfinal]"
                )
            filter_spec = ["-filter_complex", fc, "-map", "[vfinal]"]

        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-loop", "1", "-t", f"{dur:.3f}",
            "-i", str(tmp_upright),
        ]
        cmd.extend(filter_spec)
        cmd.extend(
            preview_encoder_args()
            if preview
            else get_encoder_args(preference=accel, crf=14, is_segment=True)
        )
        cmd.extend(["-r", str(fps), "-t", f"{dur:.3f}", "-an", str(out_path)])
        subprocess.run(cmd, check=True)
        tmp_upright.unlink(missing_ok=True)
        return out_path

    # 1. Aspect cropping & 2D AI smart-crop (horizontal for 16:9->9:16, vertical for 9:16->16:9)
    if smart_crop:
        from .smart_crop import calculate_smart_crop_2d, get_crop_filter_expression

        orig_w, orig_h = probe_clip_dimensions(src_path)
        crop_axis, focal_start, focal_end = calculate_smart_crop_2d(
            src_path, start, end, orig_w, orig_h, w, h
        )
        crop_expr = get_crop_filter_expression(
            orig_w, orig_h, w, h, focal_start, focal_end, dur, axis=crop_axis
        )
    else:
        crop_expr = f"crop={w}:{h}:(iw-ow)/2:(ih-oh)/2"

    # 2. Temporal interpolation (slow-mo < 0.78x) / speed-ramp motion smear + frame-rate conform
    eff_speed = float(ramp_desc.get("effective_speed", 1.0))
    peak_speed = max(
        float(ramp_desc.get("start_speed", 1.0)),
        float(ramp_desc.get("mid_speed") or 1.0),
        float(ramp_desc.get("end_speed", 1.0)),
    )
    min_speed = min(
        float(ramp_desc.get("start_speed", 1.0)),
        float(ramp_desc.get("mid_speed") or 1.0),
        float(ramp_desc.get("end_speed", 1.0)),
    )
    is_slowmo = min_speed < 0.78 or eff_speed < 0.80
    is_fast_ramp = peak_speed >= 1.85

    src_transfer = probe_clip_color_transfer(src_path)
    hdr_filter = build_hdr_tonemap_filter(src_transfer, mode=hdr_tonemap)
    hdr_step = f",{hdr_filter}" if hdr_filter else ""

    if preview:
        tail_temporal = f",fps={fps}"
        base_filter = (
            f"{speed_prefix}fps={fps},"
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=fast_bilinear,"
            f"{crop_expr}{hdr_step}"
        )
    else:
        # When optical-flow slow-mo is active, run speed_prefix + scale/crop first,
        # then minterpolate at target resolution for smooth 24fps intermediate frames.
        if optical_flow and is_slowmo:
            interp_step = f",minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
            pre_fps = ""
        else:
            interp_step = f",fps={fps}"
            pre_fps = f"fps={fps},"

        blur_step = ",tblend=all_mode=average:all_opacity=0.32" if (motion_blur and is_fast_ramp) else ""
        tail_temporal = f"{interp_step}{blur_step}"

        vid_motion = ""
        if zoom_rate > 0.0005 and str(camera_motion or "push_in").strip().casefold() != "none":
            vid_motion = "," + build_camera_motion_filter(
                w, h, dur, zoom_rate=zoom_rate, camera_motion=camera_motion, supersample=False
            )

        base_filter = (
            f"{speed_prefix}{pre_fps}"
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"{crop_expr}{hdr_step}{vid_motion}{tail_temporal}"
        )

    if color_filter:
        vf = f"{base_filter},{color_filter},tpad=stop_mode=clone:stop=-1"
    else:
        vf = f"{base_filter},tpad=stop_mode=clone:stop=-1"

    # 3. Hardware acceleration encoder flags (Mezzanine CRF 14 for intermediate segments)
    enc_args = preview_encoder_args() if preview else get_encoder_args(preference=accel, crf=14, is_segment=True)

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if os.name == "nt":
        cmd.extend(["-hwaccel", "d3d11va"])
    cmd.extend([
        "-ss", f"{start:.3f}",
        "-t", f"{src_dur:.3f}",
        "-i", str(src_path),
        "-t", f"{dur:.3f}",
        "-vf", vf,
        "-r", str(fps),
    ])
    cmd.extend(enc_args)
    cmd.extend(["-an", str(out_path)])

    subprocess.run(cmd, check=True)
    return out_path
