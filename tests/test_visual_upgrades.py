"""Unit tests for Videofy visual engine upgrades (color, framing, motion, overlays, transitions)."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

import numpy as np

from video_templates.core.conformer import (
    build_camera_motion_filter,
    build_hdr_tonemap_filter,
    conform_clip,
    probe_clip_color_transfer,
    probe_clip_dimensions,
)
from video_templates.core.grading import (
    build_cinema_finish_filter,
    compute_adaptive_normalization_filter,
    get_adaptive_color_filter,
    get_color_filter,
    resolve_lut,
)
from video_templates.core.layout_compositor import normalize_layout_config
from video_templates.core.overlays import build_diary_overlays
from video_templates.core.smart_crop import (
    analyze_frame_focal_point,
    calculate_smart_crop_2d,
    get_crop_filter_expression,
)
from video_templates.presets.cinematic_landscape import _normalize_transition_spec


def test_auto_lut_resolution_and_cinema_finish_filters():
    lut_path = resolve_lut("auto", grade_type="maritime_film")
    assert lut_path is not None and lut_path.name == "Classic_Chrome_Architectural.cube"

    vf = get_color_filter("kodak_gold_hour", lut_name="auto")
    assert "lut3d=file=" in vf
    assert "Kodak_Gold_200_Golden_Hour.cube" in vf

    finish = build_cinema_finish_filter(vignette=0.3, film_grain=3.2)
    assert "vignette=angle=" in finish
    assert "noise=c0s=3.2:c0f=t+u" in finish


def test_adaptive_normalization_recovers_backlit_high_dr_scenes():
    backlit_prof = {
        "p5": 0.02,
        "p50": 0.44,
        "p95": 0.98,
        "highlight_clip": 0.16,
        "shadow_crush": 0.30,
        "r_g_ratio": 1.0,
        "b_g_ratio": 1.0,
    }
    vf = compute_adaptive_normalization_filter(backlit_prof)
    assert "curves=master='0/0.04 0.18/0.27" in vf


def test_smart_crop_2d_handles_portrait_into_landscape():
    with patch("video_templates.core.smart_crop.cv2", None):
        axis, fs, fe = calculate_smart_crop_2d("v.mp4", 0.0, 3.0, 1080, 1920, 1920, 1080)
        assert axis == "y"
        assert 0.35 <= fs <= 0.55

    crop_vf = get_crop_filter_expression(1080, 1920, 1920, 1080, 0.35, 0.50, 3.0, axis="y")
    assert "crop=1920:1080:(iw-ow)/2:" in crop_vf

    # Synthetic bright upper-third frame keeps focal_y in upper region (< 0.55)
    frame = np.zeros((180, 100, 3), dtype=np.uint8)
    frame[25:75, 20:80] = 240
    with patch("video_templates.core.smart_crop.get_face_cascade", return_value=None), patch(
        "video_templates.core.smart_crop._get_auxiliary_cascades", return_value=[]
    ):
        fx, fy = analyze_frame_focal_point(frame)
        assert 0.25 <= fx <= 0.75
        assert 0.15 <= fy <= 0.55


def test_probe_clip_dimensions_respects_rotation_metadata():
    payload = json.dumps(
        {
            "streams": [
                {
                    "width": 1920,
                    "height": 1080,
                    "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}],
                }
            ]
        }
    ).encode("utf-8")
    with patch.object(subprocess, "check_output", return_value=payload):
        assert probe_clip_dimensions("rotated.mp4") == (1080, 1920)


def test_camera_motion_presets_cover_pan_tilt_zoom_and_none():
    assert build_camera_motion_filter(1920, 1080, 3.0, camera_motion="none") == ""
    assert "1-" in build_camera_motion_filter(1920, 1080, 3.0, camera_motion="pull_out")
    pan_vf = build_camera_motion_filter(1920, 1080, 3.0, camera_motion="pan_right")
    assert "(iw-ow)*min(1,t/3.000)" in pan_vf
    tilt_vf = build_camera_motion_filter(1920, 1080, 3.0, camera_motion="tilt_up")
    assert "(ih-oh)*(1-min(1,t/3.000))" in tilt_vf


def test_diary_black_bars_layout_border_style_and_transition_aliases():
    vf_bars = build_diary_overlays(
        total_duration=45.0,
        shot_tags=[(6.0, 5.0, "PASIH UUG", "21 OCT 2026")],
        title="NUSA PENIDA",
        subtitle="Cliffs & Swells",
        aspect="16:9",
        black_bars=True,
    )
    assert "h=92:color=black@1.0" in vf_bars
    assert "h=104:color=black@1.0" in vf_bars

    layout_cfg = normalize_layout_config(
        {"layout": "diptych", "border_style": "cinema", "cards": ["a.jpg", "b.jpg"]}
    )
    assert layout_cfg is not None and layout_cfg["border_style"] == "cinema"

    t_dip, dur_dip = _normalize_transition_spec("dip_black", 0.35, 4.0, [5.0])
    assert t_dip == {"type": "fadeblack", "duration": 0.35}
    assert dur_dip == 0.35

    t_whip, _ = _normalize_transition_spec("whip_left", 0.4, 3.0, [4.0])
    assert t_whip is not None and t_whip["type"] == "smoothleft"


def test_hdr_tonemap_filter_triggers_only_on_hdr_transfers(tmp_path):
    assert build_hdr_tonemap_filter("bt709") == ""
    assert build_hdr_tonemap_filter("") == ""
    hlg = build_hdr_tonemap_filter("arib-std-b67")
    assert "zscale=t=linear:npl=100" in hlg
    assert "tonemap=tonemap=hable:desat=0" in hlg
    assert "zscale=t=bt709:m=bt709:r=tv" in hlg
    assert "tonemap=tonemap=mobius" in build_hdr_tonemap_filter("smpte2084", mode="mobius")
    assert build_hdr_tonemap_filter("arib-std-b67", mode="none") == ""

    fake_vid = tmp_path / "hlg.mp4"
    fake_vid.write_bytes(b"00")
    with patch.object(subprocess, "check_output", return_value=b"arib-std-b67\n"):
        assert probe_clip_color_transfer(fake_vid) == "arib-std-b67"

    with patch("video_templates.core.conformer.probe_clip_color_transfer", return_value="arib-std-b67"), patch.object(
        subprocess, "run"
    ) as mock_run:
        conform_clip(fake_vid, 0.0, 2.0, tmp_path / "out.mp4", target_res="1920x1080", accel="cpu", zoom_rate=0.0)
        cmd = mock_run.call_args[0][0]
        vf = cmd[cmd.index("-vf") + 1]
        assert "tonemap=tonemap=hable" in vf
        assert "zscale=t=bt709" in vf

    with patch("video_templates.core.conformer.probe_clip_color_transfer", return_value="arib-std-b67"), patch(
        "video_templates.core.grading.compute_adaptive_normalization_filter"
    ) as mock_norm:
        cf = get_adaptive_color_filter(grade_type="maritime_film", media_path=fake_vid, adaptive=True)
        assert mock_norm.call_count == 0
        assert cf
