"""Tests for the 9:16 talking-head auto-editing pipeline, Hyperframes hook, and CLI."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from video_templates.app.cli import main as cli_main
from video_templates.app.runner import load_project_file, resolve_project_path
from video_templates.core.motion_graphics import (
    AVAILABLE_MOTION_GRAPHIC_KINDS,
    render_cues_to_hyperframes_dir,
)
from video_templates.core.project_validation import validate_recipe
from video_templates.core.talking_head import (
    build_jump_cut_segments,
    detect_retakes_and_fillers,
    generate_talking_head_ass,
    propose_talking_head_edit_plan,
    remap_words_to_segments,
    split_into_utterances,
)
from video_templates.integrations.hyperframes import (
    discover_hyperframes_overlays,
    export_hyperframes_cues,
    normalize_hyperframes_config,
)
from video_templates.presets import PRESETS


def _make_synthetic_aroll(path: Path, duration: float = 5.0) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=360x640:rate=24:duration={duration:.2f}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={duration:.2f}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        str(path),
    ]
    subprocess.run(cmd, check=True)
    return path


def _make_png(path: Path, size: tuple[int, int], color: tuple[int, int, int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", size, color)
    img.save(path)
    return path


def test_split_and_detect_retakes_and_fillers():
    words = [
        # Utterance 0: pure filler
        {"word": "Um,", "start": 0.2, "end": 0.5},
        {"word": "uh", "start": 0.55, "end": 0.75},
        # Utterance 1: false start / aborted take
        {"word": "Today", "start": 1.6, "end": 1.9},
        {"word": "we", "start": 1.92, "end": 2.05},
        {"word": "are", "start": 2.08, "end": 2.2},
        {"word": "building", "start": 2.25, "end": 2.6},
        # Utterance 2: clean repeated take
        {"word": "Today", "start": 3.5, "end": 3.8},
        {"word": "we", "start": 3.82, "end": 3.95},
        {"word": "are", "start": 3.98, "end": 4.1},
        {"word": "building", "start": 4.12, "end": 4.5},
        {"word": "a", "start": 4.52, "end": 4.6},
        {"word": "fast", "start": 4.62, "end": 4.95},
        {"word": "workflow.", "start": 4.98, "end": 5.4},
        # Utterance 3: next distinct point
        {"word": "Watch", "start": 6.3, "end": 6.6},
        {"word": "how", "start": 6.62, "end": 6.85},
        {"word": "clean", "start": 6.88, "end": 7.2},
        {"word": "this", "start": 7.22, "end": 7.45},
        {"word": "cuts.", "start": 7.48, "end": 7.9},
    ]

    utts = split_into_utterances(words, pause_threshold_s=0.45)
    assert len(utts) == 4

    annotated = detect_retakes_and_fillers(utts)
    assert annotated[0]["keep"] is False
    assert annotated[0]["reason"] == "filler"
    assert annotated[1]["keep"] is False
    assert annotated[1]["reason"] == "retake"
    assert annotated[1]["replaced_by"] == 2
    assert annotated[2]["keep"] is True
    assert annotated[3]["keep"] is True

    built = build_jump_cut_segments(annotated, total_duration=9.0, auto_punch_in=True, punch_zoom=1.15)
    segs = built["segments"]
    assert len(segs) == 2
    assert segs[0]["zoom"] == 1.0
    assert segs[1]["zoom"] == 1.15
    assert segs[0]["timeline_start"] == 0.0
    assert abs(segs[1]["timeline_start"] - segs[0]["duration"]) < 0.01

    tl_words = built["timeline_words"]
    assert tl_words[0]["word"] == "Today"
    assert tl_words[0]["start"] < 0.2
    assert any(w["word"] == "Watch" and w["segment_index"] == 1 for w in tl_words)


def test_remap_words_to_user_edited_segments_and_ass(tmp_path: Path):
    raw_words = [
        {"word": "First", "start": 1.0, "end": 1.4},
        {"word": "cut.", "start": 1.45, "end": 1.8},
        {"word": "Dropped", "start": 3.0, "end": 3.5},
        {"word": "Second", "start": 5.0, "end": 5.4},
        {"word": "cut.", "start": 5.45, "end": 5.8},
    ]
    segments = [
        {"start": 0.9, "end": 1.9, "keep": True, "text": "First fixed cut."},
        {"start": 2.9, "end": 3.6, "keep": False},
        {"start": 4.9, "end": 5.9, "keep": True},
    ]
    remapped = remap_words_to_segments(raw_words, segments)
    assert [w["word"] for w in remapped] == ["First", "fixed", "cut.", "Second", "cut."]
    # Segment 0 is 1.0s long, so "Second" at source 5.0 (offset 0.1 into seg 2) maps to timeline 1.1s
    assert abs(remapped[3]["start"] - 1.1) < 0.01

    ass_path = generate_talking_head_ass(remapped, tmp_path / "captions.ass")
    text = ass_path.read_text(encoding="utf-8")
    assert "PlayResX: 1080" in text
    assert "PlayResY: 1920" in text
    assert "&H0000D7FF" in text
    assert "Dialogue: 0," in text


def test_hyperframes_config_export_and_discovery(tmp_path: Path):
    overlays_dir = tmp_path / "hyperframes_overlays"
    cues_file = tmp_path / "hyperframes_cues.json"
    _make_png(overlays_dir / "hook_card.png", (540, 200), (20, 20, 30, 220))

    cfg = {
        "name": "Test Hyperframes Reel",
        "aspect": "9:16",
        "footage_dir": str(tmp_path),
        "hyperframes": {
            "enabled": True,
            "overlays_dir": str(overlays_dir),
            "cues_file": str(cues_file),
            "cues": [
                {"id": "hook_card", "kind": "title_pill", "start": 0.5, "duration": 2.5, "title": "HELLO"},
                {"id": "missing_card", "kind": "callout_card", "start": 4.0, "duration": 2.0, "title": "FALLBACK"},
            ],
        },
    }
    hf_cfg = normalize_hyperframes_config(cfg["hyperframes"], footage_dir=tmp_path)
    assert hf_cfg is not None
    assert len(hf_cfg["cues"]) == 2

    exported = export_hyperframes_cues(cfg, timeline_duration=10.0)
    assert exported["cues_file"].is_file()
    payload = json.loads(exported["cues_file"].read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert len(payload["cues"]) == 2

    discovered = discover_hyperframes_overlays(overlays_dir, cues=hf_cfg["cues"])
    assert len(discovered) == 1
    assert discovered[0]["id"] == "hook_card"
    assert discovered[0]["is_still"] is True


def test_propose_edit_plan_validates_under_recipe_v2(tmp_path: Path, monkeypatch):
    topic_dir = tmp_path / "ai_hooks_topic"
    topic_dir.mkdir()
    (topic_dir / "aroll_main.mp4").write_bytes(b"0" * 1024)
    _make_png(topic_dir / "slide_01.png", (640, 480), (40, 80, 140, 255))
    monkeypatch.setattr("video_templates.core.talking_head.probe_clip_duration", lambda _p: 5.0)
    monkeypatch.setattr("video_templates.core.talking_head.has_audio_stream", lambda _p: True)

    mock_transcript = {
        "duration": 5.0,
        "language": "en",
        "words": [
            {"word": "Here", "start": 0.2, "end": 0.5},
            {"word": "is", "start": 0.52, "end": 0.7},
            {"word": "why", "start": 0.72, "end": 0.95},
            {"word": "hooks", "start": 0.98, "end": 1.3},
            {"word": "matter.", "start": 1.32, "end": 1.75},
            {"word": "Cut", "start": 2.6, "end": 2.9},
            {"word": "dead", "start": 2.92, "end": 3.25},
            {"word": "air", "start": 3.28, "end": 3.6},
            {"word": "fast.", "start": 3.62, "end": 4.1},
        ],
    }

    out_yaml = tmp_path / "ai_hooks.yaml"
    propose_talking_head_edit_plan(
        topic_dir,
        output_recipe_path=out_yaml,
        transcript=mock_transcript,
        use_whisper=False,
    )
    assert out_yaml.is_file()

    loaded = load_project_file(out_yaml)
    loaded["footage_dir"] = str(topic_dir)
    report = validate_recipe(loaded, PRESETS.keys(), resolve_project_path)
    assert report.valid, f"Validation errors: {report.errors}"


def test_single_file_talk_plan_broll_safety_and_cli(tmp_path: Path, monkeypatch):
    # Pure-Python CI-safe test (no FFmpeg required)
    mixed_dir = tmp_path / "mixed_drive"
    mixed_dir.mkdir()
    aroll = mixed_dir / "my_clip.mp4"
    aroll.write_bytes(b"0" * 1024)
    _make_png(mixed_dir / "unrelated_photo_1.png", (400, 300), (100, 100, 100, 255))
    _make_png(mixed_dir / "unrelated_photo_2.png", (400, 300), (120, 120, 120, 255))
    monkeypatch.setattr("video_templates.core.talking_head.probe_clip_duration", lambda _p: 12.0)
    monkeypatch.setattr("video_templates.core.talking_head.has_audio_stream", lambda _p: True)

    plan = propose_talking_head_edit_plan(aroll, use_whisper=False)
    assert plan["grade"] == "talking_head_studio"
    assert plan["hyperframes"]["auto_render"] is True
    assert plan["b_roll_inserts"] == []

    plan_yaml = tmp_path / "demo_plan.yaml"
    rc = cli_main(
        [
            "talk-plan",
            str(mixed_dir),
            "-o",
            str(plan_yaml),
            "--title",
            "Demo Talking Head",
            "--no-whisper",
            "--export-hyperframes",
        ]
    )
    assert rc == 0
    assert plan_yaml.is_file()
    loaded_plan = load_project_file(plan_yaml)
    assert loaded_plan["grade"] == "talking_head_studio"
    assert loaded_plan["auto_cut"]["punch_zoom"] == 1.24
    assert loaded_plan["hyperframes"]["auto_render"] is True
    assert (tmp_path / "demo_talking_head_hyperframes" / "hyperframes_cues.json").is_file()


@pytest.mark.render
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required for render tests")
def test_talking_head_reel_preview_render(tmp_path: Path):
    topic_dir = tmp_path / "demo_topic"
    topic_dir.mkdir()
    _make_synthetic_aroll(topic_dir / "aroll.mp4", duration=4.5)
    _make_png(topic_dir / "slide_01.png", (640, 480), (30, 120, 180, 255))
    hf_dir = topic_dir / "hyperframes_overlays"
    _make_png(hf_dir / "hook_card.png", (540, 180), (240, 180, 40, 220))

    # Render synthetic preview via talking_head_reel preset
    out_mp4 = tmp_path / "demo_out.preview.mp4"
    cache_dir = tmp_path / ".cache"
    render_fn = PRESETS["talking_head_reel"]
    res = render_fn(
        footage_dir=topic_dir,
        output_file=out_mp4,
        a_roll="aroll.mp4",
        segments=[
            {"start": 0.2, "end": 1.8, "zoom": 1.0, "keep": True, "text": "Opening hook works fast."},
            {"start": 2.3, "end": 4.1, "zoom": 1.15, "keep": True, "text": "Second beat punches in cleanly."},
        ],
        b_roll_inserts=[
            {"file": "slide_01.png", "at": 1.4, "duration": 1.2, "mode": "split_top", "ken_burns": False}
        ],
        callouts=[
            {"id": "hook_card", "at": 0.2, "duration": 1.2, "title": "OVERRIDDEN BY HYPERFRAMES"},
            {"id": "fallback_pill", "at": 2.0, "duration": 1.0, "title": "BUILTIN FALLBACK"},
        ],
        hyperframes={
            "enabled": True,
            "overlays_dir": str(hf_dir),
            "cues_file": str(topic_dir / "hyperframes_cues.json"),
            "cues": [
                {"id": "hook_card", "kind": "title_pill", "start": 0.2, "duration": 1.2, "title": "HYPERFRAMES"}
            ],
        },
        captions={"enabled": True, "skip_whisper": True},
        music_track=None,
        sfx_cues=True,
        preview=True,
        cache_dir=cache_dir,
        use_segment_cache=True,
    )

    assert out_mp4.is_file() and out_mp4.stat().st_size > 10_000
    assert res["resolution"] == "540x960"
    assert res["segments_count"] == 2
    assert res["hyperframes_overlays_used"] == 1
    assert res["segment_cache"]["misses"] == 2

    # Verify second render reuses SegmentCache (2 hits, 0 misses)
    out_mp4_2 = tmp_path / "demo_out_2.preview.mp4"
    res2 = render_fn(
        footage_dir=topic_dir,
        output_file=out_mp4_2,
        a_roll="aroll.mp4",
        segments=[
            {"start": 0.2, "end": 1.8, "zoom": 1.0, "keep": True, "text": "Opening hook works fast."},
            {"start": 2.3, "end": 4.1, "zoom": 1.15, "keep": True, "text": "Second beat punches in cleanly."},
        ],
        captions={"enabled": False},
        music_track=None,
        sfx_cues=False,
        preview=True,
        cache_dir=cache_dir,
        use_segment_cache=True,
    )
    assert out_mp4_2.is_file()
    assert res2["segment_cache"]["hits"] == 2
    assert res2["segment_cache"]["misses"] == 0


@pytest.mark.render
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required for motion-graphics MOV encode")
def test_new_motion_graphic_templates_render_movs(tmp_path: Path):
    for expected_kind in ("checklist", "comparison", "stat_counter", "notification_stack", "overload_meter"):
        assert expected_kind in AVAILABLE_MOTION_GRAPHIC_KINDS

    overlays_dir = tmp_path / "mg_overlays"
    cues = [
        {
            "id": "steps_card",
            "kind": "checklist",
            "start": 0.0,
            "duration": 1.2,
            "title": "3-STEP SYSTEM",
            "stagger": 0.25,
            "items": ["Shoot raw take", "Auto jump-cut", "Add graphics"],
        },
        {
            "id": "compare_card",
            "kind": "comparison",
            "start": 1.5,
            "duration": 1.2,
            "left_label": "BEFORE",
            "left_items": ["3 hrs manual", "Flat lighting"],
            "right_label": "AFTER",
            "right_items": ["60s YAML review", "Studio look"],
        },
        {
            "id": "kpi_card",
            "kind": "stat_counter",
            "start": 3.0,
            "duration": 1.2,
            "title": "SPEEDUP",
            "start_value": 1,
            "value": 10,
            "suffix": "x",
            "subtitle": "Faster video edits",
        },
    ]
    manifest = render_cues_to_hyperframes_dir(cues, overlays_dir, width=540, height=960, fps=12)
    assert len(manifest) == 3
    for cid in ("steps_card", "compare_card", "kpi_card"):
        mov = overlays_dir / f"{cid}.mov"
        assert mov.is_file() and mov.stat().st_size > 2_000
    assert (overlays_dir / "hyperframes_manifest.json").is_file()

