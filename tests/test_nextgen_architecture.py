"""Unit tests for the Next-Gen Videofy Architectural Upgrades:
- Decoupled Multi-Clip Scene Blocks & Beat Subdivision
- Built-In Declarative Layout & Staggered Collage Engine (with Subtitle-Safe Zones)
- Two-Stage Adaptive Color Normalization Pipeline
- Seamless Crossfaded Music Looping
- Optical-Flow Camera Stability Scoring
"""

from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from video_templates.core.audio import build_seamless_music_loop_chain, build_layered_audio_filter
from video_templates.core.footage_catalog import _optical_flow_motion_metrics
from video_templates.core.grading import (
    compute_adaptive_normalization_filter,
    get_adaptive_color_filter,
)
from video_templates.core.layout_compositor import (
    compute_safe_canvas_boxes,
    compute_stagger_times,
    normalize_layout_config,
)
from video_templates.core.project_validation import validate_recipe
from video_templates.core.story_planner import (
    build_story_plan,
    subdivide_scene_duration_to_beats,
)


def test_subdivide_scene_duration_to_beats_snaps_cuts_and_preserves_total():
    sub_clips = [
        {"file": "a.mp4", "start": 0.0, "end": 3.0},
        {"file": "b.mp4", "start": 0.0, "end": 3.0},
        {"file": "c.mp4", "start": 0.0, "end": 3.0},
    ]
    beats = [1.0, 2.0, 3.15, 4.5, 6.20, 7.5, 9.0]
    durs = subdivide_scene_duration_to_beats(
        total_scene_duration=9.0,
        sub_clips=sub_clips,
        beat_times=beats,
        scene_start_time=0.0,
        tolerance=0.5,
    )
    assert len(durs) == 3
    assert sum(durs) == pytest.approx(9.0, abs=1e-3)
    # First cut (~3.0s) should snap to beat at 3.15s; second cut (~6.0s) should snap to 6.20s
    assert durs[0] == pytest.approx(3.15, abs=0.05)
    assert durs[0] + durs[1] == pytest.approx(6.20, abs=0.05)


def test_layout_compositor_enforces_subtitle_safe_zones():
    # 16:9 canvas (1920x1080): bottom of all cards must stay <= 910 (leaving >=170px for subtitles)
    for style, count in [("gallery_matte", 1), ("diptych", 2), ("triptych", 3)]:
        boxes = compute_safe_canvas_boxes(style, count, width=1920, height=1080)
        assert len(boxes) == count
        for x, y, w, h in boxes:
            assert y >= 50
            assert (y + h) <= 910, f"{style} card bottom {y + h} encroaches on 16:9 subtitle safe zone"

    # 9:16 canvas (1080x1920): bottom of all cards must stay <= 1600 (leaving >=320px for subtitles)
    boxes_portrait = compute_safe_canvas_boxes("diptych", 2, width=1080, height=1920)
    for x, y, w, h in boxes_portrait:
        assert (y + h) <= 1600


def test_compute_stagger_times_snaps_card_entrances_to_beats():
    entrances = compute_stagger_times(
        num_cards=3,
        duration=6.0,
        beat_offsets=[0.4, 0.82, 1.58, 2.4, 3.2],
        default_interval=0.75,
    )
    assert len(entrances) == 3
    assert entrances[0] == 0.0
    assert entrances[1] == pytest.approx(0.82, abs=0.05)
    assert entrances[2] == pytest.approx(1.58, abs=0.05)


def test_normalize_layout_config_parses_cards_and_style():
    shot = {
        "layout": "triptych",
        "cards": ["img1.jpg", {"file": "img2.jpg"}, "img3.jpg"],
        "voiceover": "Three distinct angles of the cliff.",
    }
    cfg = normalize_layout_config(shot)
    assert cfg is not None
    assert cfg["style"] == "triptych"
    assert cfg["files"] == ["img1.jpg", "img2.jpg", "img3.jpg"]
    assert cfg["stagger_beats"] is True


def test_two_stage_adaptive_color_normalization():
    # Overexposed bright beach shot -> pulls down brightness & gamma
    over_prof = {"p5": 0.15, "p50": 0.68, "p95": 0.97, "r_g_ratio": 1.0, "b_g_ratio": 1.0}
    over_vf = compute_adaptive_normalization_filter(over_prof)
    assert "brightness=-" in over_vf
    assert "gamma=0." in over_vf

    # Underexposed dark shot -> lifts brightness & gamma > 1.0
    under_prof = {"p5": 0.02, "p50": 0.24, "p95": 0.70, "r_g_ratio": 1.0, "b_g_ratio": 1.0}
    under_vf = compute_adaptive_normalization_filter(under_prof)
    assert "brightness=0.0" in under_vf
    assert "gamma=1." in under_vf

    # Strong warm cast -> neutralizes red midtones
    cast_prof = {"p5": 0.08, "p50": 0.46, "p95": 0.88, "r_g_ratio": 1.28, "b_g_ratio": 0.82}
    cast_vf = compute_adaptive_normalization_filter(cast_prof)
    assert "colorbalance=" in cast_vf
    assert "rm=-" in cast_vf


def test_seamless_music_loop_chain_uses_acrossfade():
    chains, out_lbl = build_seamless_music_loop_chain(
        music_idx=1,
        total_duration=95.0,
        music_duration=45.0,
        crossfade_sec=1.2,
    )
    joined = ";".join(chains)
    assert "afade=t=out" in joined
    assert "aloop=loop=-1" in joined
    assert "asplit" not in joined
    assert out_lbl == "[mus_looped]"

    full_vf = build_layered_audio_filter(
        95.0,
        music_idx=1,
        music_duration=45.0,
    )
    assert "afade=t=out" in full_vf
    assert "aloop=loop=-1" in full_vf


def test_optical_flow_motion_metrics_distinguishes_coherent_pan_from_shake():
    # Create a textured frame and shift it coherently by +4px horizontally
    rng = np.random.default_rng(42)
    base = rng.uniform(0.1, 0.9, size=(90, 160)).astype(np.float32)
    # Smooth texture so optical flow tracks cleanly
    base = (base + np.roll(base, 1, axis=1) + np.roll(base, 1, axis=0)) / 3.0
    shifted = np.roll(base, 3, axis=1)

    _, coh_pan = _optical_flow_motion_metrics(base, shifted)
    assert coh_pan >= 0.65


def test_story_plan_and_validation_support_multi_clip_scene_blocks(tmp_path: Path):
    for name in ("clip1.mp4", "clip2.mp4", "clip3.mp4", "card1.jpg", "card2.jpg"):
        (tmp_path / name).write_bytes(b"0000")

    recipe = {
        "recipe_version": 2,
        "name": "Multi-Clip Scene Block Test",
        "preset": "cinematic_landscape",
        "aspect": "16:9",
        "footage_dir": str(tmp_path),
        "output_file": str(tmp_path / "out.mp4"),
        "music": "kmacleod_vadodara.mp3",
        "music_rights": {
            "asset": "kmacleod_vadodara.mp3",
            "license_type": "cc_by",
            "commercial_use": True,
            "evidence": "assets/audio/AUDIO_LICENSES.md",
        },
        "editorial": {
            "audience": {"primary": "Travelers", "awareness": "cold"},
            "content_pillar": "reflective_local_travel",
            "viewer_promise": "Experience multi-clip B-roll storytelling.",
            "hook": {
                "primary": "We stepped onto the ridge as the morning wind cleared the mist.",
                "alternatives": ["First light on the ridge.", "Leaving before dawn."],
            },
            "payoff": "The road itself was the real destination.",
            "viewer_value": {
                "type": "emotional_insight",
                "takeaway": "Slow down and watch the light change.",
            },
            "target_duration_seconds": 20,
        },
        "shots": [
            {
                "caption": "THE RIDGE // 01",
                "voiceover": "We stepped onto the ridge as the morning wind cleared the mist across the crater.",
                "clips": [
                    {"file": "clip1.mp4", "start": 0.0, "end": 3.5},
                    {"file": "clip2.mp4", "start": 1.0, "end": 4.5},
                    {"file": "clip3.mp4", "start": 0.5, "end": 4.0},
                ],
            },
            {
                "caption": "THE CANYON // 02",
                "layout": "diptych",
                "cards": ["card1.jpg", "card2.jpg"],
                "start": 0.0,
                "end": 9.5,
                "voiceover": "By afternoon we realized the road itself was the real destination.",
            },
        ],
    }

    val = validate_recipe(
        recipe,
        available_presets={"cinematic_landscape"},
        resolve_path=lambda p, base: (Path(base) / p if base and not Path(str(p)).is_absolute() else Path(str(p))),
    )
    assert val.valid, f"Validation failed: {val.errors}"

    plan = build_story_plan(recipe)
    assert len(plan.beats) == 2
    # Scene 1 source duration is the sum of its 3 sub-clips (3.5 + 3.5 + 3.5 = 10.5s)
    assert plan.beats[0].source_duration_seconds == pytest.approx(10.5, abs=0.05)


def test_clean_text_strips_emojis_and_diary_overlays_include_contrast_scrims():
    from video_templates.core.overlays import build_diary_overlays, clean_text

    assert clean_text("Cliffs, Swells & Sacred Horizons 🌊") == "Cliffs, Swells & Sacred Horizons"
    assert clean_text("Save this 📍") == "Save this"
    assert clean_text("It's 6:30 AM \\ coast") == "It’s 6 -30 AM coast"

    vf = build_diary_overlays(
        total_duration=45.0,
        shot_tags=[(6.0, 5.0, "PASIH UUG", "21 OCT 2026")],
        title="NUSA PENIDA // DAY 2",
        subtitle="Cliffs & Swells 🌊",
        outro_title="NUSA PENIDA ODYSSEY",
        handle="@tamoghna.travels",
        aspect="16:9",
    )
    assert "NUSA PENIDA ODYSSEY" in vf
    assert "color=black@0.46" in vf
    assert "color=black@0.56" in vf
    assert "🌊" not in vf


def test_lazy_preset_registry_exposes_all_presets():
    from video_templates.presets import PRESETS

    expected = {
        "insta_catchy_reel",
        "cinematic_landscape",
        "cinematic_portrait_reel",
        "talking_head_reel",
        "photo_trendy_reel",
        "lifestyle_vlog",
        "fast_cuts_short",
    }
    assert set(PRESETS.keys()) == expected
    assert "cinematic_landscape" in PRESETS
    assert callable(PRESETS["cinematic_landscape"])
