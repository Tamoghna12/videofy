"""
grading.py - Color Grading and LUT Resolver
Resolves 3D LUT cubes and provides calibrated tone curves
for video and photo conforming.
"""

from pathlib import Path

from ..config import REPO_ROOT, get_config

WORKSPACE_DIR = REPO_ROOT
LUTS_DIR = WORKSPACE_DIR / "assets" / "luts"


PRESET_GRADES = {
    "odyssey": (
        "curves=master='0/0 0.15/0.17 0.5/0.53 0.85/0.87 1/0.98',"
        "colorbalance=rs=-0.01:gs=0.0:bs=0.02:rm=0.0:gm=0.01:bm=0.02:rh=0.0:gh=0.0:bh=0.01,"
        "eq=contrast=1.06:brightness=0.01:saturation=1.08:gamma=1.02,"
        "cas=0.30"
    ),
    "summer_vibrant": "eq=contrast=1.06:brightness=0.03:saturation=1.14:gamma=1.04,curves=master='0/0.02 0.5/0.52 1/1'",
    "culinary_warm": "eq=contrast=1.06:brightness=0.03:saturation=1.08:gamma=1.06,curves=master='0/0.02 0.5/0.52 1/1'",
    "clean_landscape": "curves=master='0/0.04 0.2/0.30 0.5/0.56 0.8/0.82 1/0.97',eq=contrast=1.03:brightness=0.035:gamma=1.14:saturation=1.10",
    "talking_head_studio": (
        "curves=master='0/0.00 0.18/0.13 0.50/0.46 0.82/0.78 1/0.94',"
        "colorbalance=rs=-0.01:gs=0.00:bs=0.02:rm=0.03:gm=0.01:bm=-0.02:rh=0.02:gh=0.00:bh=-0.02,"
        "eq=contrast=1.12:brightness=-0.03:saturation=1.08:gamma=0.96,"
        "cas=0.28,"
        "vignette=PI/6.5"
    ),
    "editorial_natural": (
        "curves=master='0/0.02 0.16/0.14 0.50/0.50 0.84/0.83 1/0.96':"
        "red='0/0.00 0.25/0.24 0.50/0.50 0.75/0.76 1/0.98':"
        "blue='0/0.02 0.25/0.26 0.50/0.50 0.75/0.74 1/0.96',"
        "colorbalance=rs=-0.01:gs=0.00:bs=0.02:rm=0.01:gm=0.00:bm=-0.01:rh=0.01:gh=0.00:bh=-0.01,"
        "eq=contrast=1.05:brightness=0.00:saturation=0.90:gamma=1.00,"
        "cas=0.18"
    ),
    "himalayan_cinema": (
        "curves=master='0/0 0.15/0.12 0.48/0.47 0.78/0.79 0.92/0.90 1/0.96':"
        "red='0/0 0.30/0.29 0.70/0.71 1/0.98':"
        "green='0/0 0.30/0.29 0.70/0.70 1/0.97':"
        "blue='0/0 0.25/0.24 0.50/0.48 0.75/0.72 1/0.94',"
        "colorbalance=rs=0.01:gs=0.00:bs=0.00:rm=0.02:gm=0.01:bm=-0.01:rh=0.03:gh=0.01:bh=-0.02,"
        "eq=contrast=1.07:brightness=-0.01:saturation=0.96:gamma=1.01,"
        "cas=0.20"
    ),
    "bright_landscape": "curves=master='0/0.05 0.25/0.38 0.5/0.62 0.75/0.86 1/1',eq=contrast=1.03:brightness=0.06:gamma=1.20:saturation=1.16",
    "moody_contrast": "eq=contrast=1.12:brightness=-0.02:saturation=0.92:gamma=0.98,curves=master='0/0 0.25/0.22 0.75/0.78 1/1'",
    "interstellar": (
        "curves=master='0/0.01 0.15/0.13 0.5/0.50 0.85/0.88 1/0.97':"
        "red='0/0 0.2/0.18 0.5/0.50 0.8/0.83 1/1':"
        "blue='0/0.03 0.2/0.22 0.5/0.49 0.8/0.78 1/0.94',"
        "colorbalance=rs=-0.02:gs=0.00:bs=0.03:rm=0.01:gm=0.00:bm=-0.01:rh=0.03:gh=0.01:bh=-0.02,"
        "eq=contrast=1.10:brightness=0.01:saturation=0.96:gamma=1.02,"
        "cas=0.25"
    ),
    "christmas_warmth": (
        "curves=master='0/0.02 0.2/0.19 0.5/0.52 0.8/0.85 1/0.98':"
        "red='0/0.01 0.25/0.24 0.5/0.53 0.75/0.80 1/1':"
        "blue='0/0.01 0.25/0.22 0.5/0.48 0.75/0.72 1/0.92',"
        "colorbalance=rs=0.03:gs=0.01:bs=-0.03:rm=0.04:gm=0.01:bm=-0.03:rh=0.03:gh=0.01:bh=-0.02,"
        "eq=contrast=1.08:brightness=0.01:saturation=1.06:gamma=1.03,"
        "cas=0.25"
    ),
    "summer_radiance": (
        "curves=master='0/0.02 0.2/0.22 0.5/0.54 0.8/0.84 1/0.98':"
        "red='0/0 0.3/0.32 0.7/0.73 1/1':"
        "green='0/0 0.3/0.31 0.7/0.72 1/1':"
        "blue='0/0.02 0.3/0.28 0.7/0.67 1/0.95',"
        "colorbalance=rs=0.02:gs=0.01:bs=-0.02:rm=0.02:gm=0.02:bm=-0.03:rh=0.01:gh=0.01:bh=-0.02,"
        "eq=contrast=1.06:brightness=0.03:saturation=1.14:gamma=1.04,"
        "cas=0.25"
    ),
    "maritime_film": (
        "curves=master='0/0.02 0.2/0.20 0.5/0.52 0.8/0.85 1/0.98':"
        "red='0/0 0.25/0.24 0.5/0.52 0.75/0.78 1/1':"
        "green='0/0 0.25/0.26 0.5/0.51 0.75/0.74 1/1':"
        "blue='0/0.03 0.25/0.28 0.5/0.49 0.75/0.72 1/0.94',"
        "colorbalance=rs=-0.02:gs=0.01:bs=0.03:rm=0.03:gm=0.01:bm=-0.02:rh=0.02:gh=0.01:bh=-0.02,"
        "eq=contrast=1.12:brightness=0.02:saturation=1.10:gamma=1.02,"
        "cas=0.25"
    ),
    "autumn_halloween": (
        "curves=master='0/0.01 0.18/0.15 0.50/0.52 0.82/0.84 1/0.96':"
        "red='0/0.00 0.22/0.22 0.50/0.56 0.78/0.84 1/0.99':"
        "green='0/0.00 0.25/0.23 0.50/0.50 0.78/0.77 1/0.95':"
        "blue='0/0.02 0.25/0.24 0.50/0.44 0.78/0.68 1/0.88',"
        "colorbalance=rs=0.04:gs=-0.01:bs=-0.04:rm=0.08:gm=0.02:bm=-0.07:rh=0.05:gh=0.02:bh=-0.05,"
        "eq=contrast=1.12:brightness=0.00:saturation=1.20:gamma=0.98,"
        "cas=0.30"
    ),
    "warm_cinema": (
        "curves=master='0/0.02 0.20/0.18 0.50/0.52 0.80/0.84 1/0.97':"
        "red='0/0.00 0.25/0.25 0.50/0.54 0.75/0.80 1/0.99':"
        "blue='0/0.02 0.25/0.23 0.50/0.46 0.75/0.71 1/0.91',"
        "colorbalance=rs=0.03:gs=0.00:bs=-0.03:rm=0.05:gm=0.01:bm=-0.04:rh=0.04:gh=0.01:bh=-0.03,"
        "eq=contrast=1.09:brightness=0.01:saturation=1.12:gamma=1.01,"
        "cas=0.25"
    ),
    "moody_teal_orange": (
        "curves=master='0/0.01 0.20/0.16 0.50/0.51 0.80/0.85 1/0.97':"
        "red='0/0.00 0.25/0.21 0.50/0.54 0.75/0.82 1/0.99':"
        "blue='0/0.03 0.25/0.28 0.50/0.46 0.75/0.69 1/0.90',"
        "colorbalance=rs=-0.04:gs=0.01:bs=0.05:rm=0.06:gm=0.01:bm=-0.05:rh=0.05:gh=0.01:bh=-0.04,"
        "eq=contrast=1.14:brightness=-0.01:saturation=1.14:gamma=0.98,"
        "cas=0.28"
    ),
    "portra_portrait": (
        "curves=master='0/0.02 0.20/0.21 0.50/0.53 0.82/0.85 1/0.98':"
        "red='0/0.01 0.25/0.26 0.50/0.52 0.75/0.78 1/0.99':"
        "blue='0/0.02 0.25/0.24 0.50/0.49 0.75/0.73 1/0.95',"
        "colorbalance=rs=0.01:gs=0.00:bs=-0.01:rm=0.03:gm=0.01:bm=-0.02:rh=0.02:gh=0.01:bh=-0.02,"
        "eq=contrast=1.05:brightness=0.015:saturation=1.06:gamma=1.03,"
        "cas=0.22"
    ),
    "velvia_botanical": (
        "curves=master='0/0.01 0.20/0.19 0.50/0.53 0.80/0.85 1/0.98':"
        "red='0/0.00 0.30/0.31 0.70/0.73 1/0.99':"
        "green='0/0.00 0.28/0.30 0.68/0.72 1/0.99':"
        "blue='0/0.02 0.30/0.29 0.70/0.69 1/0.96',"
        "colorbalance=rs=-0.01:gs=0.02:bs=-0.01:rm=0.01:gm=0.03:bm=-0.02:rh=0.01:gh=0.01:bh=-0.01,"
        "eq=contrast=1.08:brightness=0.02:saturation=1.16:gamma=1.02,"
        "cas=0.28"
    ),
    "classic_chrome_street": (
        "curves=master='0/0.02 0.20/0.18 0.50/0.51 0.80/0.84 1/0.97':"
        "red='0/0.00 0.25/0.24 0.50/0.52 0.75/0.77 1/0.98':"
        "blue='0/0.02 0.25/0.26 0.50/0.49 0.75/0.72 1/0.93',"
        "colorbalance=rs=-0.02:gs=0.00:bs=0.02:rm=0.02:gm=0.01:bm=-0.02:rh=0.02:gh=0.01:bh=-0.02,"
        "eq=contrast=1.11:brightness=0.01:saturation=1.04:gamma=1.01,"
        "cas=0.30"
    ),
    "cinestill_night": (
        "curves=master='0/0.01 0.18/0.15 0.50/0.52 0.82/0.86 1/0.98':"
        "red='0/0.00 0.25/0.22 0.50/0.54 0.78/0.83 1/1.00':"
        "blue='0/0.03 0.25/0.29 0.50/0.48 0.78/0.72 1/0.92',"
        "colorbalance=rs=-0.04:gs=0.01:bs=0.05:rm=0.04:gm=0.01:bm=-0.03:rh=0.05:gh=0.01:bh=-0.04,"
        "eq=contrast=1.12:brightness=0.01:saturation=1.10:gamma=1.02,"
        "cas=0.24"
    ),
    "kodak_gold_hour": (
        "curves=master='0/0.02 0.20/0.19 0.50/0.53 0.80/0.85 1/0.98':"
        "red='0/0.00 0.25/0.26 0.50/0.56 0.75/0.82 1/1.00':"
        "blue='0/0.02 0.25/0.23 0.50/0.45 0.75/0.69 1/0.90',"
        "colorbalance=rs=0.03:gs=0.00:bs=-0.03:rm=0.06:gm=0.02:bm=-0.05:rh=0.04:gh=0.02:bh=-0.04,"
        "eq=contrast=1.09:brightness=0.015:saturation=1.14:gamma=1.01,"
        "cas=0.26"
    ),
    "bistro_indoor": (
        "curves=master='0/0.02 0.20/0.21 0.50/0.53 0.80/0.85 1/0.98':"
        "red='0/0.01 0.25/0.26 0.50/0.53 0.75/0.79 1/0.99':"
        "blue='0/0.01 0.25/0.24 0.50/0.48 0.75/0.73 1/0.95',"
        "colorbalance=rs=0.02:gs=0.01:bs=-0.02:rm=0.03:gm=0.01:bm=-0.03:rh=0.02:gh=0.01:bh=-0.01,"
        "eq=contrast=1.07:brightness=0.02:saturation=1.08:gamma=1.04,"
        "cas=0.26"
    ),
    "leica_telephoto": (
        "curves=master='0/0.01 0.20/0.17 0.50/0.52 0.80/0.86 1/0.98':"
        "red='0/0.00 0.25/0.24 0.50/0.52 0.75/0.79 1/0.99':"
        "blue='0/0.02 0.25/0.25 0.50/0.49 0.75/0.74 1/0.95',"
        "colorbalance=rs=-0.01:gs=0.00:bs=0.02:rm=0.02:gm=0.01:bm=-0.02:rh=0.02:gh=0.01:bh=-0.01,"
        "eq=contrast=1.14:brightness=0.01:saturation=1.09:gamma=1.01,"
        "cas=0.35"
    ),
}

PHOTOGRAPHY_LUTS = {
    "portra_portrait": "Portra_400_Natural_Portrait.cube",
    "velvia_botanical": "Velvia_50_Botanical_Daylight.cube",
    "classic_chrome_street": "Classic_Chrome_Architectural.cube",
    "cinestill_night": "CineStill_800T_Night_Halation.cube",
    "kodak_gold_hour": "Kodak_Gold_200_Golden_Hour.cube",
    "bistro_indoor": "Bistro_Warm_Indoor_Clean.cube",
    "culinary_warm": "Bistro_Warm_Indoor_Clean.cube",
    "leica_telephoto": "Leica_Telephoto_Dehaze.cube",
    "maritime_film": "Classic_Chrome_Architectural.cube",
    "summer_radiance": "Velvia_50_Botanical_Daylight.cube",
    "autumn_halloween": "Kodak_Gold_200_Golden_Hour.cube",
    "moody_teal_orange": "CineStill_800T_Night_Halation.cube",
    "warm_cinema": "Classic_Chrome_Architectural.cube",
}


def resolve_lut(lut_name_or_path, grade_type=None):
    """Resolve a LUT by full path, relative path, partial match, or 'auto' preset mapping."""
    if not lut_name_or_path:
        return None
    if str(lut_name_or_path).strip().casefold() == "auto":
        mapped = PHOTOGRAPHY_LUTS.get(grade_type or "")
        if not mapped:
            return None
        lut_name_or_path = mapped
    p = Path(lut_name_or_path)
    if p.is_file():
        return p.resolve()
    for candidate_dir in (get_config().luts_dir, LUTS_DIR):
        if candidate_dir.exists():
            matches = list(candidate_dir.glob(f"**/*{lut_name_or_path}*"))
            if matches:
                return matches[0].resolve()
    return None


def get_color_filter(grade_type="summer_vibrant", lut_name=None):
    """
    Returns the FFmpeg video filter snippet for color grading.
    Provides calibrated tone curves, color balance and filmic color rendering.
    """
    if isinstance(grade_type, str) and grade_type.strip().casefold() in {"none", "off", "passthrough", "raw"}:
        return ""
    if grade_type == "odyssey":
        return PRESET_GRADES["odyssey"]

    is_auto_lut = isinstance(lut_name, str) and lut_name.strip().casefold() == "auto"
    lut_file = resolve_lut(lut_name, grade_type=grade_type)
    if lut_file:
        escaped_path = lut_file.as_posix().replace(":", "\\:")
        lut_filter = f"lut3d=file='{escaped_path}'"
        if is_auto_lut:
            # Auto-matched .cube stocks are self-contained film emulations; add light micro-sharpening only
            return f"{lut_filter},cas=0.22"
        if grade_type and grade_type in PRESET_GRADES and grade_type != "clean_landscape":
            return f"{lut_filter},{PRESET_GRADES[grade_type]}"
        return lut_filter

    if grade_type in PRESET_GRADES:
        return PRESET_GRADES[grade_type]

    return "eq=contrast=1.04:brightness=0.02:saturation=1.05"


def build_cinema_finish_filter(vignette: float = 0.0, film_grain: float = 0.0) -> str:
    """Build subtle linear filmic finish: optical edge vignette and organic 35mm grain."""
    parts: list[str] = []
    v_val = float(vignette or 0.0)
    if v_val > 0.01:
        v_norm = max(0.05, min(1.0, v_val))
        # FFmpeg vignette lens angle (radians): 0.30 is subtle corner falloff, ~0.58 is moody
        angle = 0.26 + 0.32 * v_norm
        parts.append(f"vignette=angle={angle:.3f}")
    g_val = float(film_grain or 0.0)
    if g_val > 0.05:
        strength = max(0.8, min(12.0, g_val))
        parts.append(f"noise=c0s={strength:.1f}:c0f=t+u")
    return ",".join(parts)


_COLOR_PROFILE_CACHE: dict[tuple[str, float, float], dict[str, float]] = {}


def analyze_clip_color_profile(media_path, start: float = 0.0, end: float | None = None) -> dict[str, float]:
    """Analyze a photo or video clip's luminance percentiles and RGB color balance.

    Returns a dictionary with normalized [0..1] metrics:
      - p5, p50, p95: 5th, 50th (median), and 95th luminance percentiles
      - highlight_clip: fraction of pixels above 0.94 luma
      - r_g_ratio, b_g_ratio: channel balance ratios relative to green
    """
    import numpy as np

    p = Path(media_path)
    cache_key = (str(p.resolve()) if p.exists() else str(p), round(float(start), 2), round(float(end or 0.0), 2))
    if cache_key in _COLOR_PROFILE_CACHE:
        return _COLOR_PROFILE_CACHE[cache_key]

    default_profile = {
        "p5": 0.08,
        "p50": 0.46,
        "p95": 0.88,
        "highlight_clip": 0.01,
        "r_g_ratio": 1.0,
        "b_g_ratio": 1.0,
    }
    if not p.exists():
        return default_profile

    frames_rgb: list[np.ndarray] = []
    try:
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            from PIL import Image, ImageOps
            with Image.open(p) as im:
                small = ImageOps.exif_transpose(im).convert("RGB").resize((160, 90))
                frames_rgb.append(np.asarray(small, dtype=np.float32) / 255.0)
        else:
            import cv2
            cap = cv2.VideoCapture(str(p))
            if cap.isOpened():
                fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
                total_f = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
                dur = total_f / fps if fps > 0 else 5.0
                s_t = max(0.0, float(start))
                e_t = min(dur, float(end)) if end is not None else dur
                if e_t <= s_t:
                    e_t = s_t + min(3.0, max(0.5, dur - s_t))
                sample_times = [s_t + (e_t - s_t) * frac for frac in (0.2, 0.5, 0.8)]
                for t_sec in sample_times:
                    cap.set(cv2.CAP_PROP_POS_MSEC, t_sec * 1000.0)
                    ok, bgr = cap.read()
                    if ok and bgr is not None:
                        small = cv2.resize(bgr, (160, 90), interpolation=cv2.INTER_AREA)
                        rgb = small[:, :, ::-1].astype(np.float32) / 255.0
                        frames_rgb.append(rgb)
                cap.release()
    except Exception:
        return default_profile

    if not frames_rgb:
        return default_profile

    stack = np.stack(frames_rgb, axis=0)
    luma = 0.2126 * stack[..., 0] + 0.7152 * stack[..., 1] + 0.0722 * stack[..., 2]
    p5, p50, p95 = [float(x) for x in np.percentile(luma, [5, 50, 95])]
    highlight_clip = float(np.mean(luma > 0.94))

    g_mean = max(1e-4, float(np.mean(stack[..., 1])))
    r_mean = float(np.mean(stack[..., 0]))
    b_mean = float(np.mean(stack[..., 2]))
    r_g_ratio = r_mean / g_mean
    b_g_ratio = b_mean / g_mean
    shadow_crush = float(np.mean(luma < 0.14))
    g_cast = g_mean / max(1e-4, 0.5 * (r_mean + b_mean))

    profile = {
        "p5": round(p5, 4),
        "p50": round(p50, 4),
        "p95": round(p95, 4),
        "highlight_clip": round(highlight_clip, 4),
        "shadow_crush": round(shadow_crush, 4),
        "r_g_ratio": round(r_g_ratio, 4),
        "b_g_ratio": round(b_g_ratio, 4),
        "g_cast": round(g_cast, 4),
    }
    _COLOR_PROFILE_CACHE[cache_key] = profile
    return profile


def compute_adaptive_normalization_filter(
    profile_or_path,
    start: float = 0.0,
    end: float | None = None,
) -> str:
    """Stage 1 Technical Normalization: balance exposure, backlit DR, and WB cast.

    Protects clipped highlights on bright beach/sky clips, recovers crushed foreground
    silhouettes on backlit sunset shots, and balances white-balance casts before Stage 2.
    """
    if isinstance(profile_or_path, dict):
        prof = profile_or_path
    else:
        prof = analyze_clip_color_profile(profile_or_path, start=start, end=end)

    p50 = float(prof.get("p50", 0.46))
    p95 = float(prof.get("p95", 0.88))
    p5 = float(prof.get("p5", 0.08))
    highlight_clip = float(prof.get("highlight_clip", 0.01))
    shadow_crush = float(prof.get("shadow_crush", 0.05))
    r_g = float(prof.get("r_g_ratio", 1.0))
    b_g = float(prof.get("b_g_ratio", 1.0))
    g_cast = float(prof.get("g_cast", 1.0))

    filters: list[str] = []

    # 0. Backlit High-Dynamic-Range recovery (bright sky + crushed dark foreground silhouette)
    if highlight_clip > 0.08 and shadow_crush > 0.18:
        filters.append("curves=master='0/0.04 0.18/0.27 0.50/0.54 0.84/0.83 1/0.96'")

    # 1. Midtone & highlight exposure normalization towards target median luma ~0.46
    brightness_adj = 0.0
    gamma_adj = 1.0
    contrast_adj = 1.0

    if p50 > 0.56 or p95 > 0.93:
        # Overexposed / hot highlights: gently pull down brightness and gamma
        excess = max(0.0, p50 - 0.50)
        brightness_adj = max(-0.06, -round(excess * 0.22 + (0.02 if p95 > 0.95 else 0.0), 3))
        gamma_adj = max(0.90, round(1.0 - excess * 0.35, 3))
    elif p50 < 0.36:
        # Underexposed / dark shadows: gently lift midtones via gamma & brightness
        deficit = 0.42 - p50
        brightness_adj = min(0.05, round(deficit * 0.16, 3))
        gamma_adj = min(1.14, round(1.0 + deficit * 0.45, 3))
    elif shadow_crush > 0.35 and not (highlight_clip > 0.12):
        gamma_adj = 1.08

    # Dynamic range expansion if flat (low contrast between p5 and p95)
    dyn_range = p95 - p5
    if dyn_range < 0.52:
        contrast_adj = min(1.08, round(1.0 + (0.58 - dyn_range) * 0.25, 3))
    elif dyn_range > 0.88 and p95 > 0.94:
        contrast_adj = 0.97

    if abs(brightness_adj) >= 0.005 or abs(gamma_adj - 1.0) >= 0.01 or abs(contrast_adj - 1.0) >= 0.01:
        filters.append(
            f"eq=contrast={contrast_adj:.3f}:brightness={brightness_adj:.3f}:gamma={gamma_adj:.3f}"
        )

    # 2. Gentle white-balance cast neutralization (bounded to preserve natural scene mood)
    rm = 0.0
    gm = 0.0
    bm = 0.0
    if r_g > 1.16:
        rm = max(-0.05, -round((r_g - 1.10) * 0.18, 3))
    elif r_g < 0.86:
        rm = min(0.05, round((0.92 - r_g) * 0.18, 3))

    if b_g > 1.16:
        bm = max(-0.05, -round((b_g - 1.10) * 0.18, 3))
    elif b_g < 0.86:
        bm = min(0.05, round((0.92 - b_g) * 0.18, 3))

    if g_cast > 1.15:
        gm = max(-0.04, -round((g_cast - 1.10) * 0.15, 3))
    elif g_cast < 0.86:
        gm = min(0.04, round((0.91 - g_cast) * 0.15, 3))

    cb_parts = []
    if abs(rm) >= 0.01:
        cb_parts.append(f"rm={rm:.3f}")
    if abs(gm) >= 0.01:
        cb_parts.append(f"gm={gm:.3f}")
    if abs(bm) >= 0.01:
        cb_parts.append(f"bm={bm:.3f}")
    if cb_parts:
        filters.append("colorbalance=" + ":".join(cb_parts))

    return ",".join(filters)


def get_adaptive_color_filter(
    grade_type="summer_vibrant",
    lut_name=None,
    media_path=None,
    start: float = 0.0,
    end: float | None = None,
    adaptive: bool = True,
    vignette: float = 0.0,
    film_grain: float = 0.0,
) -> str:
    """Two-Stage Adaptive Color Filter + optional filmic finish (vignette/grain)."""
    creative = get_color_filter(grade_type=grade_type, lut_name=lut_name)
    parts: list[str] = []
    if adaptive and media_path:
        from .conformer import HDR_TRANSFER_FUNCTIONS, probe_clip_color_transfer

        if probe_clip_color_transfer(media_path) not in HDR_TRANSFER_FUNCTIONS:
            norm = compute_adaptive_normalization_filter(media_path, start=start, end=end)
            if norm:
                parts.append(norm)
    if creative:
        parts.append(creative)
    finish = build_cinema_finish_filter(vignette=vignette, film_grain=film_grain)
    if finish:
        parts.append(finish)
    return ",".join(parts)
