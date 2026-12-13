"""
photo_enhancer.py - EXIF-Driven Lightroom Batch Photo Enhancer, Directional Shading & Carousel Engine

Provides deterministic, local batch photo profiling, sorting, upgrading, and social carousel generation:
1. Physical EXIF Telemetry Extraction (`extract_exif_profile`):
   - Camera Make & Model, DateTimeOriginal, Season/Month/Hour, ISO, ExposureTime (shutter speed),
     FNumber (aperture), FocalLength & 35mm Equivalent (`13mm` ultra-wide, `23mm` wide, `25mm` selfie,
     `69mm` 3x telephoto, `230mm` 10x periscope), DigitalZoomRatio, and physical light meter
     `BrightnessValue` (APEX EV).
2. EXIF + Spatial Vision Scene Categorization & Chronological/Lens Sorting:
   - Uses physical EXIF light levels (`BrightnessValue`, `ISO`, `ExposureTime`), optical lens role,
     and capture time-of-day/season as primary signals, refined by spatial chromaticity & depth-of-field.
   - Organizes collections into `categories/<scene_category>/`, `timeline_by_date/<YYYY-MM_season>/`,
     and `by_lens/<lens_role>/`.
3. Histogram-driven Auto-Tone + Directional Lightroom Shading (`apply_lightroom_shading_pil`):
   - Graduated Top-Down Linear Sky Filter (sky highlight recovery + blue-sky polarization / sunset glow)
   - Subject-Aware Radial Spotlight & Optical Edge Vignette centered on the sharpest subject patch
   - Atmospheric Dehaze for telephoto (`3x`/`10x`) and hazy scenes
   - Category-matched Split-Tone Shadow/Highlight Shading.
4. 3D LUT (`.cube`) + Calibrated Film Tone Curves (`grading.py`) + Contrast-Adaptive Sharpening (CAS).
5. Social Carousel Generation (`4:5`, `1:1`, `9:16`, `16:9`) with EXIF telemetry captions.
6. Side-by-side Before / After Visual QC Contact Sheet with EXIF & luminance telemetry.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .grading import PHOTOGRAPHY_LUTS, get_color_filter, resolve_lut
from .photo_series import (
    build_instagram_series_packs,
    infer_photo_location_and_caption,
    is_utility_or_document_photo,
    resolve_canonical_scene_category,
)

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".m4v"}

CAROUSEL_ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
}

CAROUSEL_STYLES = ("gallery_matte", "ambient_blur", "full_bleed", "polaroid")

SCENE_CATEGORY_PROFILES: dict[str, dict[str, Any]] = {
    "night_and_neon": {
        "label": "Night, Twilight & Low-Light",
        "grade": "cinestill_night",
        "lut": "CineStill_800T_Night_Halation.cube",
        "shading_profile": "night_spotlight",
        "carousel_style": "ambient_blur",
        "denoise": True,
    },
    "food_and_cafe": {
        "label": "Indoor, Café & Tabletop",
        "grade": "culinary_warm",
        "lut": "Bistro_Warm_Indoor_Clean.cube",
        "shading_profile": "indoor_subject_glow",
        "carousel_style": "polaroid",
        "denoise": False,
    },
    "portraits_and_people": {
        "label": "Portraits, People & Selfies",
        "grade": "portra_portrait",
        "lut": "Portra_400_Natural_Portrait.cube",
        "shading_profile": "portrait_spotlight",
        "carousel_style": "gallery_matte",
        "denoise": False,
    },
    "telephoto_and_details": {
        "label": "Telephoto Zoom & Distant Details",
        "grade": "leica_telephoto",
        "lut": "Leica_Telephoto_Dehaze.cube",
        "shading_profile": "telephoto_dehaze",
        "carousel_style": "gallery_matte",
        "denoise": False,
    },
    "golden_hour_and_autumn": {
        "label": "Golden Hour, Sunset & Warm Light",
        "grade": "kodak_gold_hour",
        "lut": "Kodak_Gold_200_Golden_Hour.cube",
        "shading_profile": "golden_graduated_sky",
        "carousel_style": "gallery_matte",
        "denoise": False,
    },
    "nature_and_foliage": {
        "label": "Nature, Blossom & Botanicals",
        "grade": "velvia_botanical",
        "lut": "Velvia_50_Botanical_Daylight.cube",
        "shading_profile": "landscape_sky_grad",
        "carousel_style": "gallery_matte",
        "denoise": False,
    },
    "coastal_and_sky": {
        "label": "Open Sky, Water & Horizons",
        "grade": "maritime_film",
        "lut": "Classic_Chrome_Architectural.cube",
        "shading_profile": "polarizer_sky_grad",
        "carousel_style": "gallery_matte",
        "denoise": False,
    },
    "architecture_and_street": {
        "label": "Street, Architecture & Ultra-Wide",
        "grade": "classic_chrome_street",
        "lut": "Classic_Chrome_Architectural.cube",
        "shading_profile": "architectural_vignette",
        "carousel_style": "gallery_matte",
        "denoise": False,
    },
}


@dataclass(frozen=True)
class ExifPhotoProfile:
    has_exif: bool = False
    camera_make: str = ""
    camera_model: str = ""
    datetime_original: str = ""
    timestamp: float | None = None
    date_ymd: str = ""
    month_key: str = ""
    season: str = ""
    hour: int | None = None
    iso: int | None = None
    shutter_speed_s: float | None = None
    shutter_label: str = ""
    aperture_f: float | None = None
    focal_length_mm: float | None = None
    focal_length_35mm: int | None = None
    digital_zoom: float = 1.0
    lens_role: str = "unknown"
    brightness_ev: float | None = None
    is_night_mode: bool = False
    flash_fired: bool = False
    exif_light_bucket: str = "unknown"
    telemetry_badge: str = ""


@dataclass(frozen=True)
class PhotoMetrics:
    width: int
    height: int
    luma_mean: float
    luma_p2: float
    luma_p10: float
    luma_p50: float
    luma_p90: float
    luma_p98: float
    dynamic_range: float
    shadow_crush_ratio: float
    highlight_clip_ratio: float
    saturation_mean: float
    r_mean: float
    g_mean: float
    b_mean: float
    sharpness_score: float
    lighting_condition: str
    dhash: str = "0000000000000000"
    max_patch_sharpness: float = 0.0
    focus_dropoff_ratio: float = 1.0
    focus_cx: float = 0.5
    focus_cy: float = 0.5
    blue_sky_water_ratio: float = 0.0
    green_foliage_ratio: float = 0.0
    warm_amber_ratio: float = 0.0
    top_sky_ratio: float = 0.0
    bottom_water_ratio: float = 0.0
    scene_category: str = "architecture_and_street"
    recommended_grade: str = "classic_chrome_street"
    recommended_lut: str = "Classic_Chrome_Architectural.cube"
    shading_profile: str = "architectural_vignette"
    exif: ExifPhotoProfile = ExifPhotoProfile()


@dataclass(frozen=True)
class PhotoCullDecision:
    path: str
    status: str  # "selected" | "burst_alternate" | "reject_blurry" | "reject_exposure"
    reason: str
    cluster_id: int
    winner_path: str | None
    quality_score: float
    scene_category: str
    recommended_grade: str
    metrics: PhotoMetrics


@dataclass(frozen=True)
class AutoToneAdjustments:
    exposure_ev: float
    shadows: float
    highlights: float
    contrast: float
    vibrance: float
    clarity: float
    wb_r_gain: float
    wb_g_gain: float
    wb_b_gain: float
    denoise: bool
    vignette: bool
    grain: float
    graduated_sky_ev: float = 0.0
    sky_polarization: float = 0.0
    radial_spotlight_ev: float = 0.0
    dehaze: float = 0.0
    shading_profile: str = "architectural_vignette"


def _safe_replace(src: Path, dst: Path, retries: int = 8, delay: float = 0.06) -> None:
    """Atomically promote a temporary file to its destination with Windows lock retry."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_err = exc
            time.sleep(delay * (attempt + 1))
    if last_err is not None:
        raise last_err


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["arialbd.ttf", "segoeuib.ttf", "calibrib.ttf", "DejaVuSans-Bold.ttf"]
        if bold
        else ["arial.ttf", "segoeui.ttf", "calibri.ttf", "DejaVuSans.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        if isinstance(val, tuple) and len(val) == 2:
            denom = float(val[1])
            return float(val[0]) / denom if abs(denom) > 1e-9 else None
        return float(val)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _format_shutter(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return ""
    if seconds >= 0.4:
        return f"{seconds:.1f}s"
    inv = int(round(1.0 / seconds))
    return f"1/{max(1, inv)}s"


def _season_from_month(month: int) -> str:
    if month in (12, 1, 2):
        return "winter"
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    return "autumn"


def _is_solar_golden_hour(month: int | None, hour: int | None) -> bool:
    """Return True if capture hour falls inside morning/evening solar golden hour for the given month."""
    if hour is None:
        return False
    m = month or 6
    if m in (12, 1):
        return hour in (8, 9, 15, 16)
    if m in (2, 11):
        return hour in (7, 8, 16, 17)
    if m in (3, 10):
        return hour in (6, 7, 17, 18)
    if m in (4, 9):
        return hour in (6, 7, 18, 19)
    # May, Jun, Jul, Aug
    return hour in (5, 6, 19, 20, 21)


def extract_exif_profile(image_or_path: Image.Image | Path | str) -> ExifPhotoProfile:
    """
    Extract physical camera EXIF telemetry (Make, Model, DateTimeOriginal, ISO, Shutter Speed,
    Aperture, 35mm Focal Length, Digital Zoom, BrightnessValue EV, and Lens Role).
    """
    raw_tags: dict[int, Any] = {}
    path_obj: Path | None = None

    if isinstance(image_or_path, (Path, str)):
        path_obj = Path(image_or_path)
        try:
            with Image.open(path_obj) as im:
                exif_obj = im.getexif()
                if exif_obj:
                    for k, v in exif_obj.items():
                        raw_tags[int(k)] = v
                    try:
                        sub_ifd = exif_obj.get_ifd(0x8769)
                        if sub_ifd:
                            for k, v in sub_ifd.items():
                                raw_tags[int(k)] = v
                    except Exception:
                        pass
                if not raw_tags and hasattr(im, "_getexif"):
                    legacy = im._getexif()  # type: ignore[attr-defined]
                    if isinstance(legacy, dict):
                        for k, v in legacy.items():
                            raw_tags[int(k)] = v
        except Exception:
            pass
    elif isinstance(image_or_path, Image.Image):
        try:
            exif_obj = image_or_path.getexif()
            if exif_obj:
                for k, v in exif_obj.items():
                    raw_tags[int(k)] = v
                try:
                    sub_ifd = exif_obj.get_ifd(0x8769)
                    if sub_ifd:
                        for k, v in sub_ifd.items():
                            raw_tags[int(k)] = v
                except Exception:
                    pass
        except Exception:
            pass

    make = str(raw_tags.get(271, "") or "").strip().strip("\x00")
    model = str(raw_tags.get(272, "") or "").strip().strip("\x00")
    dt_str = str(raw_tags.get(36867) or raw_tags.get(306) or "").strip().strip("\x00")

    parsed_dt: datetime | None = None
    if dt_str:
        for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
            try:
                parsed_dt = datetime.strptime(dt_str[:19], fmt)
                break
            except ValueError:
                continue

    if parsed_dt is None and path_obj is not None:
        m = re.search(r"(20\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})", path_obj.stem)
        if m:
            try:
                parsed_dt = datetime(
                    int(m.group(1)),
                    int(m.group(2)),
                    int(m.group(3)),
                    int(m.group(4)),
                    int(m.group(5)),
                    int(m.group(6)),
                )
                dt_str = parsed_dt.strftime("%Y:%m:%d %H:%M:%S")
            except ValueError:
                parsed_dt = None

    timestamp = parsed_dt.timestamp() if parsed_dt is not None else None
    date_ymd = parsed_dt.strftime("%Y-%m-%d") if parsed_dt is not None else ""
    month_key = parsed_dt.strftime("%Y-%m") if parsed_dt is not None else ""
    season = _season_from_month(parsed_dt.month) if parsed_dt is not None else ""
    hour = parsed_dt.hour if parsed_dt is not None else None

    iso_raw = raw_tags.get(34855)
    if isinstance(iso_raw, (tuple, list)) and iso_raw:
        iso_raw = iso_raw[0]
    try:
        iso = int(iso_raw) if iso_raw is not None else None
    except (TypeError, ValueError):
        iso = None

    shutter_s = _to_float(raw_tags.get(33434))
    shutter_label = _format_shutter(shutter_s)
    aperture_f = _to_float(raw_tags.get(33437))
    focal_mm = _to_float(raw_tags.get(37386))

    fl35_raw = raw_tags.get(41989)
    try:
        focal_35mm = int(round(float(fl35_raw))) if fl35_raw is not None else None
    except (TypeError, ValueError):
        focal_35mm = None

    dz_val = _to_float(raw_tags.get(41988))
    digital_zoom = round(dz_val, 2) if (dz_val is not None and dz_val > 0) else 1.0

    bv = _to_float(raw_tags.get(37379))
    has_camera_telemetry = bool(make or model or iso is not None or shutter_s is not None or focal_35mm is not None)

    # Check if computational Night Mode was used (camera EXIF present, but BrightnessValue omitted on multi-frame night merge)
    is_night_mode = False
    if has_camera_telemetry and bv is None and iso is not None and shutter_s is not None:
        if iso >= 800 or shutter_s >= (1.0 / 18.0):
            is_night_mode = True
        # Compute physical APEX BrightnessValue aligned with Samsung's Bv scale (EV_100 - 5.0)
        if aperture_f and aperture_f > 0 and shutter_s > 0 and iso > 0:
            bv = math.log2((aperture_f * aperture_f) / shutter_s) - math.log2(max(1.0, iso / 100.0)) - 5.0

    if bv is not None:
        if (bv < -8.0 or bv > 13.5) and aperture_f and aperture_f > 0 and shutter_s and shutter_s > 0 and iso and iso > 0:
            bv = math.log2((aperture_f * aperture_f) / shutter_s) - math.log2(max(0.1, iso / 100.0)) - 5.0
        bv = round(float(bv), 2)
        if bv < -0.9:
            is_night_mode = True

    flash_raw = raw_tags.get(37385)
    flash_fired = bool(int(flash_raw) & 1) if isinstance(flash_raw, int) else False

    # Classify Optical Lens Role from 35mm Equivalent Focal Length & Aperture
    if focal_35mm is not None:
        if focal_35mm <= 16:
            lens_role = "13mm_ultra_wide"
        elif focal_35mm == 25 and aperture_f is not None and abs(aperture_f - 2.2) <= 0.15:
            lens_role = "25mm_front_selfie"
        elif focal_35mm >= 150 or digital_zoom >= 6.0:
            lens_role = "230mm_periscope_10x"
        elif focal_35mm >= 50 or digital_zoom >= 2.5:
            lens_role = "69mm_telephoto_3x"
        else:
            lens_role = "23mm_main_wide"
    else:
        lens_role = "unknown"

    # Classify Physical EXIF Light Meter Bucket
    if (
        is_night_mode
        or (bv is not None and bv < -0.5)
        or (iso is not None and iso >= 500)
        or (iso is not None and iso >= 320 and (shutter_s or 0.0) >= (1.0 / 22.0))
    ):
        exif_light_bucket = "night_low_light"
    elif (bv is not None and -0.5 <= bv < 2.5) or (
        bv is None and iso is not None and 160 <= iso < 640 and (shutter_s or 0.0) >= (1.0 / 120.0)
    ):
        exif_light_bucket = "indoor_or_dim"
    elif bv is not None and 2.5 <= bv < 5.2:
        exif_light_bucket = "soft_daylight_or_golden"
    elif bv is not None and bv >= 5.2:
        exif_light_bucket = "bright_sunlight"
    else:
        exif_light_bucket = "unknown"

    badge_parts: list[str] = []
    if model:
        short_model = model.replace("Galaxy ", "").strip()
        badge_parts.append(short_model)
    if focal_35mm:
        lens_str = f"{focal_35mm}mm"
        if digital_zoom >= 1.5:
            lens_str += f" ({digital_zoom:g}x)"
        if aperture_f:
            lens_str += f" f/{aperture_f:g}"
        badge_parts.append(lens_str)
    elif aperture_f:
        badge_parts.append(f"f/{aperture_f:g}")
    if shutter_label:
        badge_parts.append(shutter_label)
    if iso is not None:
        badge_parts.append(f"ISO {iso}")
    if bv is not None:
        badge_parts.append(f"EV {bv:+.1f}")
    if date_ymd:
        badge_parts.append(date_ymd)

    return ExifPhotoProfile(
        has_exif=has_camera_telemetry,
        camera_make=make,
        camera_model=model,
        datetime_original=dt_str,
        timestamp=timestamp,
        date_ymd=date_ymd,
        month_key=month_key,
        season=season,
        hour=hour,
        iso=iso,
        shutter_speed_s=shutter_s,
        shutter_label=shutter_label,
        aperture_f=aperture_f,
        focal_length_mm=focal_mm,
        focal_length_35mm=focal_35mm,
        digital_zoom=digital_zoom,
        lens_role=lens_role,
        brightness_ev=bv,
        is_night_mode=is_night_mode,
        flash_fired=flash_fired,
        exif_light_bucket=exif_light_bucket,
        telemetry_badge=" • ".join(badge_parts),
    )


def compute_dhash(im: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit horizontal difference perceptual hash (dHash) as a 16-char hex string."""
    gray = ImageOps.exif_transpose(im).convert("L").resize(
        (hash_size + 1, hash_size),
        Image.Resampling.BILINEAR,
    )
    pixels = np.asarray(gray, dtype=np.int16)
    diff = pixels[:, 1:] > pixels[:, :-1]
    bits = diff.flatten()
    val = 0
    for b in bits:
        val = (val << 1) | int(bool(b))
    return f"{val:016x}"


def hamming_distance(hash_a: str, hash_b: str) -> int:
    """Return bit-level Hamming distance between two hex dHash strings."""
    try:
        va = int(hash_a, 16)
        vb = int(hash_b, 16)
        return (va ^ vb).bit_count()
    except ValueError:
        return 64


def classify_photo_scene(
    *,
    lighting_condition: str,
    luma_p50: float,
    luma_mean: float,
    shadow_crush_ratio: float,
    highlight_clip_ratio: float,
    r_mean: float,
    g_mean: float,
    b_mean: float,
    focus_dropoff_ratio: float,
    blue_sky_water_ratio: float,
    green_foliage_ratio: float,
    warm_amber_ratio: float,
    top_sky_ratio: float = 0.0,
    bottom_water_ratio: float = 0.0,
    top_branch_sharpness: float = 0.0,
    exif: ExifPhotoProfile | None = None,
) -> tuple[str, str]:
    """
    Classify a photograph into one of the 8 photography categories using physical EXIF telemetry
    (when available) as the primary signal combined with spatial vision metrics.
    Returns `(scene_category, recommended_grade)`.
    """
    has_exif_light = exif is not None and exif.has_exif and (
        exif.brightness_ev is not None or exif.iso is not None or exif.focal_length_35mm is not None
    )

    if has_exif_light and exif is not None:
        # 1. EXIF Front Selfie Camera (25mm f/2.2) or Shallow-DOF 3x Portrait
        if exif.lens_role == "25mm_front_selfie":
            cat = "portraits_and_people"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 2. EXIF Physical Night / Low-Light / Computational Night Mode (BV < -0.5 or ISO >= 640)
        if exif.exif_light_bucket == "night_low_light":
            cat = "night_and_neon"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 3. EXIF Physical Indoor / Café / Dim Ambient Light (-0.5 <= BV < 2.5)
        month_num = int(exif.month_key.split("-")[1]) if (exif.month_key and "-" in exif.month_key) else None
        is_golden_time = _is_solar_golden_hour(month_num, exif.hour)
        if exif.exif_light_bucket == "indoor_or_dim":
            # Only treat as outdoor twilight if captured during solar twilight with a large open sky overhead
            if is_golden_time and top_sky_ratio >= 0.24 and warm_amber_ratio < 0.12:
                cat = "night_and_neon"
                return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]
            cat = "food_and_cafe"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # Also catch bright window-lit indoor tabletop/food shots (BV 2.5..3.8 with close focus & zero sky)
        if (
            (exif.brightness_ev is None or exif.brightness_ev < 3.8)
            and top_sky_ratio < 0.03
            and blue_sky_water_ratio < 0.05
            and green_foliage_ratio < 0.07
            and focus_dropoff_ratio >= 1.28
            and warm_amber_ratio >= 0.16
        ):
            cat = "food_and_cafe"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 4. EXIF 3x Portrait with shallow depth of field & warm skin/subject tones
        if (
            exif.lens_role == "69mm_telephoto_3x"
            and focus_dropoff_ratio >= 1.48
            and warm_amber_ratio >= 0.15
            and top_sky_ratio < 0.18
            and bottom_water_ratio < 0.10
        ):
            cat = "portraits_and_people"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 5. EXIF Optical Telephoto (3x 69mm / 10x 230mm Periscope / >=2.5x Zoom) Outdoor Details
        if exif.lens_role in ("230mm_periscope_10x", "69mm_telephoto_3x") or exif.digital_zoom >= 2.5:
            cat = "telephoto_and_details"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 6. EXIF Solar Golden Hour Timestamp or Warm Low-Angle Outdoor Sunlight (requires outdoor ISO <= 160)
        if (exif.iso is None or exif.iso <= 160) and (
            (is_golden_time and (warm_amber_ratio >= 0.11 or (r_mean - b_mean) >= 0.035))
            or (
                warm_amber_ratio >= 0.20
                and (r_mean - b_mean) >= 0.055
                and (top_sky_ratio >= 0.05 or shadow_crush_ratio > 0.15)
            )
        ):
            cat = "golden_hour_and_autumn"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 7. EXIF Outdoor Daylight: Nature, Blossom & Botanicals
        if (
            green_foliage_ratio >= 0.11
            or (blue_sky_water_ratio >= 0.12 and top_branch_sharpness >= 16.2 and bottom_water_ratio < 0.12)
        ):
            cat = "nature_and_foliage"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 8. EXIF Outdoor Daylight: Open Sky, Water & Horizons
        if (
            bottom_water_ratio >= 0.14
            or (top_sky_ratio >= 0.28 and b_mean >= r_mean - 0.01 and top_branch_sharpness < 16.2)
            or (blue_sky_water_ratio >= 0.26 and top_branch_sharpness < 16.0)
        ):
            cat = "coastal_and_sky"
            return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

        # 9. EXIF Outdoor Daylight: Street, Architecture & 13mm Ultra-Wide / 23mm Wide
        cat = "architecture_and_street"
        return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

    # --- Fallback when no camera EXIF is embedded (e.g., synthetic images or stripped social uploads) ---
    if (
        warm_amber_ratio >= 0.15
        and (r_mean - b_mean) >= 0.055
        and (top_sky_ratio >= 0.06 or (shadow_crush_ratio > 0.18 and highlight_clip_ratio > 0.015))
    ):
        cat = "golden_hour_and_autumn"
        return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

    if (
        lighting_condition == "low_light_night"
        or (luma_p50 < 0.32 and shadow_crush_ratio > 0.18)
        or (luma_mean < 0.34 and b_mean > r_mean + 0.03 and highlight_clip_ratio > 0.008)
    ):
        cat = "night_and_neon"
        return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

    if (
        top_sky_ratio < 0.08
        and blue_sky_water_ratio < 0.09
        and bottom_water_ratio < 0.08
        and (
            warm_amber_ratio >= 0.15
            or (r_mean - b_mean) >= 0.045
            or (focus_dropoff_ratio >= 1.22 and warm_amber_ratio >= 0.10)
        )
    ):
        cat = "food_and_cafe"
        return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

    if (
        green_foliage_ratio >= 0.12
        or (blue_sky_water_ratio >= 0.12 and top_branch_sharpness >= 16.5 and bottom_water_ratio < 0.12)
    ):
        cat = "nature_and_foliage"
        return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

    if (
        bottom_water_ratio >= 0.14
        or (blue_sky_water_ratio >= 0.22 and top_branch_sharpness < 16.5)
        or (top_sky_ratio >= 0.24 and b_mean >= r_mean - 0.01 and warm_amber_ratio < 0.18)
    ):
        cat = "coastal_and_sky"
        return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

    if warm_amber_ratio >= 0.22 and (r_mean - b_mean) >= 0.055:
        cat = "golden_hour_and_autumn"
        return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]

    cat = "architecture_and_street"
    return cat, SCENE_CATEGORY_PROFILES[cat]["grade"]


def analyze_photo_metrics(image_or_path: Image.Image | Path | str) -> PhotoMetrics:
    """Analyze EXIF telemetry, luminance percentiles, dynamic range, sharpness, dHash, and scene category."""
    exif_profile = extract_exif_profile(image_or_path)

    if isinstance(image_or_path, (Path, str)):
        with Image.open(image_or_path) as raw_im:
            orig_w, orig_h = raw_im.size
            try:
                exif_orient = raw_im.getexif().get(274, 1)
            except Exception:
                exif_orient = 1
            if exif_orient in (5, 6, 7, 8):
                orig_w, orig_h = orig_h, orig_w
            try:
                raw_im.draft("RGB", (640, 640))
            except Exception:
                pass
            im = ImageOps.exif_transpose(raw_im).convert("RGB")
        width, height = orig_w, orig_h
    else:
        im = ImageOps.exif_transpose(image_or_path).convert("RGB")
        width, height = im.size

    dhash_hex = compute_dhash(im)

    # Downsample to max 640px on long edge for fast, deterministic histogram & spatial analysis
    cur_w, cur_h = im.size
    scale = min(1.0, 640.0 / float(max(cur_w, cur_h, 1)))
    sample_w = max(24, int(round(cur_w * scale)))
    sample_h = max(24, int(round(cur_h * scale)))
    sample_im = im.resize((sample_w, sample_h), Image.Resampling.BILINEAR) if scale < 1.0 else im

    arr = np.asarray(sample_im, dtype=np.float32) / 255.0
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]

    # Rec.709 luminance
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    p2, p10, p50, p90, p98 = [float(v) for v in np.percentile(y, [2, 10, 50, 90, 98])]
    luma_mean = float(np.mean(y))
    dynamic_range = max(0.0, p98 - p2)
    shadow_crush_ratio = float(np.mean(y < 0.12))
    highlight_clip_ratio = float(np.mean(y > 0.90))

    max_rgb = np.maximum(np.maximum(r, g), b)
    min_rgb = np.minimum(np.minimum(r, g), b)
    sat = np.where(max_rgb > 1e-4, (max_rgb - min_rgb) / np.maximum(max_rgb, 1e-4), 0.0)
    saturation_mean = float(np.mean(sat))

    # Edge / gradient magnitude map for overall & patch sharpness
    gy, gx = np.gradient(y * 255.0)
    grad_mag = np.hypot(gx, gy)
    sharpness_score = float(np.mean(grad_mag))

    # 3x3 grid patch sharpness to locate subject focal center (focus_cx, focus_cy) & DOF dropoff
    patch_scores: list[float] = []
    border_scores: list[float] = []
    best_patch_score = -1.0
    focus_cx, focus_cy = 0.5, 0.5
    for gr in range(3):
        r0 = (gr * sample_h) // 3
        r1 = ((gr + 1) * sample_h) // 3
        for gc in range(3):
            c0 = (gc * sample_w) // 3
            c1 = ((gc + 1) * sample_w) // 3
            ps = float(np.mean(grad_mag[r0:r1, c0:c1]))
            patch_scores.append(ps)
            if ps > best_patch_score:
                best_patch_score = ps
                focus_cx = (gc + 0.5) / 3.0
                focus_cy = (gr + 0.5) / 3.0
            if gr in (0, 2) and gc in (0, 2):
                border_scores.append(ps)

    max_patch_sharpness = max(patch_scores) if patch_scores else sharpness_score
    corner_mean = float(np.mean(border_scores)) if border_scores else sharpness_score
    focus_dropoff_ratio = max_patch_sharpness / max(0.5, corner_mean)

    # Spatial chromaticity ratios
    blue_mask = (b > r + 0.04) & (b >= g) & (sat > 0.10) & (y > 0.18)
    green_mask = (g > r + 0.018) & (g > b + 0.025) & (y > 0.12) & (y < 0.85)
    warm_mask = (r > g + 0.020) & (g > b + 0.015) & (y > 0.14) & (y < 0.88)

    blue_sky_water_ratio = float(np.mean(blue_mask))
    green_foliage_ratio = float(np.mean(green_mask))
    warm_amber_ratio = float(np.mean(warm_mask))

    top_h = max(1, sample_h // 3)
    bot_h = max(1, (2 * sample_h) // 3)
    top_sky_mask = (y[:top_h, :] > 0.56) & (
        (blue_mask[:top_h, :])
        | ((b[:top_h, :] >= r[:top_h, :] - 0.01) & (sat[:top_h, :] < 0.16) & (grad_mag[:top_h, :] < 10.0))
    )
    top_sky_ratio = float(np.mean(top_sky_mask))
    top_branch_sharpness = float(np.mean(grad_mag[: sample_h // 2, :]))

    bot_water_mask = (
        (sat[bot_h:, :] > 0.09)
        & (b[bot_h:, :] > r[bot_h:, :] + 0.02)
        & (g[bot_h:, :] >= r[bot_h:, :] + 0.005)
        & (y[bot_h:, :] > 0.18)
        & (y[bot_h:, :] < 0.78)
    )
    bottom_water_ratio = float(np.mean(bot_water_mask))

    # Lighting condition combines EXIF physical light meter with pixel histogram
    if (
        exif_profile.exif_light_bucket == "night_low_light"
        or p50 < 0.28
        or luma_mean < 0.27
    ):
        lighting = "low_light_night"
    elif shadow_crush_ratio > 0.25 and highlight_clip_ratio > 0.07:
        lighting = "backlit_high_contrast"
    elif dynamic_range < 0.52:
        lighting = "flat_overcast"
    elif p50 > 0.68:
        lighting = "bright_high_key"
    else:
        lighting = "balanced_daylight"

    r_mean_f = float(np.mean(r))
    g_mean_f = float(np.mean(g))
    b_mean_f = float(np.mean(b))

    scene_category, recommended_grade = classify_photo_scene(
        lighting_condition=lighting,
        luma_p50=p50,
        luma_mean=luma_mean,
        shadow_crush_ratio=shadow_crush_ratio,
        highlight_clip_ratio=highlight_clip_ratio,
        r_mean=r_mean_f,
        g_mean=g_mean_f,
        b_mean=b_mean_f,
        focus_dropoff_ratio=focus_dropoff_ratio,
        blue_sky_water_ratio=blue_sky_water_ratio,
        green_foliage_ratio=green_foliage_ratio,
        warm_amber_ratio=warm_amber_ratio,
        top_sky_ratio=top_sky_ratio,
        bottom_water_ratio=bottom_water_ratio,
        top_branch_sharpness=top_branch_sharpness,
        exif=exif_profile,
    )
    if isinstance(image_or_path, (Path, str)):
        scene_category = resolve_canonical_scene_category(Path(image_or_path), scene_category, exif_profile)
        recommended_grade = str(
            SCENE_CATEGORY_PROFILES.get(scene_category, SCENE_CATEGORY_PROFILES["architecture_and_street"]).get(
                "grade", recommended_grade
            )
        )

    cat_info = SCENE_CATEGORY_PROFILES.get(scene_category, SCENE_CATEGORY_PROFILES["architecture_and_street"])
    recommended_lut = str(cat_info.get("lut") or PHOTOGRAPHY_LUTS.get(recommended_grade, "Classic_Chrome_Architectural.cube"))
    shading_profile = str(cat_info.get("shading_profile") or "architectural_vignette")

    return PhotoMetrics(
        width=width,
        height=height,
        luma_mean=round(luma_mean, 4),
        luma_p2=round(p2, 4),
        luma_p10=round(p10, 4),
        luma_p50=round(p50, 4),
        luma_p90=round(p90, 4),
        luma_p98=round(p98, 4),
        dynamic_range=round(dynamic_range, 4),
        shadow_crush_ratio=round(shadow_crush_ratio, 4),
        highlight_clip_ratio=round(highlight_clip_ratio, 4),
        saturation_mean=round(saturation_mean, 4),
        r_mean=round(r_mean_f, 4),
        g_mean=round(g_mean_f, 4),
        b_mean=round(b_mean_f, 4),
        sharpness_score=round(sharpness_score, 3),
        lighting_condition=lighting,
        dhash=dhash_hex,
        max_patch_sharpness=round(max_patch_sharpness, 3),
        focus_dropoff_ratio=round(focus_dropoff_ratio, 3),
        focus_cx=round(focus_cx, 3),
        focus_cy=round(focus_cy, 3),
        blue_sky_water_ratio=round(blue_sky_water_ratio, 4),
        green_foliage_ratio=round(green_foliage_ratio, 4),
        warm_amber_ratio=round(warm_amber_ratio, 4),
        top_sky_ratio=round(top_sky_ratio, 4),
        bottom_water_ratio=round(bottom_water_ratio, 4),
        scene_category=scene_category,
        recommended_grade=recommended_grade,
        recommended_lut=recommended_lut,
        shading_profile=shading_profile,
        exif=exif_profile,
    )


def _parse_photo_timestamp(path: Path) -> float | None:
    """Parse YYYYMMDD_HHMMSS from mobile camera filenames if present."""
    m = re.search(r"(20\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})", path.stem)
    if m:
        try:
            dt = datetime(
                int(m.group(1)),
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
                int(m.group(6)),
            )
            return dt.timestamp()
        except ValueError:
            return None
    return None


def cull_photo_collection(
    photo_paths: Sequence[Path | str],
    *,
    min_sharpness: float = 3.2,
    duplicate_hash_distance: int = 12,
    burst_window_seconds: float = 18.0,
) -> list[PhotoCullDecision]:
    """
    Perform EXIF-aware Lightroom Smart Culling on a list of photos:
    1. Sorts chronologically by EXIF `DateTimeOriginal` timestamp when available.
    2. Flags severely blurry/out-of-focus or accidentally black/blown-out shots (`reject_blurry`, `reject_exposure`).
    3. Groups visually similar burst shots via perceptual dHash (`hamming_distance <= duplicate_hash_distance`)
       and EXIF capture timestamp proximity (`<= burst_window_seconds`).
    4. Selects the highest-quality frame in each burst cluster (`selected`) and marks the rest (`burst_alternate`).
    """
    from concurrent.futures import ThreadPoolExecutor

    resolved_paths = [Path(p).resolve() for p in photo_paths]
    if len(resolved_paths) > 4:
        workers = min(12, (os.cpu_count() or 4) * 2)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            metrics_list = list(pool.map(analyze_photo_metrics, resolved_paths))
    else:
        metrics_list = [analyze_photo_metrics(p) for p in resolved_paths]

    timestamps = [
        (m.exif.timestamp if m.exif.timestamp is not None else _parse_photo_timestamp(p))
        for p, m in zip(resolved_paths, metrics_list)
    ]

    def _quality(m: PhotoMetrics) -> float:
        iso_penalty = 0.0
        if m.exif.iso is not None and m.exif.iso > 400:
            iso_penalty = min(3.5, math.log2(m.exif.iso / 400.0) * 1.1)
        # Penalize low-saturation photos of text screens/documents so colorful real scenes win
        screen_doc_penalty = 10.0 if (m.saturation_mean < 0.16 and m.sharpness_score > 12.0) else 0.0
        return round(
            m.max_patch_sharpness * 0.45 + m.sharpness_score * 0.35 + m.dynamic_range * 25.0 - iso_penalty - screen_doc_penalty,
            3,
        )

    q_scores = [_quality(m) for m in metrics_list]

    # Step 1: Identify technical rejects (severe blur, extreme exposure, or non-photo utility/receipt/screen docs)
    initial_status: list[tuple[str, str]] = []
    for p_item, m in zip(resolved_paths, metrics_list):
        is_util, util_reason = is_utility_or_document_photo(p_item, m)
        if is_util:
            initial_status.append(("reject_utility_doc", util_reason))
        elif m.luma_p98 < 0.06 or m.luma_p2 > 0.96:
            initial_status.append(("reject_exposure", "Extreme under/over-exposure"))
        elif m.sharpness_score < min_sharpness and m.max_patch_sharpness < (min_sharpness * 1.45):
            initial_status.append(
                (
                    "reject_blurry",
                    f"Low sharpness ({m.sharpness_score:.2f} < {min_sharpness:.2f})",
                )
            )
        else:
            initial_status.append(("candidate", "Passed technical quality check"))

    # Step 2: Cluster burst / near-duplicate candidates using perceptual dHash + EXIF timestamp window
    cluster_ids = [-1] * len(resolved_paths)
    clusters: dict[int, list[int]] = {}
    next_cluster_id = 1

    for i, (st, _) in enumerate(initial_status):
        if st != "candidate":
            cluster_ids[i] = 0
            continue
        assigned_cluster: int | None = None
        ts_i = timestamps[i]
        for j in range(max(0, i - 10), i):
            if initial_status[j][0] != "candidate":
                continue
            dist = hamming_distance(metrics_list[i].dhash, metrics_list[j].dhash)
            ts_j = timestamps[j]
            close_in_time = (
                ts_i is not None
                and ts_j is not None
                and abs(ts_i - ts_j) <= burst_window_seconds
            )
            if dist <= duplicate_hash_distance or (close_in_time and dist <= duplicate_hash_distance + 10):
                assigned_cluster = cluster_ids[j]
                break
        if assigned_cluster is None:
            for j in range(0, max(0, i - 10)):
                if initial_status[j][0] != "candidate":
                    continue
                if hamming_distance(metrics_list[i].dhash, metrics_list[j].dhash) <= max(6, duplicate_hash_distance - 4):
                    assigned_cluster = cluster_ids[j]
                    break
        if assigned_cluster is None:
            assigned_cluster = next_cluster_id
            next_cluster_id += 1
        cluster_ids[i] = assigned_cluster
        clusters.setdefault(assigned_cluster, []).append(i)

    # Step 3: Elect the best frame in each burst cluster
    decisions: list[PhotoCullDecision] = []
    cluster_winners: dict[int, int] = {}
    for cid, member_indices in clusters.items():
        winner_idx = max(member_indices, key=lambda idx: q_scores[idx])
        cluster_winners[cid] = winner_idx

    for i, path in enumerate(resolved_paths):
        st, reason = initial_status[i]
        m = metrics_list[i]
        cid = cluster_ids[i]
        if st != "candidate":
            decisions.append(
                PhotoCullDecision(
                    path=str(path),
                    status=st,
                    reason=reason,
                    cluster_id=0,
                    winner_path=None,
                    quality_score=q_scores[i],
                    scene_category=m.scene_category,
                    recommended_grade=m.recommended_grade,
                    metrics=m,
                )
            )
        else:
            winner_idx = cluster_winners[cid]
            cluster_size = len(clusters[cid])
            if i == winner_idx:
                win_reason = (
                    f"Best in burst of {cluster_size} (score={q_scores[i]:.1f})"
                    if cluster_size > 1
                    else f"Unique keeper (score={q_scores[i]:.1f})"
                )
                decisions.append(
                    PhotoCullDecision(
                        path=str(path),
                        status="selected",
                        reason=win_reason,
                        cluster_id=cid,
                        winner_path=str(path),
                        quality_score=q_scores[i],
                        scene_category=m.scene_category,
                        recommended_grade=m.recommended_grade,
                        metrics=m,
                    )
                )
            else:
                decisions.append(
                    PhotoCullDecision(
                        path=str(path),
                        status="burst_alternate",
                        reason=f"Burst duplicate of {resolved_paths[winner_idx].name} (dHash dist={hamming_distance(m.dhash, metrics_list[winner_idx].dhash)})",
                        cluster_id=cid,
                        winner_path=str(resolved_paths[winner_idx]),
                        quality_score=q_scores[i],
                        scene_category=m.scene_category,
                        recommended_grade=m.recommended_grade,
                        metrics=m,
                    )
                )

    return decisions


def compute_auto_tone_adjustments(
    metrics: PhotoMetrics,
    *,
    strength: float = 1.0,
    denoise: bool | None = None,
    vignette: bool = True,
    grain: float = 0.0,
) -> AutoToneAdjustments:
    """
    Compute EXIF-aware Lightroom Basic Panel + Directional Shading adjustments from image metrics.
    `strength` scales the automatic intervention in [0.0 .. 1.5].
    """
    s = max(0.0, min(1.5, float(strength)))
    exif = metrics.exif

    # 1. Exposure (EV): respect true night mood when EXIF says night_low_light, while lifting crushed midtones
    if exif.exif_light_bucket == "night_low_light":
        target_mid = 0.38
    elif metrics.lighting_condition == "low_light_night":
        target_mid = 0.36
    elif exif.exif_light_bucket == "indoor_or_dim":
        target_mid = 0.46
    else:
        target_mid = 0.45

    raw_ev = (target_mid - metrics.luma_p50) * 1.45
    if metrics.highlight_clip_ratio > 0.12 and raw_ev > 0:
        raw_ev *= 0.35
    exposure_ev = max(-0.65, min(0.85, raw_ev * s))

    # 2. Shadow Recovery: lift crushed or dark shadow regions smoothly
    raw_shadows = 0.0
    if metrics.shadow_crush_ratio > 0.05 or metrics.luma_p10 < 0.25:
        raw_shadows = min(0.48, (0.26 - min(0.26, metrics.luma_p10)) * 1.8 + metrics.shadow_crush_ratio * 0.45)
    shadows = round(max(0.0, min(0.55, raw_shadows * s)), 4)

    # 3. Highlight Roll-off: recover bright sky / neon highlights
    raw_highlights = 0.0
    if metrics.highlight_clip_ratio > 0.03 or metrics.luma_p90 > 0.82:
        raw_highlights = -min(0.40, (max(0.80, metrics.luma_p90) - 0.80) * 1.4 + metrics.highlight_clip_ratio * 0.65)
    highlights = round(max(-0.45, min(0.0, raw_highlights * s)), 4)

    # 4. Contrast: expand flat/hazy or telephoto histograms, relax harsh backlit scenes
    if metrics.lighting_condition == "flat_overcast" or metrics.scene_category == "telephoto_and_details":
        contrast = 1.0 + 0.12 * s
    elif metrics.lighting_condition == "backlit_high_contrast":
        contrast = 1.0 + 0.03 * s
    else:
        contrast = 1.0 + 0.06 * s

    # 5. Selective Vibrance: boost muted images more than already vibrant ones
    target_sat = 0.34 if metrics.scene_category != "portraits_and_people" else 0.30
    raw_vib = max(0.04, min(0.28, (target_sat - metrics.saturation_mean) * 0.95 + 0.10))
    vibrance = round(raw_vib * s, 4)

    # 6. Local Luminance Clarity (micro-contrast): gentler on portraits, stronger on telephoto/architecture
    if metrics.scene_category == "portraits_and_people":
        base_clarity = 0.12
    elif metrics.scene_category in ("telephoto_and_details", "architecture_and_street"):
        base_clarity = 0.26
    elif metrics.lighting_condition == "low_light_night":
        base_clarity = 0.14
    else:
        base_clarity = 0.22
    clarity = round(base_clarity * s, 4)

    # 7. Gentle Gray-World White Balance Neutralization (stronger on indoor artificial light, gentle on sunset)
    rgb_avg = (metrics.r_mean + metrics.g_mean + metrics.b_mean) / 3.0
    wb_damp = 0.42 if exif.exif_light_bucket == "indoor_or_dim" else (0.18 if metrics.scene_category == "golden_hour_and_autumn" else 0.30)
    if rgb_avg > 0.05 and s > 0:
        r_ratio = rgb_avg / max(metrics.r_mean, 0.05)
        g_ratio = rgb_avg / max(metrics.g_mean, 0.05)
        b_ratio = rgb_avg / max(metrics.b_mean, 0.05)
        wb_r = max(0.93, min(1.07, 1.0 + (r_ratio - 1.0) * wb_damp * s))
        wb_g = max(0.96, min(1.04, 1.0 + (g_ratio - 1.0) * wb_damp * s))
        wb_b = max(0.93, min(1.07, 1.0 + (b_ratio - 1.0) * wb_damp * s))
    else:
        wb_r, wb_g, wb_b = 1.0, 1.0, 1.0

    # 8. Directional Lightroom Shading Parameters (Graduated Sky Filter, Subject Spotlight, Dehaze)
    grad_sky_ev = 0.0
    sky_pol = 0.0
    if metrics.top_sky_ratio >= 0.05 or metrics.shading_profile in (
        "landscape_sky_grad",
        "polarizer_sky_grad",
        "golden_graduated_sky",
        "architectural_vignette",
    ):
        grad_sky_ev = round(-0.28 * s * min(1.2, max(0.35, metrics.top_sky_ratio * 2.8)), 4)
        sky_pol = round(0.18 * s, 4)

    spotlight_ev = round(0.11 * s, 4) if metrics.focus_dropoff_ratio >= 1.15 else round(0.07 * s, 4)

    dehaze_val = 0.0
    if metrics.scene_category == "telephoto_and_details" or exif.digital_zoom >= 2.5:
        dehaze_val = round(0.24 * s, 4)
    elif metrics.dynamic_range < 0.54 and exif.exif_light_bucket in ("bright_sunlight", "soft_daylight_or_golden"):
        dehaze_val = round(0.16 * s, 4)

    use_denoise = (
        (
            metrics.lighting_condition == "low_light_night"
            or exif.exif_light_bucket == "night_low_light"
            or (exif.iso is not None and exif.iso >= 500)
        )
        if denoise is None
        else bool(denoise)
    )

    return AutoToneAdjustments(
        exposure_ev=round(exposure_ev, 4),
        shadows=shadows,
        highlights=highlights,
        contrast=round(contrast, 4),
        vibrance=vibrance,
        clarity=clarity,
        wb_r_gain=round(wb_r, 4),
        wb_g_gain=round(wb_g, 4),
        wb_b_gain=round(wb_b, 4),
        denoise=use_denoise,
        vignette=bool(vignette),
        grain=round(max(0.0, float(grain)), 3),
        graduated_sky_ev=grad_sky_ev,
        sky_polarization=sky_pol,
        radial_spotlight_ev=spotlight_ev,
        dehaze=dehaze_val,
        shading_profile=metrics.shading_profile,
    )


def apply_lightroom_shading_pil(
    im: Image.Image,
    adjustments: AutoToneAdjustments,
    *,
    focus_cx: float = 0.5,
    focus_cy: float = 0.5,
) -> Image.Image:
    """
    Apply spatial Lightroom masking & directional shading in 32-bit float:
    1. Atmospheric Dehaze (dark-channel veil removal for telephoto/hazy shots)
    2. Top-Down Linear Graduated Sky Shading (sky highlight compression + blue sky polarizer / sunset amber glow)
    3. Subject-Aware Radial Spotlight & Edge Falloff Shading centered on `(focus_cx, focus_cy)`
    4. Category-matched Split-Tone Shadow/Highlight Shading.
    """
    arr = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
    h, w, _ = arr.shape

    # 1. Atmospheric Dehaze
    if adjustments.dehaze > 1e-3:
        dark_ch = np.min(arr, axis=2, keepdims=True)
        veil = float(np.percentile(dark_ch, 15)) * adjustments.dehaze * 0.55
        arr = np.clip((arr - veil) / max(0.5, 1.0 - veil), 0.0, 1.0)

    # Normalized coordinate grids
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    luma = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]

    # 2. Top-Down Linear Graduated Sky Filter (active in top 44% of frame on bright sky pixels)
    if abs(adjustments.graduated_sky_ev) > 1e-3:
        vert_t = np.clip((0.44 - yy) / 0.44, 0.0, 1.0)
        vert_mask = 0.5 * (1.0 - np.cos(vert_t * math.pi))
        sky_luma_gate = np.clip((luma - 0.42) / 0.35, 0.0, 1.0)
        sky_mask = (vert_mask * sky_luma_gate)[:, :, None]

        # Smooth exposure recovery in sky
        sky_factor = float(2.0 ** (adjustments.graduated_sky_ev * 0.65))
        arr = arr * (1.0 - sky_mask) + (arr * sky_factor) * sky_mask

        # Polarizer / Sunset tint in graduated sky region
        if adjustments.sky_polarization > 1e-3:
            pol = adjustments.sky_polarization
            if adjustments.shading_profile == "golden_graduated_sky":
                # Golden hour sky: enrich warm amber/gold in upper sky
                tint = np.array([1.0 + 0.14 * pol, 1.0 + 0.03 * pol, 1.0 - 0.12 * pol], dtype=np.float32)
            else:
                # Daylight polarizer: deepen cyan/blue sky & suppress haze
                tint = np.array([1.0 - 0.10 * pol, 1.0 - 0.01 * pol, 1.0 + 0.12 * pol], dtype=np.float32)
            arr = np.clip(arr * (1.0 + (tint - 1.0) * sky_mask), 0.0, 1.0)

    # 3. Subject-Aware Radial Spotlight & Edge Falloff Shading
    if abs(adjustments.radial_spotlight_ev) > 1e-3:
        dx = (xx - float(focus_cx)) / 0.55
        dy = (yy - float(focus_cy)) / 0.55
        dist2 = dx * dx + dy * dy
        # Inner spotlight mask (1.0 at subject focal center, 0.0 outside radius)
        inner_spot = np.exp(-dist2 * 1.65)[:, :, None]
        # Outer edge shading mask (0.0 near subject, 1.0 at outer corners)
        outer_shade = np.clip((dist2 - 0.65) / 1.85, 0.0, 1.0)[:, :, None]

        spot_gain = 1.0 + adjustments.radial_spotlight_ev * 0.45 * inner_spot
        edge_atten = 1.0 - adjustments.radial_spotlight_ev * 0.65 * outer_shade
        arr = np.clip(arr * spot_gain * edge_atten, 0.0, 1.0)

    # 4. Split-Tone Shadow / Highlight Shading by Profile
    shadow_w = np.power(1.0 - np.clip(luma, 0.0, 1.0), 2.0)[:, :, None]
    hi_w = np.power(np.clip(luma, 0.0, 1.0), 2.0)[:, :, None]
    prof = adjustments.shading_profile

    if prof == "night_spotlight":
        # Deep tungsten-teal shadows + warm halation highlights
        arr = arr + shadow_w * np.array([-0.012, 0.004, 0.018], dtype=np.float32)
        arr = arr + hi_w * np.array([0.016, 0.005, -0.012], dtype=np.float32)
    elif prof == "golden_graduated_sky":
        # Rich amber highlights + cinema slate-warm shadows
        arr = arr + shadow_w * np.array([0.006, -0.002, -0.008], dtype=np.float32)
        arr = arr + hi_w * np.array([0.018, 0.008, -0.016], dtype=np.float32)
    elif prof in ("portrait_spotlight", "indoor_subject_glow"):
        # Clean neutral shadows + soft luminous skin/tabletop highlights
        arr = arr + hi_w * np.array([0.010, 0.005, -0.008], dtype=np.float32)
    elif prof in ("landscape_sky_grad", "polarizer_sky_grad"):
        # Crisp cool-emerald shadows + clean sunlit highlights
        arr = arr + shadow_w * np.array([-0.006, 0.005, 0.008], dtype=np.float32)
        arr = arr + hi_w * np.array([0.008, 0.004, -0.006], dtype=np.float32)

    return Image.fromarray(np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8), mode="RGB")


def apply_auto_tone_pil(
    im: Image.Image,
    adjustments: AutoToneAdjustments,
    *,
    focus_cx: float = 0.5,
    focus_cy: float = 0.5,
) -> Image.Image:
    """
    Apply 32-bit float Lightroom-style Auto-Tone (White Balance, Exposure EV,
    Shadow Recovery, Highlight Roll-off, Selective Vibrance, Directional Shading, and Local Clarity).
    """
    rgb = ImageOps.exif_transpose(im).convert("RGB")
    arr = np.asarray(rgb, dtype=np.float32) / 255.0

    # 1. Gentle White Balance channel gains
    if (
        abs(adjustments.wb_r_gain - 1.0) > 1e-3
        or abs(adjustments.wb_g_gain - 1.0) > 1e-3
        or abs(adjustments.wb_b_gain - 1.0) > 1e-3
    ):
        gains = np.array(
            [adjustments.wb_r_gain, adjustments.wb_g_gain, adjustments.wb_b_gain],
            dtype=np.float32,
        )
        arr = np.clip(arr * gains, 0.0, 1.0)

    # 2. Exposure EV gamma adjustment
    if abs(adjustments.exposure_ev) > 1e-3:
        gamma = float(2.0 ** (-adjustments.exposure_ev * 0.62))
        arr = np.power(np.clip(arr, 1e-5, 1.0), gamma)

    # 3. Parametric Shadow Recovery & Highlight Roll-off on luminance mask
    y = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
    if adjustments.shadows > 1e-3:
        shadow_mask = np.power(1.0 - np.clip(y, 0.0, 1.0), 2.2)[:, :, None]
        arr = arr + adjustments.shadows * 0.42 * shadow_mask * (1.0 - arr)

    if adjustments.highlights < -1e-3:
        hi_amount = abs(adjustments.highlights)
        hi_mask = np.power(np.clip(y, 0.0, 1.0), 2.4)[:, :, None]
        arr = arr - hi_amount * 0.28 * hi_mask * arr

    # 4. S-Curve Midtone Contrast
    if abs(adjustments.contrast - 1.0) > 1e-3:
        c = adjustments.contrast
        arr = np.clip((arr - 0.5) * c + 0.5, 0.0, 1.0)

    # 5. Selective Vibrance (boosts muted colors while protecting saturated skin/neon)
    if adjustments.vibrance > 1e-3:
        luma = (0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2])[:, :, None]
        max_c = np.max(arr, axis=2, keepdims=True)
        min_c = np.min(arr, axis=2, keepdims=True)
        sat = max_c - min_c
        vib_weight = 1.0 + adjustments.vibrance * (1.0 - np.clip(sat * 1.4, 0.0, 1.0))
        arr = np.clip(luma + (arr - luma) * vib_weight, 0.0, 1.0)

    out_im = Image.fromarray(np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8), mode="RGB")

    # 6. Directional Lightroom Shading (Graduated Sky Filter, Subject Radial Spotlight, Dehaze, Split-Tone)
    if (
        abs(adjustments.graduated_sky_ev) > 1e-3
        or abs(adjustments.radial_spotlight_ev) > 1e-3
        or adjustments.dehaze > 1e-3
    ):
        out_im = apply_lightroom_shading_pil(
            out_im,
            adjustments,
            focus_cx=focus_cx,
            focus_cy=focus_cy,
        )

    # 7. Local Clarity (large-radius midtone micro-contrast via PIL Gaussian blur)
    if adjustments.clarity > 1e-3:
        radius = max(8, int(round(min(out_im.size) * 0.015)))
        blurred = out_im.filter(ImageFilter.GaussianBlur(radius=radius))
        base_np = np.asarray(out_im, dtype=np.float32)
        blur_np = np.asarray(blurred, dtype=np.float32)
        y_norm = (0.2126 * base_np[:, :, 0] + 0.7152 * base_np[:, :, 1] + 0.0722 * base_np[:, :, 2]) / 255.0
        mid_mask = (4.0 * y_norm * (1.0 - y_norm))[:, :, None]
        detail = (base_np - blur_np) * (adjustments.clarity * 0.65) * mid_mask
        out_im = Image.fromarray(np.clip(base_np + detail, 0, 255).astype(np.uint8), mode="RGB")

    return out_im


def build_photo_ffmpeg_filter(
    *,
    grade: str = "warm_cinema",
    lut_name: str | None = None,
    denoise: bool = False,
    vignette: bool = True,
    grain: float = 0.0,
) -> str:
    """Build the FFmpeg single-frame finishing filter chain (Denoise + 3D LUT + Grade + CAS + Vignette)."""
    stages: list[str] = []
    if denoise:
        stages.append("hqdn3d=2.2:1.8:3.0:2.2")
    effective_lut = lut_name or PHOTOGRAPHY_LUTS.get(grade)
    color_f = get_color_filter(grade, effective_lut)
    if color_f:
        stages.append(color_f)
    if vignette:
        stages.append("vignette=angle=PI/7")
    if grain > 0:
        strength = max(1, min(12, int(round(grain))))
        stages.append(f"noise=alls={strength}:allf=t")
    return ",".join(stages)


def enhance_photo(
    photo_path: Path | str,
    output_path: Path | str,
    *,
    grade: str = "warm_cinema",
    lut_name: str | None = None,
    auto_tone: bool = True,
    auto_tone_strength: float = 1.0,
    denoise: bool | None = None,
    vignette: bool = True,
    grain: float = 0.0,
    quality: int = 96,
    precomputed_metrics: PhotoMetrics | None = None,
) -> dict[str, Any]:
    """
    Upgrade a single still photograph using EXIF-aware Lightroom Auto-Tone + Directional Shading +
    FFmpeg 3D LUT (.cube) & Film Curves. Writes atomically via a `.partial` file and returns telemetry.
    """
    src = Path(photo_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Photo not found: {src}")

    dst = Path(output_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    metrics_before = precomputed_metrics if precomputed_metrics is not None else analyze_photo_metrics(src)
    with Image.open(src) as raw_im:
        upright_im = ImageOps.exif_transpose(raw_im).convert("RGB")

    resolved_grade = (
        metrics_before.recommended_grade
        if (not grade or str(grade).lower() == "auto")
        else str(grade)
    )
    cat_profile = SCENE_CATEGORY_PROFILES.get(metrics_before.scene_category, {})
    resolved_lut_name = (
        lut_name
        or (metrics_before.recommended_lut if (not grade or str(grade).lower() == "auto") else None)
        or PHOTOGRAPHY_LUTS.get(resolved_grade)
    )
    resolved_denoise = (
        bool(cat_profile.get("denoise", False))
        or (metrics_before.lighting_condition == "low_light_night")
        or (metrics_before.exif.exif_light_bucket == "night_low_light")
        if denoise is None
        else bool(denoise)
    )
    adjustments = compute_auto_tone_adjustments(
        metrics_before,
        strength=auto_tone_strength if auto_tone else 0.0,
        denoise=resolved_denoise,
        vignette=vignette,
        grain=grain,
    )

    pregraded_im = (
        apply_auto_tone_pil(
            upright_im,
            adjustments,
            focus_cx=metrics_before.focus_cx,
            focus_cy=metrics_before.focus_cy,
        )
        if auto_tone
        else upright_im
    )

    token = uuid.uuid4().hex[:8]
    tmp_in = dst.parent / f".{dst.stem}.{token}.pregrade.ppm"
    tmp_out = dst.parent / f".{dst.stem}.{token}.partial{dst.suffix or '.jpg'}"

    try:
        pregraded_im.save(tmp_in, format="PPM")
        vf = build_photo_ffmpeg_filter(
            grade=resolved_grade,
            lut_name=resolved_lut_name,
            denoise=adjustments.denoise,
            vignette=adjustments.vignette,
            grain=adjustments.grain,
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(tmp_in),
            "-vf",
            vf,
            "-frames:v",
            "1",
        ]
        if dst.suffix.lower() in {".jpg", ".jpeg"}:
            qscale = max(1, min(5, int(round((100 - max(80, min(100, quality))) / 4.0)) + 1))
            cmd.extend(["-q:v", str(qscale), "-pix_fmt", "yuvj444p"])
        cmd.append(str(tmp_out))

        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        if res.returncode != 0 or not tmp_out.is_file():
            pregraded_im.save(tmp_out, quality=quality, subsampling=0)

        _safe_replace(tmp_out, dst)
    finally:
        tmp_in.unlink(missing_ok=True)
        tmp_out.unlink(missing_ok=True)

    metrics_after = analyze_photo_metrics(dst)
    resolved_lut_path = resolve_lut(resolved_lut_name)
    loc_info = infer_photo_location_and_caption(src, metrics_before)
    return {
        "source_file": str(src),
        "output_file": str(dst),
        "scene_category": metrics_before.scene_category,
        "scene_label": SCENE_CATEGORY_PROFILES.get(metrics_before.scene_category, {}).get(
            "label", metrics_before.scene_category
        ),
        "location": loc_info["location"],
        "photo_type": loc_info["photo_type"],
        "caption": loc_info["caption"],
        "series_tag": loc_info["series_tag"],
        "instagram_series_id": loc_info["instagram_series_id"],
        "grade": resolved_grade,
        "lut": str(resolved_lut_path) if resolved_lut_path else None,
        "lut_name": resolved_lut_path.name if resolved_lut_path else resolved_lut_name,
        "shading_profile": adjustments.shading_profile,
        "exif": asdict(metrics_before.exif),
        "metrics_before": asdict(metrics_before),
        "metrics_after": asdict(metrics_after),
        "adjustments": asdict(adjustments),
    }


def render_carousel_slide(
    enhanced_photo_path: Path | str,
    output_slide_path: Path | str,
    *,
    aspect: str = "4:5",
    style: str = "gallery_matte",
    caption: str | None = None,
    series_tag: str | None = None,
    slide_index: int | None = None,
    total_slides: int | None = None,
    handle: str = "",
    quality: int = 96,
) -> Path:
    """
    Format an upgraded photograph into a social carousel slide (`4:5`, `1:1`, `9:16`, or `16:9`).
    Supports `gallery_matte`, `ambient_blur`, `full_bleed`, and `polaroid` styles.
    """
    if aspect not in CAROUSEL_ASPECT_DIMENSIONS:
        raise ValueError(f"Unsupported carousel aspect '{aspect}'. Choose from {list(CAROUSEL_ASPECT_DIMENSIONS)}")
    if style not in CAROUSEL_STYLES:
        raise ValueError(f"Unsupported carousel style '{style}'. Choose from {list(CAROUSEL_STYLES)}")

    canvas_w, canvas_h = CAROUSEL_ASPECT_DIMENSIONS[aspect]
    src = Path(enhanced_photo_path).resolve()
    dst = Path(output_slide_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as raw_im:
        photo = ImageOps.exif_transpose(raw_im).convert("RGB")

    pw, ph = photo.size

    if style == "full_bleed":
        canvas = ImageOps.fit(photo, (canvas_w, canvas_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        draw = ImageDraw.Draw(canvas)
        if caption or series_tag:
            grad_h = int(canvas_h * 0.16)
            overlay = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
            odraw = ImageDraw.Draw(overlay)
            for y in range(canvas_h - grad_h, canvas_h):
                alpha = int(165 * ((y - (canvas_h - grad_h)) / float(max(1, grad_h))))
                odraw.line([(0, y), (canvas_w, y)], fill=(8, 10, 14, alpha))
            canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
            draw = ImageDraw.Draw(canvas)
            if series_tag:
                f_tag = _load_font(20, bold=True)
                draw.text((48, canvas_h - 92), series_tag.upper(), fill=(235, 195, 110), font=f_tag)
            if caption:
                f_cap = _load_font(24, bold=False)
                draw.text((48, canvas_h - 58), caption, fill=(248, 246, 240), font=f_cap)

    elif style == "ambient_blur":
        bg = ImageOps.fit(photo, (canvas_w, canvas_h), method=Image.Resampling.BILINEAR)
        bg = bg.filter(ImageFilter.GaussianBlur(radius=38))
        bg_np = (np.asarray(bg, dtype=np.float32) * 0.52).astype(np.uint8)
        canvas = Image.fromarray(bg_np, mode="RGB")

        pad_x = int(canvas_w * 0.065)
        pad_top = int(canvas_h * 0.065)
        pad_bottom = int(canvas_h * (0.13 if (caption or series_tag) else 0.065))
        box_w = canvas_w - 2 * pad_x
        box_h = canvas_h - pad_top - pad_bottom

        scale = min(box_w / float(pw), box_h / float(ph))
        fg_w = max(1, int(round(pw * scale)))
        fg_h = max(1, int(round(ph * scale)))
        fg = photo.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

        shadow_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow_layer)
        fx = (canvas_w - fg_w) // 2
        fy = pad_top + (box_h - fg_h) // 2
        sdraw.rectangle([fx + 6, fy + 10, fx + fg_w + 6, fy + fg_h + 10], fill=(0, 0, 0, 140))
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=16))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), shadow_layer).convert("RGB")

        draw = ImageDraw.Draw(canvas)
        draw.rectangle([fx - 3, fy - 3, fx + fg_w + 2, fy + fg_h + 2], fill=(248, 246, 242))
        canvas.paste(fg, (fx, fy))
        draw = ImageDraw.Draw(canvas)

        if series_tag:
            f_tag = _load_font(18, bold=True)
            draw.text((fx, fy + fg_h + 22), series_tag.upper(), fill=(235, 195, 110), font=f_tag)
        if caption:
            f_cap = _load_font(22, bold=False)
            draw.text((fx, fy + fg_h + (48 if series_tag else 24)), caption, fill=(245, 243, 238), font=f_cap)

    elif style == "polaroid":
        canvas = Image.new("RGB", (canvas_w, canvas_h), (246, 243, 236))
        margin_x = int(canvas_w * 0.08)
        margin_top = int(canvas_h * 0.07)
        margin_bottom = int(canvas_h * 0.20)
        box_w = canvas_w - 2 * margin_x
        box_h = canvas_h - margin_top - margin_bottom
        fg = ImageOps.fit(photo, (box_w, box_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        canvas.paste(fg, (margin_x, margin_top))
        draw = ImageDraw.Draw(canvas)
        draw.rectangle(
            [margin_x - 1, margin_top - 1, margin_x + box_w, margin_top + box_h],
            outline=(218, 214, 205),
            width=2,
        )
        if caption:
            f_cap = _load_font(24, bold=True)
            draw.text((margin_x + 8, margin_top + box_h + 36), caption, fill=(38, 36, 34), font=f_cap)
        if series_tag or handle:
            sub = " • ".join([p for p in (series_tag, handle) if p])
            f_sub = _load_font(19, bold=False)
            draw.text((margin_x + 8, margin_top + box_h + 80), sub, fill=(115, 110, 102), font=f_sub)

    else:
        # Default: "gallery_matte" — Fine-art museum warm alabaster matte frame
        matte_bg = (250, 248, 243)
        canvas = Image.new("RGB", (canvas_w, canvas_h), matte_bg)

        pad_x = int(canvas_w * 0.075)
        pad_top = int(canvas_h * 0.07)
        pad_bottom = int(canvas_h * (0.145 if (caption or series_tag) else 0.085))
        box_w = canvas_w - 2 * pad_x
        box_h = canvas_h - pad_top - pad_bottom

        scale = min(box_w / float(pw), box_h / float(ph))
        fg_w = max(1, int(round(pw * scale)))
        fg_h = max(1, int(round(ph * scale)))
        fg = photo.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

        fx = (canvas_w - fg_w) // 2
        fy = pad_top + (box_h - fg_h) // 2

        shadow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        sdraw.rectangle([fx + 4, fy + 8, fx + fg_w + 4, fy + fg_h + 8], fill=(20, 18, 15, 42))
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=12))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), shadow).convert("RGB")
        canvas.paste(fg, (fx, fy))

        draw = ImageDraw.Draw(canvas)
        footer_y = fy + fg_h + 24
        if series_tag:
            f_tag = _load_font(17, bold=True)
            draw.text((fx, footer_y), series_tag.upper(), fill=(150, 118, 62), font=f_tag)
            footer_y += 26
        if caption:
            f_cap = _load_font(21, bold=False)
            draw.text((fx, footer_y), caption, fill=(36, 34, 31), font=f_cap)

        if slide_index is not None and total_slides is not None:
            counter_txt = f"{slide_index:02d} / {total_slides:02d}"
            f_cnt = _load_font(17, bold=False)
            bbox = draw.textbbox((0, 0), counter_txt, font=f_cnt)
            tw = bbox[2] - bbox[0]
            draw.text((fx + fg_w - tw, fy + fg_h + 24), counter_txt, fill=(140, 135, 126), font=f_cnt)

    token = uuid.uuid4().hex[:8]
    tmp_out = dst.parent / f".{dst.stem}.{token}.partial{dst.suffix or '.jpg'}"
    try:
        canvas.save(tmp_out, quality=quality, subsampling=0)
        _safe_replace(tmp_out, dst)
    finally:
        tmp_out.unlink(missing_ok=True)
    return dst


def render_carousel_cover_slide(
    hero_photo_path: Path | str,
    output_slide_path: Path | str,
    *,
    title: str,
    subtitle: str = "",
    series_tag: str = "PHOTOGRAPHY ARCHIVE",
    handle: str = "",
    aspect: str = "4:5",
    quality: int = 96,
) -> Path:
    """Render an editorial Cover Slide (`00_cover.jpg`) for Instagram / LinkedIn Carousels."""
    if aspect not in CAROUSEL_ASPECT_DIMENSIONS:
        raise ValueError(f"Unsupported carousel aspect '{aspect}'")
    canvas_w, canvas_h = CAROUSEL_ASPECT_DIMENSIONS[aspect]
    src = Path(hero_photo_path).resolve()
    dst = Path(output_slide_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as raw_im:
        photo = ImageOps.exif_transpose(raw_im).convert("RGB")

    canvas = ImageOps.fit(photo, (canvas_w, canvas_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))

    overlay = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for y in range(canvas_h):
        norm_y = y / float(max(1, canvas_h - 1))
        if norm_y < 0.28:
            t = 1.0 - (norm_y / 0.28)
            alpha = int(round(105 * (t * t)))
        elif norm_y > 0.48:
            t = (norm_y - 0.48) / 0.52
            alpha = int(round(215 * (t * t)))
        else:
            alpha = 0
        odraw.line([(0, y), (canvas_w, y)], fill=(10, 12, 16, alpha))

    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    margin_x = int(canvas_w * 0.075)
    f_series = _load_font(20, bold=True)
    draw.text((margin_x, int(canvas_h * 0.06)), series_tag.upper(), fill=(238, 198, 108), font=f_series)
    draw.rectangle([margin_x, int(canvas_h * 0.09), margin_x + 72, int(canvas_h * 0.09) + 3], fill=(238, 198, 108))

    f_title = _load_font(50, bold=True)
    f_sub = _load_font(24, bold=False)
    f_meta = _load_font(20, bold=True)

    words = title.upper().split()
    lines: list[str] = []
    cur: list[str] = []
    max_text_w = canvas_w - 2 * margin_x
    for w in words:
        candidate = " ".join(cur + [w])
        bbox = draw.textbbox((0, 0), candidate, font=f_title)
        if (bbox[2] - bbox[0]) <= max_text_w or not cur:
            cur.append(w)
        else:
            lines.append(" ".join(cur))
            cur = [w]
    if cur:
        lines.append(" ".join(cur))

    line_h = 60
    base_y = canvas_h - int(canvas_h * 0.16) - len(lines) * line_h
    for idx, line in enumerate(lines):
        draw.text((margin_x, base_y + idx * line_h), line, fill=(250, 248, 244), font=f_title)

    sub_y = base_y + len(lines) * line_h + 14
    if subtitle:
        draw.text((margin_x, sub_y), subtitle, fill=(220, 216, 208), font=f_sub)
        sub_y += 44

    footer_y = canvas_h - int(canvas_h * 0.065)
    draw.text((margin_x, footer_y), handle, fill=(238, 198, 108), font=f_meta)
    swipe_txt = "SWIPE FOR SERIES  ->"
    sbbox = draw.textbbox((0, 0), swipe_txt, font=f_meta)
    draw.text((canvas_w - margin_x - (sbbox[2] - sbbox[0]), footer_y), swipe_txt, fill=(245, 242, 235), font=f_meta)

    token = uuid.uuid4().hex[:8]
    tmp_out = dst.parent / f".{dst.stem}.{token}.partial{dst.suffix or '.jpg'}"
    try:
        canvas.save(tmp_out, quality=quality, subsampling=0)
        _safe_replace(tmp_out, dst)
    finally:
        tmp_out.unlink(missing_ok=True)
    return dst


def extract_hero_stills_from_videos(
    footage_dir: Path | str,
    output_raw_dir: Path | str,
    *,
    max_stills: int = 8,
) -> list[Path]:
    """
    Extract the sharpest, best-exposed full-resolution hero frame from video clips
    in `footage_dir` when creating a photo upgrade / carousel set from video footage.
    """
    fdir = Path(footage_dir).resolve()
    out_dir = Path(output_raw_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    videos = sorted([p for p in fdir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS])
    if not videos or max_stills <= 0:
        return []

    if len(videos) > max_stills:
        indices = [int(round(i * (len(videos) - 1) / float(max(1, max_stills - 1)))) for i in range(max_stills)]
        selected_videos = [videos[i] for i in dict.fromkeys(indices)]
    else:
        selected_videos = videos[:max_stills]

    extracted: list[Path] = []
    for idx, vid in enumerate(selected_videos, start=1):
        probe_cmd = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(vid),
        ]
        pr = subprocess.run(probe_cmd, capture_output=True, text=True, encoding="utf-8")
        try:
            dur = float((pr.stdout or "4.0").strip())
        except ValueError:
            dur = 4.0
        ts = max(0.5, min(dur - 0.3, dur * 0.38))

        dst = out_dir / f"hero_{idx:02d}_{vid.stem}.jpg"
        token = uuid.uuid4().hex[:8]
        tmp_out = out_dir / f".{dst.stem}.{token}.partial.jpg"
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{ts:.3f}",
            "-i",
            str(vid),
            "-frames:v",
            "1",
            "-q:v",
            "1",
            str(tmp_out),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        if res.returncode == 0 and tmp_out.is_file():
            _safe_replace(tmp_out, dst)
            extracted.append(dst)
        else:
            tmp_out.unlink(missing_ok=True)

    return extracted


def generate_before_after_sheet(
    pairs: Sequence[tuple[Path, Path]],
    output_sheet_path: Path | str,
    *,
    title: str = "VIDEOPHY EXIF AUTO-TONE, DIRECTIONAL SHADING & 3D LUT QC",
    max_pairs: int = 8,
) -> Path:
    """
    Generate a side-by-side Before (Original) vs After (EXIF Auto-Tone + Directional Shading + 3D LUT)
    visual QC contact sheet with camera EXIF and luminance telemetry.
    """
    dst = Path(output_sheet_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    selected = list(pairs)[: max(1, max_pairs)]

    cols = 2
    rows = max(1, math.ceil(len(selected) / float(cols)))

    pair_w = 920
    pair_h = 360
    header_h = 68
    pad = 20

    sheet_w = cols * pair_w + (cols + 1) * pad
    sheet_h = header_h + rows * pair_h + (rows + 1) * pad

    sheet = Image.new("RGB", (sheet_w, sheet_h), (18, 20, 24))
    draw = ImageDraw.Draw(sheet)

    f_header = _load_font(25, bold=True)
    f_label = _load_font(15, bold=True)
    f_meta = _load_font(13, bold=False)

    draw.text((pad, 20), title, fill=(238, 198, 108), font=f_header)

    thumb_w = (pair_w - 30) // 2
    thumb_h = pair_h - 68

    for idx, (before_p, after_p) in enumerate(selected):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (pair_w + pad)
        y0 = header_h + pad + r * (pair_h + pad)

        draw.rectangle([x0, y0, x0 + pair_w, y0 + pair_h], fill=(28, 31, 38), outline=(55, 60, 72), width=1)

        b_met = analyze_photo_metrics(before_p)
        with Image.open(before_p) as bim:
            b_rgb = ImageOps.exif_transpose(bim).convert("RGB")
            b_thumb = ImageOps.fit(b_rgb, (thumb_w, thumb_h), method=Image.Resampling.LANCZOS)

        a_met = analyze_photo_metrics(after_p)
        with Image.open(after_p) as aim:
            a_rgb = ImageOps.exif_transpose(aim).convert("RGB")
            a_thumb = ImageOps.fit(a_rgb, (thumb_w, thumb_h), method=Image.Resampling.LANCZOS)

        bx = x0 + 10
        by = y0 + 10
        ax = bx + thumb_w + 10
        ay = by

        sheet.paste(b_thumb, (bx, by))
        sheet.paste(a_thumb, (ax, ay))

        draw.rectangle([bx + 8, by + 8, bx + 98, by + 30], fill=(15, 17, 20))
        draw.text((bx + 14, by + 11), "BEFORE", fill=(200, 205, 212), font=f_label)

        draw.rectangle([ax + 8, ay + 8, ax + 92, ay + 30], fill=(175, 132, 42))
        draw.text((ax + 14, ay + 11), "AFTER", fill=(255, 252, 245), font=f_label)

        info_y1 = by + thumb_h + 8
        info_y2 = info_y1 + 20
        loc_meta = infer_photo_location_and_caption(before_p, b_met)
        b_info = f"{before_p.name[:18]} | [{b_met.scene_category}]"
        a_info = f"Grade: {b_met.recommended_grade} | Shade: {b_met.shading_profile}"
        draw.text((bx, info_y1), b_info, fill=(190, 196, 206), font=f_meta)
        draw.text((ax, info_y1), a_info, fill=(238, 198, 108), font=f_meta)
        draw.text((bx, info_y2), f"{loc_meta['caption'][:66]}", fill=(168, 175, 186), font=f_meta)
        draw.text(
            (ax, info_y2),
            f"Med: {b_met.luma_p50:.2f}->{a_met.luma_p50:.2f} | DR: {b_met.dynamic_range:.2f}->{a_met.dynamic_range:.2f} | Sat: {a_met.saturation_mean:.2f}",
            fill=(210, 216, 224),
            font=f_meta,
        )

    token = uuid.uuid4().hex[:8]
    tmp_out = dst.parent / f".{dst.stem}.{token}.partial.png"
    try:
        sheet.save(tmp_out, format="PNG")
        _safe_replace(tmp_out, dst)
    finally:
        tmp_out.unlink(missing_ok=True)
    return dst


def _link_or_copy(src: Path, dst: Path) -> None:
    """Create a hardlink (or copy across volumes) from `src` to `dst`."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def enhance_photo_collection(
    footage_dir: Path | str,
    output_dir: Path | str,
    *,
    grade: str = "warm_cinema",
    lut_name: str | None = None,
    auto_tone: bool = True,
    auto_tone_strength: float = 1.0,
    denoise: bool | None = None,
    vignette: bool = True,
    grain: float = 0.0,
    carousel: bool = True,
    carousel_aspect: str = "4:5",
    carousel_style: str = "gallery_matte",
    carousel_limit: int = 10,
    title: str | None = None,
    subtitle: str | None = None,
    series_tag: str | None = None,
    captions: Sequence[str] | None = None,
    handle: str = "",
    extract_video_stills: bool = False,
    max_video_stills: int = 8,
    qc_sheet_path: Path | str | None = None,
    smart_cull: bool = False,
    categorize: bool = False,
    min_sharpness: float = 3.2,
    duplicate_hash_distance: int = 12,
) -> dict[str, Any]:
    """
    Batch-profile, sort, categorize, and upgrade photos in `footage_dir`:
    - Extracts physical EXIF telemetry (`DateTimeOriginal`, `BrightnessValue`, `ISO`, `ExposureTime`,
      `FNumber`, `FocalLengthIn35mmFilm`, `DigitalZoomRatio`) for every photo and sorts chronologically.
    - When `smart_cull=True`: runs perceptual dHash burst de-duplication & blur/exposure filtering.
    - When `categorize=True`: classifies every photo using EXIF + vision into 8 photography categories,
      applies each category's matched 3D `.cube` LUT + directional Lightroom shading, and organizes outputs into:
      1. `categories/<scene_category>/` (with per-category masters & carousels)
      2. `timeline_by_date/<YYYY-MM_season>/` (chronological EXIF capture date archive)
      3. `by_lens/<lens_role>/` (grouped by optical focal length: 13mm, 23mm, 25mm, 69mm, 230mm).
    """
    src_dir = Path(footage_dir).resolve()
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Footage directory not found: {src_dir}")

    out_root = Path(output_dir).resolve()
    masters_dir = out_root / "masters"
    carousel_dir = out_root / f"carousel_{carousel_aspect.replace(':', 'x')}_{carousel_style}"
    masters_dir.mkdir(parents=True, exist_ok=True)

    all_photos = sorted([p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() in PHOTO_EXTENSIONS])
    extracted_dir = out_root / "_extracted_video_stills"
    if extract_video_stills or not all_photos:
        extracted = extract_hero_stills_from_videos(src_dir, extracted_dir, max_stills=max_video_stills)
        all_photos.extend(extracted)

    if not all_photos:
        raise RuntimeError(f"No photos or extractable video clips found in '{src_dir}'")

    # 1. EXIF-Driven Profiling & Smart Culling
    cull_decisions = cull_photo_collection(
        all_photos,
        min_sharpness=min_sharpness,
        duplicate_hash_distance=duplicate_hash_distance,
    )
    # Sort decisions chronologically by EXIF capture timestamp when present
    cull_decisions.sort(
        key=lambda d: (
            d.metrics.exif.timestamp if d.metrics.exif.timestamp is not None else float("inf"),
            d.path,
        )
    )
    decision_by_path = {Path(d.path).resolve(): d for d in cull_decisions}

    # Summarize collection-wide EXIF profile (Camera models, Lenses, Light buckets, Capture months)
    exif_cameras: dict[str, int] = {}
    exif_lenses: dict[str, int] = {}
    exif_light_buckets: dict[str, int] = {}
    exif_months: dict[str, int] = {}
    all_scene_counts: dict[str, int] = {}
    for d in cull_decisions:
        ex = d.metrics.exif
        cam_key = f"{ex.camera_make} {ex.camera_model}".strip() or "Unknown Camera"
        exif_cameras[cam_key] = exif_cameras.get(cam_key, 0) + 1
        exif_lenses[ex.lens_role] = exif_lenses.get(ex.lens_role, 0) + 1
        exif_light_buckets[ex.exif_light_bucket] = exif_light_buckets.get(ex.exif_light_bucket, 0) + 1
        if ex.month_key:
            exif_months[ex.month_key] = exif_months.get(ex.month_key, 0) + 1
        all_scene_counts[d.scene_category] = all_scene_counts.get(d.scene_category, 0) + 1

    primary_camera = max(exif_cameras.items(), key=lambda kv: kv[1])[0] if exif_cameras else ""
    sorted_months = sorted(exif_months.keys())
    date_span_label = (
        f"{sorted_months[0]} to {sorted_months[-1]}"
        if len(sorted_months) >= 2
        else (sorted_months[0] if sorted_months else "")
    )

    culling_summary: dict[str, Any] = {
        "enabled": bool(smart_cull),
        "total_scanned": len(all_photos),
        "selected_keepers": sum(1 for d in cull_decisions if d.status == "selected"),
        "burst_alternates": sum(1 for d in cull_decisions if d.status == "burst_alternate"),
        "rejected_blurry": sum(1 for d in cull_decisions if d.status == "reject_blurry"),
        "rejected_exposure": sum(1 for d in cull_decisions if d.status == "reject_exposure"),
        "rejected_utility_doc": sum(1 for d in cull_decisions if d.status == "reject_utility_doc"),
        "exif_collection_profile": {
            "primary_camera": primary_camera,
            "date_span": date_span_label,
            "cameras": exif_cameras,
            "optical_lenses": exif_lenses,
            "light_meter_buckets": exif_light_buckets,
            "capture_months": dict(sorted(exif_months.items())),
            "scene_categories_all_photos": all_scene_counts,
        },
        "decisions": [
            {
                "file": Path(d.path).name,
                "path": d.path,
                "status": d.status,
                "reason": d.reason,
                "cluster_id": d.cluster_id,
                "winner_file": Path(d.winner_path).name if d.winner_path else None,
                "quality_score": d.quality_score,
                "scene_category": d.scene_category,
                "recommended_grade": d.recommended_grade,
                "recommended_lut": d.metrics.recommended_lut,
                "shading_profile": d.metrics.shading_profile,
                "exif_telemetry": d.metrics.exif.telemetry_badge,
                "exif_lens_role": d.metrics.exif.lens_role,
                "exif_light_bucket": d.metrics.exif.exif_light_bucket,
                "exif_brightness_ev": d.metrics.exif.brightness_ev,
                "exif_iso": d.metrics.exif.iso,
                "exif_shutter": d.metrics.exif.shutter_label,
                "exif_date": d.metrics.exif.date_ymd,
            }
            for d in cull_decisions
        ],
    }

    if smart_cull:
        cull_dir = out_root / "_culling"
        alternates_dir = cull_dir / "burst_alternates"
        rejects_dir = cull_dir / "rejects"
        cull_dir.mkdir(parents=True, exist_ok=True)
        same_drive = src_dir.drive.lower() == out_root.drive.lower()
        copy_cull_files = same_drive or len(all_photos) <= 50
        if copy_cull_files:
            for d in cull_decisions:
                p = Path(d.path)
                if d.status == "burst_alternate":
                    _link_or_copy(p, alternates_dir / p.name)
                elif d.status.startswith("reject_"):
                    _link_or_copy(p, rejects_dir / p.name)
        (cull_dir / "culling_report.json").write_text(
            json.dumps(culling_summary, indent=2),
            encoding="utf-8",
        )
        selected_decisions = [d for d in cull_decisions if d.status == "selected"]
        if not selected_decisions:
            selected_decisions = [max(cull_decisions, key=lambda item: item.quality_score)]
        # Upgrade ALL selected keeper photos (no artificial cap)
        photos = [Path(d.path) for d in selected_decisions]
    else:
        photos = [Path(d.path) for d in cull_decisions if not d.status.startswith("reject_utility_doc")]
        if not photos:
            photos = [Path(d.path) for d in cull_decisions]

    # Clean masters_dir before writing new upgraded set
    if masters_dir.exists():
        shutil.rmtree(masters_dir, ignore_errors=True)
    masters_dir.mkdir(parents=True, exist_ok=True)

    # 2. Upgrade All Keeper Photos in Parallel (using per-scene 3D LUT + Directional Shading when categorize=True)
    from concurrent.futures import ThreadPoolExecutor

    effective_grade = "auto" if (categorize and grade in ("warm_cinema", "auto", None, "")) else grade

    def _upgrade_one(args_tuple: tuple[int, Path]) -> tuple[Path, Path, dict[str, Any]]:
        idx, photo_path = args_tuple
        d_info = decision_by_path.get(photo_path.resolve())
        master_out = masters_dir / f"{idx:03d}_{photo_path.stem}_upgraded.jpg"
        rec = enhance_photo(
            photo_path,
            master_out,
            grade=effective_grade,
            lut_name=lut_name,
            auto_tone=auto_tone,
            auto_tone_strength=auto_tone_strength,
            denoise=denoise,
            vignette=vignette,
            grain=grain,
            precomputed_metrics=d_info.metrics if d_info is not None else None,
        )
        if d_info is not None:
            rec["cull_status"] = d_info.status
            rec["cull_reason"] = d_info.reason
            rec["cluster_id"] = d_info.cluster_id
            rec["quality_score"] = d_info.quality_score
        return photo_path, master_out, rec

    indexed_photos = list(enumerate(photos, start=1))
    if len(indexed_photos) > 2:
        workers = min(12, (os.cpu_count() or 4) * 2)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_upgrade_one, indexed_photos))
    else:
        results = [_upgrade_one(item) for item in indexed_photos]

    upgraded_records: list[dict[str, Any]] = [r[2] for r in results]
    before_after_pairs: list[tuple[Path, Path]] = [(r[0], r[1]) for r in results]

    def _photo_score(i: int) -> float:
        m = upgraded_records[i]["metrics_after"]
        sat_pen = 12.0 if float(m["saturation_mean"]) < 0.18 else 0.0
        return float(m["sharpness_score"]) * 0.6 + float(m["dynamic_range"]) * 25.0 + float(m["saturation_mean"]) * 18.0 - sat_pen

    # 3. Organize by Scene Category, Timeline, Lens Role & Instagram Series when `categorize=True`
    categories_summary: dict[str, dict[str, Any]] = {}
    timeline_summary: dict[str, list[str]] = {}
    lens_summary: dict[str, list[str]] = {}
    instagram_series_summary: dict[str, dict[str, Any]] = {}

    category_editorial_subtitles: dict[str, str] = {
        "night_and_neon": "Evening Heritage Walks, Illuminated Arcades & Festive Lights",
        "food_and_cafe": "Artisan Sourdough Brunch, Home Baking, Cream Tea & Curries",
        "portraits_and_people": "Campus Golden Hour, Lab Team & Academic Milestones",
        "telephoto_and_details": "Periscope Lunar Studies, Sunrise Trees & Distant Spires",
        "golden_hour_and_autumn": "Warm Sunset Horizons, Sunlit Petals & Low-Angle Glow",
        "nature_and_foliage": "Spring Cherry Blossoms, Parkland Canopies & Botanicals",
        "coastal_and_sky": "Grand Union Canal, River Thames & Open Blue Horizons",
        "architecture_and_street": "London Landmarks, Wrexham Heritage & Historic Streets",
    }

    if categorize:
        categories_root = out_root / "categories"
        timeline_root = out_root / "timeline_by_date"
        lens_root = out_root / "by_lens"
        for folder in (categories_root, timeline_root, lens_root):
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)

        grouped_indices: dict[str, list[int]] = {}
        for idx, rec in enumerate(upgraded_records):
            cat_key = str(rec.get("scene_category") or "architecture_and_street")
            grouped_indices.setdefault(cat_key, []).append(idx)

            # Populate Chronological Month/Season Timeline
            ex_dict = rec.get("exif") or {}
            m_key = str(ex_dict.get("month_key") or "undated")
            season_str = str(ex_dict.get("season") or "")
            timeline_bucket = f"{m_key}_{season_str}".strip("_")
            src_master = Path(rec["output_file"])
            dst_time = timeline_root / timeline_bucket / src_master.name
            _link_or_copy(src_master, dst_time)
            timeline_summary.setdefault(timeline_bucket, []).append(str(dst_time))

            # Populate Optical Lens Archive
            lens_bucket = str(ex_dict.get("lens_role") or "unknown_lens")
            dst_lens = lens_root / lens_bucket / src_master.name
            _link_or_copy(src_master, dst_lens)
            lens_summary.setdefault(lens_bucket, []).append(str(dst_lens))

        for cat_key, idx_list in sorted(grouped_indices.items()):
            profile = SCENE_CATEGORY_PROFILES.get(cat_key, SCENE_CATEGORY_PROFILES["architecture_and_street"])
            cat_dir = categories_root / cat_key
            cat_masters_dir = cat_dir / "masters"
            cat_style = str(profile.get("carousel_style") or carousel_style)
            cat_carousel_dir = cat_dir / f"carousel_{carousel_aspect.replace(':', 'x')}_{cat_style}"
            cat_masters_dir.mkdir(parents=True, exist_ok=True)

            cat_master_files: list[str] = []
            for local_num, r_idx in enumerate(idx_list, start=1):
                rec = upgraded_records[r_idx]
                src_master = Path(rec["output_file"])
                dst_cat_master = cat_masters_dir / f"{local_num:03d}_{Path(rec['source_file']).stem}_{rec['grade']}.jpg"
                _link_or_copy(src_master, dst_cat_master)
                cat_master_files.append(str(dst_cat_master))

            cat_carousel_files: list[str] = []
            if carousel and idx_list:
                cat_carousel_dir.mkdir(parents=True, exist_ok=True)
                cat_label = str(profile.get("label") or cat_key.replace("_", " ").title())
                cat_series_tag = series_tag or f"INSTAGRAM VISUAL SERIES • {cat_label.upper()}"
                hero_r_idx = max(idx_list, key=_photo_score)
                cat_cover = cat_carousel_dir / "00_cover.jpg"
                render_carousel_cover_slide(
                    Path(upgraded_records[hero_r_idx]["output_file"]),
                    cat_cover,
                    title=cat_label.upper(),
                    subtitle=subtitle or category_editorial_subtitles.get(cat_key, cat_label),
                    series_tag=cat_series_tag,
                    handle=handle,
                    aspect=carousel_aspect,
                )
                cat_carousel_files.append(str(cat_cover))

                # Spread carousel slides across the category's chronological span
                target_cat_k = max(1, min(carousel_limit, len(idx_list)))
                if len(idx_list) <= target_cat_k:
                    cat_selected = list(idx_list)
                else:
                    cat_selected = []
                    n_cat = len(idx_list)
                    for b in range(target_cat_k):
                        s_i = int(round(b * n_cat / float(target_cat_k)))
                        e_i = max(s_i + 1, int(round((b + 1) * n_cat / float(target_cat_k))))
                        bucket = [idx_list[j] for j in range(s_i, min(e_i, n_cat)) if idx_list[j] not in cat_selected]
                        if bucket:
                            cat_selected.append(max(bucket, key=_photo_score))
                    cat_selected.sort()

                for s_num, r_idx in enumerate(cat_selected, start=1):
                    rec = upgraded_records[r_idx]
                    slide_cap = str(rec.get("caption") or f"{rec.get('location', '')} • {rec.get('photo_type', '')}")
                    slide_tag = str(rec.get("series_tag") or cat_series_tag)
                    slide_out = cat_carousel_dir / f"slide_{s_num:02d}_{Path(rec['source_file']).stem}.jpg"
                    render_carousel_slide(
                        Path(rec["output_file"]),
                        slide_out,
                        aspect=carousel_aspect,
                        style=cat_style,
                        caption=slide_cap,
                        series_tag=slide_tag,
                        slide_index=s_num,
                        total_slides=len(cat_selected),
                        handle=handle,
                    )
                    cat_carousel_files.append(str(slide_out))

            categories_summary[cat_key] = {
                "label": profile.get("label", cat_key),
                "recommended_grade": profile.get("grade", "classic_chrome_street"),
                "recommended_lut": profile.get("lut", "Classic_Chrome_Architectural.cube"),
                "shading_profile": profile.get("shading_profile", "architectural_vignette"),
                "carousel_style": cat_style,
                "count": len(idx_list),
                "masters_dir": str(cat_masters_dir),
                "carousel_dir": str(cat_carousel_dir) if cat_carousel_files else None,
                "masters": cat_master_files,
                "carousel_slides": cat_carousel_files,
            }

        if carousel and upgraded_records:
            instagram_series_summary = build_instagram_series_packs(
                upgraded_records,
                out_root,
                carousel_aspect=carousel_aspect,
                carousel_limit=carousel_limit,
                handle=handle,
                render_cover_fn=render_carousel_cover_slide,
                render_slide_fn=render_carousel_slide,
                link_or_copy_fn=_link_or_copy,
                photo_score_fn=_photo_score,
            )

    # 4. Top-Level Portfolio Carousel & QC Sheet (Balanced Showcase Across All Series / Timeline)
    target_k = max(1, min(carousel_limit, len(upgraded_records)))
    if len(upgraded_records) <= target_k:
        selected_carousel_indices = list(range(len(upgraded_records)))
    elif instagram_series_summary:
        selected_carousel_indices = []
        # First take the hero frame from each Instagram Series so all 8 themes & LUTs are represented
        for s_id in sorted(instagram_series_summary.keys()):
            h_idx = instagram_series_summary[s_id].get("hero_record_index")
            if isinstance(h_idx, int) and 0 <= h_idx < len(upgraded_records) and h_idx not in selected_carousel_indices:
                selected_carousel_indices.append(h_idx)
                if len(selected_carousel_indices) >= target_k:
                    break
        # Fill any remaining slots up to target_k from the second-best frame in the largest travel/heritage series
        if len(selected_carousel_indices) < target_k:
            for s_id in sorted(instagram_series_summary.keys()):
                for cand_idx in instagram_series_summary[s_id].get("selected_record_indices") or []:
                    if isinstance(cand_idx, int) and cand_idx not in selected_carousel_indices:
                        selected_carousel_indices.append(cand_idx)
                        break
                if len(selected_carousel_indices) >= target_k:
                    break
        selected_carousel_indices.sort()
    else:
        selected_carousel_indices = []
        n_total = len(upgraded_records)
        for b in range(target_k):
            start_i = int(round(b * n_total / float(target_k)))
            end_i = max(start_i + 1, int(round((b + 1) * n_total / float(target_k))))
            bucket = [idx for idx in range(start_i, min(end_i, n_total)) if idx not in selected_carousel_indices]
            if bucket:
                best_in_bucket = max(bucket, key=_photo_score)
                selected_carousel_indices.append(best_in_bucket)
        selected_carousel_indices.sort()

    carousel_files: list[str] = []
    if carousel and selected_carousel_indices:
        if carousel_dir.exists():
            shutil.rmtree(carousel_dir, ignore_errors=True)
        carousel_dir.mkdir(parents=True, exist_ok=True)
        resolved_series = series_tag or "VISUAL DIARY • TRAVEL, HERITAGE & SOLO LIVING"
        resolved_title = title or "UK TRAVEL, HERITAGE & DAILY STORIES"
        resolved_subtitle = subtitle or "London • North Wales • Leicester • Loughborough"
        if resolved_title:
            london_hero = (instagram_series_summary.get("01_london_westminster_tower_bridge_ucl") or {}).get(
                "hero_record_index"
            )
            if isinstance(london_hero, int) and 0 <= london_hero < len(upgraded_records):
                hero_idx = london_hero
            else:
                mid_onward = selected_carousel_indices[len(selected_carousel_indices) // 3 :] or selected_carousel_indices
                hero_idx = max(mid_onward, key=_photo_score)
            cover_source = Path(upgraded_records[hero_idx]["output_file"])
            cover_path = carousel_dir / "00_cover.jpg"
            render_carousel_cover_slide(
                cover_source,
                cover_path,
                title=resolved_title,
                subtitle=resolved_subtitle,
                series_tag=resolved_series,
                handle=handle,
                aspect=carousel_aspect,
            )
            carousel_files.append(str(cover_path))

        total_slides = len(selected_carousel_indices)
        for slide_num, rec_idx in enumerate(selected_carousel_indices, start=1):
            rec = upgraded_records[rec_idx]
            master_path = Path(rec["output_file"])
            if captions and (slide_num - 1) < len(captions):
                slide_caption = captions[slide_num - 1]
            elif rec.get("caption"):
                slide_caption = str(rec["caption"])
            else:
                slide_caption = f"{rec.get('scene_label', '')} • {subtitle or title or ''}".strip(" •")
            slide_tag = str(rec.get("series_tag") or resolved_series)
            slide_out = carousel_dir / f"slide_{slide_num:02d}_{Path(rec['source_file']).stem}.jpg"
            render_carousel_slide(
                master_path,
                slide_out,
                aspect=carousel_aspect,
                style=carousel_style,
                caption=slide_caption,
                series_tag=slide_tag,
                slide_index=slide_num,
                total_slides=total_slides,
                handle=handle,
            )
            carousel_files.append(str(slide_out))

    resolved_qc = (
        Path(qc_sheet_path).resolve()
        if qc_sheet_path
        else out_root / f"qc_before_after_{src_dir.name}.png"
    )
    qc_pairs = [before_after_pairs[i] for i in selected_carousel_indices] if selected_carousel_indices else before_after_pairs
    generate_before_after_sheet(
        qc_pairs,
        resolved_qc,
        title=f"VIDEOPHY LIGHTROOM AUTO-TONE, SHADING & 3D LUT QC — {len(upgraded_records)} UPGRADED MASTERS",
    )

    manifest = {
        "footage_dir": str(src_dir),
        "output_dir": str(out_root),
        "masters_dir": str(masters_dir),
        "carousel_dir": str(carousel_dir) if carousel_files else None,
        "qc_sheet": str(resolved_qc),
        "grade": effective_grade,
        "lut": str(resolve_lut(lut_name)) if resolve_lut(lut_name) else None,
        "auto_tone": auto_tone,
        "auto_tone_strength": auto_tone_strength,
        "smart_cull": bool(smart_cull),
        "categorize": bool(categorize),
        "carousel_aspect": carousel_aspect,
        "carousel_style": carousel_style,
        "total_photos_scanned": len(all_photos),
        "total_photos_upgraded": len(upgraded_records),
        "exif_collection_profile": culling_summary["exif_collection_profile"],
        "culling_summary": culling_summary,
        "categories": categories_summary,
        "instagram_series": instagram_series_summary,
        "timeline_by_date": {k: len(v) for k, v in sorted(timeline_summary.items())},
        "by_lens": {k: len(v) for k, v in sorted(lens_summary.items())},
        "carousel_slides": carousel_files,
        "photos": upgraded_records,
    }
    manifest_path = out_root / "photo_upgrade_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def categorize_and_enhance_photos(
    footage_dir: Path | str,
    output_dir: Path | str,
    **kwargs: Any,
) -> dict[str, Any]:
    """
    Convenience entry point that enables EXIF Smart Culling (`smart_cull=True`),
    EXIF + Vision Scene Categorization (`categorize=True`), and Per-Category 3D LUT + Shading (`grade='auto'`).
    """
    kwargs.setdefault("smart_cull", True)
    kwargs.setdefault("categorize", True)
    kwargs.setdefault("grade", "auto")
    return enhance_photo_collection(footage_dir, output_dir, **kwargs)
