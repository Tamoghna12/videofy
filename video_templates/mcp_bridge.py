"""
mcp_bridge.py - MCP Integration Bridge
Provides programmatic hooks into kinocut and claudeclip MCP tools
for metadata inspection, scene detection, and quality validation.
"""

import json
import subprocess
from fractions import Fraction
from pathlib import Path


def probe_clip_metadata(clip_path):
    """
    Probe clip metadata using ffprobe / kinocut standard JSON format.
    Returns: {width, height, fps, duration, codec, bitrate}
    """
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size,bit_rate:stream=codec_type,width,height,r_frame_rate,codec_name",
        "-of", "json", str(clip_path)
    ]
    try:
        path = Path(clip_path)
        if not path.is_file() or path.stat().st_size <= 0:
            return {"success": False, "error": f"Media file not found or empty: {path}"}
        res = json.loads(subprocess.check_output(cmd, timeout=30))
        dur = float(res.get("format", {}).get("duration", 0))
        size = int(res.get("format", {}).get("size", 0))
        streams = res.get("streams", [])
        v_stream = [s for s in streams if s.get("codec_type") == "video"]
        if v_stream:
            w = int(v_stream[0].get("width", 0))
            h = int(v_stream[0].get("height", 0))
            fps_str = v_stream[0].get("r_frame_rate", "24/1")
            fps = float(Fraction(fps_str)) if "/" in fps_str else float(fps_str)
            if w <= 0 or h <= 0 or dur <= 0 or fps <= 0:
                raise ValueError("ffprobe returned invalid media metadata")
            codec = v_stream[0].get("codec_name")
            return {
                "success": True,
                "duration": dur,
                "width": w,
                "height": h,
                "fps": fps,
                "codec": codec,
                "size_bytes": size,
                "aspect": f"{w}:{h}"
            }
    except Exception as e:
        return {"success": False, "error": str(e)}

    return {"success": False, "error": "No video stream found"}


def validate_deliverable(
    video_path,
    expected_aspect="9:16",
    min_duration=5.0,
    expected_resolution=None,
):
    """Validates that deliverable matches expected standards."""
    info = probe_clip_metadata(video_path)
    if not info.get("success"):
        return {"valid": False, "reason": info.get("error")}

    w, h = info["width"], info["height"]
    expected_dimensions = {
        "9:16": (1080, 1920),
        "16:9": (1920, 1080),
        "1:1": (1080, 1080),
        "4:5": (1080, 1350),
    }
    expected = tuple(expected_resolution) if expected_resolution else expected_dimensions.get(expected_aspect)
    if expected and (w, h) != expected:
        return {"valid": False, "reason": f"Expected {expected[0]}x{expected[1]} ({expected_aspect}), got {w}x{h}"}

    if info["duration"] < min_duration:
        return {"valid": False, "reason": f"Video too short: {info['duration']}s"}

    return {
        "valid": True,
        "duration": info["duration"],
        "resolution": f"{w}x{h}",
        "fps": info["fps"],
        "size_mb": round(info["size_bytes"] / (1024 * 1024), 2)
    }


probe_media = probe_clip_metadata


def speed_ramp(src_duration: float, speed: float = 1.0, ramp_spec=None):
    """Build a speed-ramp filter expression and output duration for a clip segment."""
    from .core.conformer import build_speed_filter

    return build_speed_filter(src_duration, speed=speed, speed_ramp=ramp_spec)


def silence_trim(clip_path, start: float = 0.0, end=None, **kwargs):
    """Detect and trim leading/trailing dead air in a clip segment."""
    from .core.silence_trim import trim_clip_silence

    return trim_clip_silence(clip_path, start=start, end=end, **kwargs)


def scene_split(clip_path, start: float = 0.0, end=None, **kwargs):
    """Detect scene cut boundaries inside a video clip segment."""
    from .core.scene_split import detect_scenes

    return detect_scenes(clip_path, start=start, end=end, **kwargs)


def platform_export(source_video, platform, output_file=None, **kwargs):
    """Transcode and reframe a rendered deliverable for a target social platform."""
    from .core.platform_export import export_for_platform

    return export_for_platform(source_video, platform, output_file=output_file, **kwargs)


