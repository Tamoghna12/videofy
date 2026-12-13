"""Unit tests for Product Polish upgrades (catalog mood tags + progress, studio preflight)."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
from PIL import Image

from video_templates.core.footage_catalog import catalog_footage, classify_frame_mood, export_catalog_sheet
from video_templates.integrations import studio as studio_mod
from video_templates.integrations.studio import format_studio_check, run_studio_check


def test_classify_frame_mood_and_catalog_progress(tmp_path):
    blue_ocean = np.zeros((64, 64, 3), dtype=np.float32)
    blue_ocean[..., 0] = 0.20
    blue_ocean[..., 1] = 0.45
    blue_ocean[..., 2] = 0.78
    with patch("video_templates.core.footage_catalog.get_face_cascade", return_value=None):
        assert "coastal_sky" in classify_frame_mood(blue_ocean)

        warm = np.zeros((64, 64, 3), dtype=np.float32)
        warm[..., 0] = 0.80
        warm[..., 1] = 0.52
        warm[..., 2] = 0.25
        assert "warm_golden" in classify_frame_mood(warm)

        dark = np.full((64, 64, 3), 0.10, dtype=np.float32)
        assert "night_lowlight" in classify_frame_mood(dark)

    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    Image.fromarray((blue_ocean * 255).astype(np.uint8)).resize((1280, 720)).save(img_dir / "coast.jpg")
    progress_hits: list[tuple[int, int, str]] = []
    items = catalog_footage(
        img_dir,
        cfg={"aspect": "16:9"},
        cache_dir=tmp_path / "cache",
        workers=1,
        progress_callback=lambda done, total, p: progress_hits.append((done, total, p.name)),
    )
    assert len(items) == 1
    assert "coastal_sky" in items[0].notes
    assert progress_hits == [(1, 1, "coast.jpg")]
    sheet = export_catalog_sheet(items, tmp_path / "catalog.png", limit=4, root=img_dir)
    assert sheet is not None and sheet.is_file()


def test_studio_check_reports_clean_summary(tmp_path):
    fake_voices = tmp_path / "assets" / "audio" / "voice"
    fake_voices.mkdir(parents=True)
    (fake_voices / "tee_conversational.wav").write_bytes(b"RIFF")

    with patch.object(
        studio_mod,
        "_probe_ffmpeg_and_qsv",
        return_value=(
            {"status": "ready", "detail": "ffmpeg ok | HDR zscale+tonemap ready"},
            {"status": "ready", "detail": "h264_qsv + Intel XPU (Intel Arc 140V)"},
        ),
    ), patch.object(
        studio_mod,
        "_probe_cavalry",
        return_value={"status": "offline", "url": "http://127.0.0.1:8787", "detail": "closed", "hint": "start Cavalry"},
    ), patch.object(
        studio_mod,
        "_probe_openreel",
        return_value={"status": "ready", "url": "http://127.0.0.1:61915/mcp", "detail": "active project: Bali Day 2"},
    ):
        report = run_studio_check(workspace_root=tmp_path)

    assert report["core_ready"] is True
    assert report["checks"]["intel_arc_qsv"]["status"] == "ready"
    assert report["checks"]["openreel_desktop_mcp"]["status"] == "ready"
    formatted = format_studio_check(report)
    assert "Videofy Studio Preflight Check" in formatted
    assert "Intel Arc 140V" in formatted
    assert "start Cavalry" in formatted
