from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from video_templates.core.photo_enhancer import (
    CAROUSEL_ASPECT_DIMENSIONS,
    CAROUSEL_STYLES,
    SCENE_CATEGORY_PROFILES,
    ExifPhotoProfile,
    analyze_photo_metrics,
    apply_auto_tone_pil,
    apply_lightroom_shading_pil,
    categorize_and_enhance_photos,
    classify_photo_scene,
    compute_auto_tone_adjustments,
    compute_dhash,
    cull_photo_collection,
    enhance_photo,
    enhance_photo_collection,
    extract_exif_profile,
    generate_before_after_sheet,
    hamming_distance,
    render_carousel_cover_slide,
    render_carousel_slide,
)
from video_templates.core.photo_series import (
    infer_photo_location_and_caption,
    is_utility_or_document_photo,
)


def _make_synthetic_photo(path: Path, *, width: int = 400, height: int = 300, brightness: float = 0.22) -> Path:
    """Create a synthetic dark photo with a bright highlight region and subtle gradient."""
    y_grid, x_grid = np.mgrid[0:height, 0:width].astype(np.float32)
    base = brightness + 0.18 * (x_grid / float(max(1, width - 1)))
    r = np.clip(base * 0.90, 0.0, 1.0)
    g = np.clip(base * 1.00, 0.0, 1.0)
    b = np.clip(base * 1.12, 0.0, 1.0)

    # Add a bright highlight patch in top-right corner
    r[:60, -80:] = 0.95
    g[:60, -80:] = 0.94
    b[:60, -80:] = 0.92

    # Add high-frequency checkerboard detail in center for sharpness scoring
    checker = (((x_grid // 4 + y_grid // 4) % 2) * 0.14).astype(np.float32)
    r[80:220, 100:300] = np.clip(r[80:220, 100:300] + checker[80:220, 100:300], 0.0, 1.0)
    g[80:220, 100:300] = np.clip(g[80:220, 100:300] + checker[80:220, 100:300], 0.0, 1.0)
    b[80:220, 100:300] = np.clip(b[80:220, 100:300] + checker[80:220, 100:300], 0.0, 1.0)

    rgb = np.stack([r, g, b], axis=2)
    im = Image.fromarray((rgb * 255.0).astype(np.uint8), mode="RGB")
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, quality=95)
    return path


def test_analyze_and_auto_tone_lifts_low_light_shadows(tmp_path: Path) -> None:
    photo_path = _make_synthetic_photo(tmp_path / "dark_scene.jpg", brightness=0.14)
    metrics_before = analyze_photo_metrics(photo_path)
    assert metrics_before.width == 400
    assert metrics_before.height == 300
    assert metrics_before.lighting_condition == "low_light_night"

    adj = compute_auto_tone_adjustments(metrics_before, strength=1.0)
    assert adj.exposure_ev > 0.0
    assert adj.shadows > 0.0
    assert adj.denoise is True
    assert 0.94 <= adj.wb_r_gain <= 1.06
    assert 0.94 <= adj.wb_b_gain <= 1.06

    with Image.open(photo_path) as raw_im:
        toned = apply_auto_tone_pil(raw_im, adj)
    metrics_after = analyze_photo_metrics(toned)
    assert metrics_after.luma_p50 > metrics_before.luma_p50


def test_render_carousel_styles_and_cover(tmp_path: Path) -> None:
    src = _make_synthetic_photo(tmp_path / "sample.jpg", brightness=0.42)
    for style in CAROUSEL_STYLES:
        out_slide = tmp_path / f"slide_{style}.jpg"
        render_carousel_slide(
            src,
            out_slide,
            aspect="4:5",
            style=style,
            caption="Royal Harbour promenade at golden hour",
            series_tag="KENT COAST ODYSSEY",
            slide_index=1,
            total_slides=5,
        )
        assert out_slide.is_file()
        with Image.open(out_slide) as im:
            assert im.size == CAROUSEL_ASPECT_DIMENSIONS["4:5"]

    cover = tmp_path / "00_cover.jpg"
    render_carousel_cover_slide(
        src,
        cover,
        title="RAMSGATE ROYAL HARBOUR",
        subtitle="Victorian Chalk Cliffs & Working Tides",
        series_tag="SERIES 04 • KENT COAST",
        aspect="4:5",
    )
    assert cover.is_file()
    with Image.open(cover) as cim:
        assert cim.size == CAROUSEL_ASPECT_DIMENSIONS["4:5"]


def test_enhance_photo_and_collection_pipeline(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_photos"
    _make_synthetic_photo(raw_dir / "photo_01.jpg", brightness=0.20)
    _make_synthetic_photo(raw_dir / "photo_02.jpg", brightness=0.45)

    single_out = tmp_path / "single_upgraded.jpg"
    rec = enhance_photo(raw_dir / "photo_01.jpg", single_out, grade="maritime_film")
    assert single_out.is_file()
    assert rec["metrics_after"]["luma_p50"] > rec["metrics_before"]["luma_p50"]

    out_dir = tmp_path / "collection_out"
    manifest = enhance_photo_collection(
        raw_dir,
        out_dir,
        grade="warm_cinema",
        carousel=True,
        carousel_aspect="4:5",
        carousel_style="gallery_matte",
        carousel_limit=2,
        title="AUTUMN IN LOUGHBOROUGH",
        subtitle="Queen's Park & Carillon",
    )
    assert manifest["total_photos_upgraded"] == 2
    assert len(manifest["carousel_slides"]) == 3  # 1 cover + 2 slides
    assert Path(manifest["qc_sheet"]).is_file()
    assert (out_dir / "photo_upgrade_manifest.json").is_file()

    custom_qc = tmp_path / "custom_qc.png"
    generate_before_after_sheet(
        [(raw_dir / "photo_01.jpg", single_out)],
        custom_qc,
        title="TEST BEFORE AFTER",
    )
    assert custom_qc.is_file()


def test_scene_classification_and_per_category_grades() -> None:
    cat_night, grade_night = classify_photo_scene(
        lighting_condition="low_light_night",
        luma_p50=0.18,
        luma_mean=0.20,
        shadow_crush_ratio=0.35,
        highlight_clip_ratio=0.04,
        r_mean=0.22,
        g_mean=0.20,
        b_mean=0.25,
        focus_dropoff_ratio=1.1,
        blue_sky_water_ratio=0.05,
        green_foliage_ratio=0.02,
        warm_amber_ratio=0.10,
    )
    assert cat_night == "night_and_neon"
    assert grade_night == SCENE_CATEGORY_PROFILES["night_and_neon"]["grade"]

    cat_food, grade_food = classify_photo_scene(
        lighting_condition="balanced_daylight",
        luma_p50=0.45,
        luma_mean=0.46,
        shadow_crush_ratio=0.05,
        highlight_clip_ratio=0.02,
        r_mean=0.52,
        g_mean=0.44,
        b_mean=0.36,
        focus_dropoff_ratio=1.45,
        blue_sky_water_ratio=0.02,
        green_foliage_ratio=0.04,
        warm_amber_ratio=0.36,
        top_sky_ratio=0.01,
    )
    assert cat_food == "food_and_cafe"
    assert grade_food == "culinary_warm"

    cat_coast, grade_coast = classify_photo_scene(
        lighting_condition="balanced_daylight",
        luma_p50=0.55,
        luma_mean=0.54,
        shadow_crush_ratio=0.02,
        highlight_clip_ratio=0.03,
        r_mean=0.44,
        g_mean=0.50,
        b_mean=0.56,
        focus_dropoff_ratio=1.0,
        blue_sky_water_ratio=0.28,
        green_foliage_ratio=0.03,
        warm_amber_ratio=0.04,
        top_sky_ratio=0.30,
        bottom_water_ratio=0.22,
    )
    assert cat_coast == "coastal_and_sky"
    assert grade_coast == "maritime_film"


def test_smart_culling_and_categorize_pipeline(tmp_path: Path) -> None:
    raw_dir = tmp_path / "mixed_shoot"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # 1. Two nearly identical burst photos of a coastal scene (one sharper than the other)
    y_grid, x_grid = np.mgrid[0:300, 0:400].astype(np.float32)
    checker_sharp = (((x_grid // 3 + y_grid // 3) % 2) * 0.22).astype(np.float32)
    checker_soft = (((x_grid // 3 + y_grid // 3) % 2) * 0.08).astype(np.float32)

    for name, chk in [("01_coast_soft.jpg", checker_soft), ("02_coast_sharp.jpg", checker_sharp)]:
        r = np.clip(0.32 + 0.10 * (x_grid / 400.0) + chk, 0.0, 1.0)
        g = np.clip(0.46 + 0.10 * (x_grid / 400.0) + chk, 0.0, 1.0)
        b = np.clip(0.62 + 0.10 * (x_grid / 400.0) + chk, 0.0, 1.0)
        im = Image.fromarray((np.stack([r, g, b], axis=2) * 255.0).astype(np.uint8), mode="RGB")
        im.save(raw_dir / name, quality=95)

    # 2. One distinct warm food/cafe photo
    r_f = np.clip(0.55 + 0.12 * (y_grid / 300.0), 0.0, 1.0)
    g_f = np.clip(0.42 + 0.10 * (y_grid / 300.0), 0.0, 1.0)
    b_f = np.clip(0.28 + 0.08 * (y_grid / 300.0), 0.0, 1.0)
    r_f[80:220, 100:300] = np.clip(r_f[80:220, 100:300] + checker_sharp[80:220, 100:300], 0.0, 1.0)
    g_f[80:220, 100:300] = np.clip(g_f[80:220, 100:300] + checker_sharp[80:220, 100:300], 0.0, 1.0)
    b_f[80:220, 100:300] = np.clip(b_f[80:220, 100:300] + checker_sharp[80:220, 100:300], 0.0, 1.0)
    im_food = Image.fromarray((np.stack([r_f, g_f, b_f], axis=2) * 255.0).astype(np.uint8), mode="RGB")
    im_food.save(raw_dir / "03_cafe_warm.jpg", quality=95)

    # 3. One completely blurry/flat reject photo
    blur_arr = np.full((300, 400, 3), 110, dtype=np.uint8)
    Image.fromarray(blur_arr, mode="RGB").save(raw_dir / "04_blurry_pocket.jpg", quality=90)

    h1 = compute_dhash(Image.open(raw_dir / "01_coast_soft.jpg"))
    h2 = compute_dhash(Image.open(raw_dir / "02_coast_sharp.jpg"))
    assert hamming_distance(h1, h2) <= 4

    decisions = cull_photo_collection(sorted(raw_dir.glob("*.jpg")))
    status_by_name = {Path(d.path).name: d.status for d in decisions}
    assert status_by_name["02_coast_sharp.jpg"] == "selected"
    assert status_by_name["01_coast_soft.jpg"] == "burst_alternate"
    assert status_by_name["03_cafe_warm.jpg"] == "selected"
    assert status_by_name["04_blurry_pocket.jpg"] == "reject_blurry"

    out_dir = tmp_path / "categorized_out"
    manifest = categorize_and_enhance_photos(
        raw_dir,
        out_dir,
        title="MIXED TRIP PORTFOLIO",
        subtitle="Auto-Categorized & Graded",
    )
    assert manifest["smart_cull"] is True
    assert manifest["categorize"] is True
    assert manifest["total_photos_scanned"] == 4
    assert manifest["total_photos_upgraded"] == 2
    assert "coastal_and_sky" in manifest["categories"]
    assert "food_and_cafe" in manifest["categories"]
    assert (out_dir / "_culling" / "culling_report.json").is_file()
    assert (out_dir / "_culling" / "rejects" / "04_blurry_pocket.jpg").is_file()
    assert (out_dir / "_culling" / "burst_alternates" / "01_coast_soft.jpg").is_file()


def test_exif_profiling_and_directional_shading(tmp_path: Path) -> None:
    # 1. Verify EXIF-driven classification for Front Selfie (25mm f/2.2), Telephoto (230mm f/4.9),
    #    Indoor dim light (BV +1.1), and Night low-light (BV -2.4) even when JPEG median luma is ~0.44
    common_pixel_kwargs = {
        "lighting_condition": "balanced_daylight",
        "luma_p50": 0.44,
        "luma_mean": 0.44,
        "shadow_crush_ratio": 0.04,
        "highlight_clip_ratio": 0.01,
        "r_mean": 0.45,
        "g_mean": 0.44,
        "b_mean": 0.43,
        "focus_dropoff_ratio": 1.15,
        "blue_sky_water_ratio": 0.04,
        "green_foliage_ratio": 0.04,
        "warm_amber_ratio": 0.08,
        "top_sky_ratio": 0.02,
        "bottom_water_ratio": 0.01,
    }

    exif_selfie = ExifPhotoProfile(
        has_exif=True,
        camera_make="samsung",
        camera_model="Galaxy S23 Ultra",
        focal_length_35mm=25,
        aperture_f=2.2,
        lens_role="25mm_front_selfie",
        brightness_ev=4.2,
        exif_light_bucket="soft_daylight_or_golden",
    )
    cat_selfie, grade_selfie = classify_photo_scene(**common_pixel_kwargs, exif=exif_selfie)
    assert cat_selfie == "portraits_and_people"
    assert grade_selfie == "portra_portrait"

    exif_tele = ExifPhotoProfile(
        has_exif=True,
        camera_make="samsung",
        camera_model="Galaxy S23 Ultra",
        focal_length_35mm=230,
        aperture_f=4.9,
        digital_zoom=10.0,
        lens_role="230mm_periscope_10x",
        brightness_ev=6.4,
        exif_light_bucket="bright_sunlight",
    )
    cat_tele, grade_tele = classify_photo_scene(**common_pixel_kwargs, exif=exif_tele)
    assert cat_tele == "telephoto_and_details"
    assert grade_tele == "leica_telephoto"

    exif_indoor = ExifPhotoProfile(
        has_exif=True,
        camera_make="samsung",
        camera_model="Galaxy S23 Ultra",
        focal_length_35mm=23,
        aperture_f=1.7,
        iso=320,
        shutter_speed_s=0.02,
        lens_role="23mm_main_wide",
        brightness_ev=1.1,
        exif_light_bucket="indoor_or_dim",
    )
    cat_indoor, grade_indoor = classify_photo_scene(**common_pixel_kwargs, exif=exif_indoor)
    assert cat_indoor == "food_and_cafe"
    assert grade_indoor == "culinary_warm"

    exif_night = ExifPhotoProfile(
        has_exif=True,
        camera_make="samsung",
        camera_model="Galaxy S23 Ultra",
        focal_length_35mm=23,
        aperture_f=1.7,
        iso=1250,
        shutter_speed_s=0.05,
        lens_role="23mm_main_wide",
        brightness_ev=-2.1,
        is_night_mode=True,
        exif_light_bucket="night_low_light",
    )
    cat_night, grade_night = classify_photo_scene(**common_pixel_kwargs, exif=exif_night)
    assert cat_night == "night_and_neon"
    assert grade_night == "cinestill_night"

    # 2. Verify directional Lightroom shading runs cleanly and preserves dimensions
    src_path = _make_synthetic_photo(tmp_path / "20250401_181500.jpg", brightness=0.42)
    ex_from_name = extract_exif_profile(src_path)
    assert ex_from_name.date_ymd == "2025-04-01"
    assert ex_from_name.season == "spring"
    assert ex_from_name.hour == 18

    met = analyze_photo_metrics(src_path)
    adj = compute_auto_tone_adjustments(met, strength=1.0)
    with Image.open(src_path) as raw_im:
        shaded = apply_lightroom_shading_pil(raw_im, adj, focus_cx=met.focus_cx, focus_cy=met.focus_cy)
        assert shaded.size == raw_im.size

    # 3. Verify location + photo-type caption intelligence (no raw camera EXIF text)
    london_info = infer_photo_location_and_caption(Path("20250523_144655.jpg"), met)
    assert "Tower Bridge, London" in london_info["caption"]
    assert "ISO" not in london_info["caption"]
    assert "S23 Ultra" not in london_info["caption"]

    is_util, _ = is_utility_or_document_photo(Path("20250402_085854.jpg"), met)
    assert is_util is True




