"""Multi-platform social media export profiles and atomic deliverable transcoding."""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..config import REPO_ROOT
from ..mcp_bridge import probe_clip_metadata, validate_deliverable
from .accel import get_encoder_args
from .conformer import probe_clip_dimensions, probe_clip_duration
from .render_cache import _safe_replace, _safe_unlink, preview_encoder_args
from .silence_trim import has_audio_stream


WORKSPACE_ROOT = REPO_ROOT
VALID_REFRAME_MODES = frozenset({"crop", "pad_blur", "smart_crop"})

PLATFORM_PROFILES: dict[str, dict[str, Any]] = {
    "youtube": {
        "platform": "youtube",
        "aspect": "16:9",
        "width": 1920,
        "height": 1080,
        "preview_width": 960,
        "preview_height": 540,
        "fps": 24,
        "target_lufs": -16.0,
        "audio_bitrate": "320k",
        "crf": 18,
        "max_duration": None,
        "reframe": "pad_blur",
    },
    "linkedin": {
        "platform": "linkedin",
        "aspect": "16:9",
        "width": 1920,
        "height": 1080,
        "preview_width": 960,
        "preview_height": 540,
        "fps": 24,
        "target_lufs": -16.0,
        "audio_bitrate": "256k",
        "crf": 19,
        "max_duration": 600.0,
        "reframe": "pad_blur",
    },
    "instagram_reels": {
        "platform": "instagram_reels",
        "aspect": "9:16",
        "width": 1080,
        "height": 1920,
        "preview_width": 540,
        "preview_height": 960,
        "fps": 24,
        "target_lufs": -14.0,
        "audio_bitrate": "256k",
        "crf": 19,
        "max_duration": 90.0,
        "reframe": "crop",
    },
    "tiktok": {
        "platform": "tiktok",
        "aspect": "9:16",
        "width": 1080,
        "height": 1920,
        "preview_width": 540,
        "preview_height": 960,
        "fps": 24,
        "target_lufs": -14.0,
        "audio_bitrate": "256k",
        "crf": 19,
        "max_duration": 180.0,
        "reframe": "crop",
    },
    "youtube_shorts": {
        "platform": "youtube_shorts",
        "aspect": "9:16",
        "width": 1080,
        "height": 1920,
        "preview_width": 540,
        "preview_height": 960,
        "fps": 24,
        "target_lufs": -14.0,
        "audio_bitrate": "256k",
        "crf": 19,
        "max_duration": 180.0,
        "reframe": "crop",
    },
    "instagram_feed": {
        "platform": "instagram_feed",
        "aspect": "4:5",
        "width": 1080,
        "height": 1350,
        "preview_width": 540,
        "preview_height": 676,
        "fps": 24,
        "target_lufs": -14.0,
        "audio_bitrate": "256k",
        "crf": 19,
        "max_duration": 60.0,
        "reframe": "pad_blur",
    },
    "square": {
        "platform": "square",
        "aspect": "1:1",
        "width": 1080,
        "height": 1080,
        "preview_width": 540,
        "preview_height": 540,
        "fps": 24,
        "target_lufs": -16.0,
        "audio_bitrate": "256k",
        "crf": 19,
        "max_duration": 60.0,
        "reframe": "crop",
    },
}

PLATFORM_ALIASES: dict[str, str] = {
    "yt": "youtube",
    "youtube_16x9": "youtube",
    "reels": "instagram_reels",
    "ig_reels": "instagram_reels",
    "instagram": "instagram_reels",
    "shorts": "youtube_shorts",
    "yt_shorts": "youtube_shorts",
    "ig_feed": "instagram_feed",
    "instagram_square": "square",
    "1:1": "square",
    "4:5": "instagram_feed",
}


def resolve_platform_profile(name: str) -> dict[str, Any]:
    """Return a copy of the canonical platform profile for `name`."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Platform name must be a non-empty string")
    key = name.strip().casefold().replace("-", "_").replace(" ", "_")
    canonical = PLATFORM_ALIASES.get(key, key)
    if canonical not in PLATFORM_PROFILES:
        available = sorted(PLATFORM_PROFILES.keys())
        raise ValueError(f"Unknown export platform '{name}'. Available: {available}")
    return dict(PLATFORM_PROFILES[canonical])


def normalize_platform_export_config(spec: Any) -> list[dict[str, Any]]:
    """Normalize a recipe or CLI `platform_export` specification into export jobs.

    Raises ValueError on invalid platform names or options.
    """
    if spec is None or spec is False or spec == [] or spec == "":
        return []

    default_output_dir: str | None = None
    default_reframe: str | None = None
    items: list[Any] = []

    if isinstance(spec, str):
        items = [part.strip() for part in spec.split(",") if part.strip()]
    elif isinstance(spec, Mapping):
        if "platforms" in spec or "targets" in spec:
            raw_list = spec.get("platforms") if "platforms" in spec else spec.get("targets")
            if not isinstance(raw_list, (list, tuple)) or not raw_list:
                raise ValueError("platform_export.platforms must be a non-empty list")
            items = list(raw_list)
            if spec.get("output_dir"):
                default_output_dir = str(spec["output_dir"]).strip()
            if spec.get("reframe"):
                default_reframe = str(spec["reframe"]).strip().casefold()
        elif "platform" in spec or "name" in spec:
            items = [spec]
        else:
            raise ValueError("platform_export mapping must define 'platforms' or 'platform'")
    elif isinstance(spec, Sequence) and not isinstance(spec, (bytes, bytearray)):
        items = list(spec)
    else:
        raise ValueError("platform_export must be a platform name, list of platforms, or mapping")

    if default_reframe is not None and default_reframe not in VALID_REFRAME_MODES:
        raise ValueError(f"platform_export.reframe must be one of {sorted(VALID_REFRAME_MODES)}")

    normalized: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str | None]] = set()

    for entry in items:
        if isinstance(entry, str):
            profile = resolve_platform_profile(entry)
            if default_reframe:
                profile["reframe"] = default_reframe
            if default_output_dir:
                profile["output_dir"] = default_output_dir
            output_override = None
        elif isinstance(entry, Mapping):
            raw_name = entry.get("platform") or entry.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise ValueError("Each platform_export entry mapping must specify 'platform'")
            profile = resolve_platform_profile(raw_name)
            reframe = str(entry.get("reframe") or default_reframe or profile["reframe"]).strip().casefold()
            if reframe not in VALID_REFRAME_MODES:
                raise ValueError(f"Invalid reframe mode '{reframe}'. Available: {sorted(VALID_REFRAME_MODES)}")
            profile["reframe"] = reframe
            if entry.get("max_duration") is not None:
                try:
                    max_dur = float(entry["max_duration"])
                    if isinstance(entry["max_duration"], bool) or max_dur <= 0:
                        raise ValueError
                    profile["max_duration"] = max_dur
                except (TypeError, ValueError) as exc:
                    raise ValueError("platform_export max_duration must be a positive number") from exc
            output_override = str(entry["output_file"]).strip() if entry.get("output_file") else None
            out_dir = entry.get("output_dir") or default_output_dir
            if out_dir:
                profile["output_dir"] = str(out_dir).strip()
        else:
            raise ValueError("Each platform_export item must be a string or mapping")

        if output_override:
            profile["output_file"] = output_override
        dedup_key = (profile["platform"], profile.get("output_file"))
        if dedup_key not in seen_keys:
            seen_keys.add(dedup_key)
            normalized.append(profile)

    return normalized


def default_platform_output_path(
    source_video: Path,
    platform: str,
    *,
    output_dir: Path | None = None,
    preview: bool = False,
) -> Path:
    """Build the default output file path for a platform deliverable."""
    stem = source_video.stem
    if stem.endswith(".preview"):
        stem = stem[: -len(".preview")]
    suffix = source_video.suffix or ".mp4"
    target_dir = output_dir if output_dir is not None else source_video.parent
    tag = f"{stem}.{platform}.preview{suffix}" if preview else f"{stem}.{platform}{suffix}"
    return target_dir / tag


def export_for_platform(
    source_video: Path | str,
    platform: str | Mapping[str, Any],
    output_file: Path | str | None = None,
    *,
    reframe: str | None = None,
    accel: str = "auto",
    preview: bool = False,
    smart_crop: bool = False,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Transcode and reframe a rendered master video for a specific target social platform."""
    src_path = Path(source_video).resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"Source video for platform export not found: {src_path}")

    if isinstance(platform, Mapping):
        jobs = normalize_platform_export_config(platform)
        if not jobs:
            raise ValueError("Empty platform export specification")
        profile = jobs[0]
    else:
        profile = resolve_platform_profile(platform)

    if reframe is not None:
        reframe_norm = reframe.strip().casefold()
        if reframe_norm not in VALID_REFRAME_MODES:
            raise ValueError(f"Invalid reframe mode '{reframe}'. Available: {sorted(VALID_REFRAME_MODES)}")
        profile["reframe"] = reframe_norm
    elif smart_crop and profile["reframe"] == "crop":
        profile["reframe"] = "smart_crop"

    def _resolve_export_path(raw: str | Path) -> Path:
        cand = Path(raw)
        if cand.is_absolute():
            return cand
        if base_dir is not None and (base_dir / cand).exists():
            return (base_dir / cand).resolve()
        return ((base_dir or WORKSPACE_ROOT) / cand).resolve()

    out_path: Path
    if output_file is not None:
        out_path = _resolve_export_path(output_file)
    elif profile.get("output_file"):
        out_path = _resolve_export_path(profile["output_file"])
    else:
        out_dir_val = profile.get("output_dir")
        resolved_dir = _resolve_export_path(out_dir_val) if out_dir_val else None
        out_path = default_platform_output_path(
            src_path,
            profile["platform"],
            output_dir=resolved_dir,
            preview=preview,
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    target_w = int(profile["preview_width"] if preview else profile["width"])
    target_h = int(profile["preview_height"] if preview else profile["height"])
    target_fps = 18 if preview else int(profile["fps"])

    src_w, src_h = probe_clip_dimensions(src_path)
    src_dur = probe_clip_duration(src_path)
    max_dur = profile.get("max_duration")
    export_dur = min(src_dur, float(max_dur)) if max_dur else src_dur

    same_aspect = abs((src_w / src_h) - (target_w / target_h)) < 0.03
    reframe_mode = profile["reframe"]

    filter_spec: list[str]
    if same_aspect:
        scale_flags = "fast_bilinear" if preview else "lanczos"
        vf = f"fps={target_fps},scale={target_w}:{target_h}:flags={scale_flags}"
        filter_spec = ["-vf", vf]
    elif reframe_mode == "pad_blur":
        fc = (
            f"[0:v]fps={target_fps},split=2[bg_in][fg_in];"
            f"[bg_in]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h}:(iw-ow)/2:(ih-oh)/2,boxblur=24:3,eq=brightness=-0.14[bg];"
            f"[fg_in]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2[vout]"
        )
        filter_spec = ["-filter_complex", fc, "-map", "[vout]"]
    else:
        if reframe_mode == "smart_crop":
            from .smart_crop import calculate_smart_crop, get_crop_filter_expression

            focal_start, focal_end = calculate_smart_crop(
                src_path, 0.0, export_dur, src_w, src_h, target_w, target_h
            )
            crop_expr = get_crop_filter_expression(
                src_w, src_h, target_w, target_h, focal_start, focal_end, export_dur
            )
        else:
            crop_expr = f"crop={target_w}:{target_h}:(iw-ow)/2:(ih-oh)/2"
        scale_flags = ":flags=fast_bilinear" if preview else ""
        vf = (
            f"fps={target_fps},"
            f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase{scale_flags},"
            f"{crop_expr}"
        )
        filter_spec = ["-vf", vf]

    has_audio = has_audio_stream(src_path)
    enc_args = (
        preview_encoder_args()
        if preview
        else get_encoder_args(preference=accel, crf=int(profile["crf"]), is_segment=False)
    )

    staging = out_path.with_name(f".{out_path.stem}.{uuid.uuid4().hex}.partial{out_path.suffix or '.mp4'}")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src_path)]
    cmd.extend(filter_spec)
    if has_audio:
        if "-filter_complex" in filter_spec:
            cmd.extend(["-map", "0:a:0"])
        target_lufs = float(profile["target_lufs"])
        cmd.extend([
            "-af",
            f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11",
            "-c:a",
            "aac",
            "-b:a",
            "128k" if preview else str(profile["audio_bitrate"]),
        ])
    else:
        cmd.append("-an")

    cmd.extend(enc_args)
    cmd.extend([
        "-r",
        str(target_fps),
        "-movflags",
        "+faststart",
        "-t",
        f"{export_dur:.3f}",
        str(staging),
    ])

    try:
        subprocess.run(cmd, check=True, timeout=300)
        qc = validate_deliverable(
            staging,
            expected_aspect=profile["aspect"],
            min_duration=min(1.0, export_dur * 0.8),
            expected_resolution=(target_w, target_h),
        )
        if not qc.get("valid", False):
            raise RuntimeError(
                f"Platform export '{profile['platform']}' failed QC: {qc.get('reason', 'unknown')}"
            )
        _safe_replace(staging, out_path)
    finally:
        _safe_unlink(staging)

    meta = probe_clip_metadata(out_path)
    return {
        "platform": profile["platform"],
        "aspect": profile["aspect"],
        "resolution": f"{target_w}x{target_h}",
        "target_lufs": profile["target_lufs"],
        "reframe": reframe_mode,
        "output_file": str(out_path),
        "duration": meta.get("duration", round(export_dur, 2)),
        "qc_validation": qc,
    }


def run_platform_exports(
    source_video: Path | str,
    export_spec: Any,
    *,
    base_dir: Path | None = None,
    accel: str = "auto",
    preview: bool = False,
    smart_crop: bool = False,
) -> list[dict[str, Any]]:
    """Run all configured platform exports for a rendered master deliverable."""
    jobs = normalize_platform_export_config(export_spec)
    if not jobs:
        return []

    results: list[dict[str, Any]] = []
    for job in jobs:
        res = export_for_platform(
            source_video,
            job,
            accel=accel,
            preview=preview,
            smart_crop=smart_crop,
            base_dir=base_dir,
        )
        results.append(res)
    return results

