"""Tests for borrowed viral retention mechanics: Progress HUD, Kinetic Callouts, and Live Video Split-Screen."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

import render_template
from video_templates.core.layout_compositor import normalize_layout_config, render_split_screen_segment
from video_templates.core.overlays import (
    build_kinetic_callouts_overlay,
    build_progress_hud_overlay,
    normalize_progress_hud_config,
    normalize_shot_callouts,
)
from video_templates.core.project_validation import validate_recipe


def test_progress_hud_slots_and_counter_filtergraphs():
    assert normalize_progress_hud_config(False) is None
    assert normalize_progress_hud_config("off") is None
    assert normalize_progress_hud_config(True)["style"] == "slots"
    assert normalize_progress_hud_config("counter")["style"] == "counter"

    tags = [
        (0.0, 5.0, "SANUR PIER", "21 OCT"),
        (5.0, 4.0, "SANUR PIER", "21 OCT"),
        (9.0, 6.0, "KELINGKING CLIFF", "21 OCT"),
        (15.0, 6.0, "ULUWATU SUNSET", "21 OCT"),
    ]
    slots_vf = build_progress_hud_overlay(21.0, shot_tags=tags, aspect="16:9", black_bars=True, config="slots")
    assert "STOP 01/03" in slots_vf
    assert "STOP 03/03" in slots_vf
    assert "0xF0B429" in slots_vf
    assert "0x22C55E" in slots_vf

    counter_vf = build_progress_hud_overlay(
        21.0,
        shot_tags=tags,
        aspect="9:16",
        black_bars=False,
        config={"enabled": True, "style": "counter", "label": "SPOT"},
    )
    assert "SPOT 02/03" in counter_vf
    assert "min(1,t/21.000)" in counter_vf


def test_kinetic_callouts_normalization_and_filtergraph():
    short = normalize_shot_callouts({"callout": "400M DROP // NO GUARDRAILS"})
    assert len(short) == 1
    assert short[0]["text"] == "400M DROP // NO GUARDRAILS"
    assert short[0]["accent"] == "gold"

    multi = normalize_shot_callouts(
        {
            "callouts": [
                {"text": "6:15 AM", "subtext": "ZERO CROWDS", "position": "top_left", "accent": "emerald"},
                {"text": "WATER 28C", "position": "bottom_right", "accent": "cyan"},
            ]
        }
    )
    assert len(multi) == 2
    vf = build_kinetic_callouts_overlay(
        [{**multi[0], "start": 1.2, "duration": 3.0}, {**multi[1], "start": 5.0, "duration": 2.5}],
        aspect="16:9",
        black_bars=True,
    )
    assert "6 -15 AM" in vf  # colon safely escaped by clean_text
    assert "ZERO CROWDS" in vf
    assert "0x22C55E" in vf
    assert "0x38BDF8" in vf


def test_split_screen_layout_validation_and_normalization(tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"0000")
    (tmp_path / "b.mp4").write_bytes(b"0000")

    shot = {
        "layout": {"style": "split_screen", "stagger": 0.6},
        "clips": [
            {"file": "a.mp4", "start": 1.0, "end": 5.0, "label": "6:00 AM"},
            {"file": "b.mp4", "start": 2.0, "end": 6.0, "label": "6:00 PM"},
        ],
        "callout": {"text": "SAME CLIFF // 12 HOURS APART", "accent": "coral"},
    }
    norm = normalize_layout_config(shot)
    assert norm is not None
    assert norm["style"] == "split_screen"
    assert len(norm["clips_spec"]) == 2
    assert norm["clips_spec"][0]["label"] == "6:00 AM"
    assert norm["stagger"] == 0.6

    cfg = {
        "recipe_version": 2,
        "name": "Viral Mechanics Validation",
        "preset": "cinematic_landscape",
        "aspect": "16:9",
        "progress_hud": "slots",
        "footage_dir": str(tmp_path),
        "output_file": str(tmp_path / "out.mp4"),
        "editorial": {
            "audience": {"primary": "Travelers", "awareness": "cold"},
            "content_pillar": "reflective_local_travel",
            "viewer_promise": "Compare dawn and dusk.",
            "hook": {
                "primary": "Same cliff twelve hours apart.",
                "alternatives": ["Morning calm versus sunset surf.", "Dawn light versus golden hour."],
            },
            "payoff": "Timing transforms the exact same view.",
            "viewer_value": {"type": "travel_recommendation", "takeaway": "Visit at both sunrise and sunset."},
            "target_duration_seconds": 30,
        },
        "shots": [shot],
    }
    res = validate_recipe(cfg, render_template.PRESETS.keys(), render_template.resolve_project_path)
    assert res.valid, f"Unexpected validation errors: {res.errors}"

    # Invalid progress_hud & callout rejected cleanly
    bad = dict(cfg, progress_hud="bogus_mode")
    bad_res = validate_recipe(bad, render_template.PRESETS.keys(), render_template.resolve_project_path)
    assert any(e.code == "invalid_progress_hud" for e in bad_res.errors)


def test_split_screen_and_hud_real_ffmpeg_render(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

    clip_a = tmp_path / "dawn.mp4"
    clip_b = tmp_path / "dusk.mp4"
    for dest, color in ((clip_a, "0x1d4ed8"), (clip_b, "0xea580c")):
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d=3:r=24",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(dest),
            ],
            check=True,
        )

    out_split = tmp_path / "split_out.mp4"
    render_split_screen_segment(
        [
            {"path": clip_a, "start": 0.0, "speed": 1.0, "label": "6:00 AM"},
            {"path": clip_b, "start": 0.0, "speed": 1.0, "label": "6:00 PM"},
        ],
        out_split,
        orientation="horizontal",
        duration=2.5,
        width=960,
        height=540,
        fps=24,
        accel="cpu",
        crf=28,
        stagger=0.4,
    )
    assert out_split.is_file() and out_split.stat().st_size > 2000

    # Verify HUD + Callout filtergraphs compile and execute cleanly in FFmpeg
    hud_vf = build_progress_hud_overlay(
        2.5,
        shot_tags=[(0.0, 1.2, "SANUR", "21 OCT"), (1.2, 1.3, "ULUWATU", "21 OCT")],
        aspect="16:9",
        black_bars=True,
        config="slots",
    )
    call_vf = build_kinetic_callouts_overlay(
        [{"start": 0.5, "duration": 1.6, "text": "400M DROP", "subtext": "NO GUARDRAILS", "position": "bottom_right", "accent": "gold"}],
        aspect="16:9",
        black_bars=True,
    )
    out_hud = tmp_path / "hud_out.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(out_split),
            "-vf", f"scale=1920:1080,{hud_vf},{call_vf},scale=960:540",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(out_hud),
        ],
        check=True,
    )
    assert out_hud.is_file() and out_hud.stat().st_size > 2000
