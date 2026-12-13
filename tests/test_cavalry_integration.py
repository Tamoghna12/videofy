"""Tests for Cavalry GUI Dynamic Rendering & WebServer bridge integration (Option B)."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import render_template
from video_templates.core.overlays import build_diary_overlays, build_timeline_overlays
from video_templates.core.project_validation import validate_recipe
from video_templates.core.story_planner import write_cavalry_cues
from video_templates.integrations.cavalry import (
    build_cavalry_cues,
    build_cavalry_overlay_filter,
    discover_cavalry_cards,
    export_cavalry_cues,
    normalize_cavalry_config,
    parse_location_date,
    trigger_cavalry_webserver,
)
from video_templates.presets import cinematic_landscape


def _sample_recipe(tmp_path: Path) -> dict:
    footage = tmp_path / "footage"
    footage.mkdir(exist_ok=True)
    img = footage / "clip_01.jpg"
    Image.new("RGB", (640, 360), (24, 60, 96)).save(img)

    return {
        "recipe_version": 2,
        "name": "Cavalry Travel Test",
        "preset": "cinematic_landscape",
        "aspect": "16:9",
        "black_bars": True,
        "footage_dir": str(footage),
        "output_file": str(tmp_path / "out" / "final.mp4"),
        "title": "UBUD // MORNING LIGHT",
        "subtitle": "Day 2 Travel Diary",
        "outro_title": "UNTIL NEXT TIME",
        "outro_subtitle": "@tamoghna.travels",
        "handle": "@tamoghna.travels",
        "date": "2026-03-14",
        "editorial": {
            "audience": {"primary": "Travelers", "awareness": "cold"},
            "content_pillar": "reflective_local_travel",
            "viewer_promise": "Walk Ubud before the crowds arrive.",
            "hook": {
                "primary": "Dawn breaks quietly over Ubud.",
                "alternatives": ["First light in Bali.", "Morning mist across Ubud."],
            },
            "payoff": "Quiet mornings beat packed itineraries.",
            "viewer_value": {"type": "emotional_insight", "takeaway": "Wake up early."},
            "target_duration_seconds": 18,
        },
        "shots": [
            {"file": "clip_01.jpg", "duration": 5.0, "place": "TEGALLALANG // 6:30 AM"},
            {
                "file": "clip_01.jpg",
                "duration": 5.5,
                "transition": "dissolve",
                "transition_duration": 0.5,
                "location": "CAMPUGHAN RIDGE",
                "date": "DAY 2",
                "elevation": "1,400 FT",
            },
        ],
        "cavalry": {
            "enabled": True,
            "replace_overlays": "auto",
            "detect_beats": False,
        },
    }


def test_parse_location_date_and_cues_export(tmp_path):
    parsed = parse_location_date("DARJEELING // DAY 1 // 6,700 FT")
    assert parsed["location"] == "DARJEELING"
    assert parsed["date"] == "DAY 1"
    assert parsed["elevation"] == "6,700 FT"

    cfg = _sample_recipe(tmp_path)
    out = write_cavalry_cues(cfg, beat_times=[0.5, 2.0, 4.8, 6.2, 9.0], fps=24.0)

    cues_file = out["cues_file"]
    cards_dir = out["cards_dir"]
    assert cues_file.is_file()
    assert cards_dir.is_dir()
    assert len(out["scripts"]) == 2
    pre_js, srv_js = out["scripts"]
    assert "api.getDynamicIndex()" in pre_js.read_text(encoding="utf-8")
    srv_text = srv_js.read_text(encoding="utf-8")
    assert "api.WebServer()" in srv_text
    assert "server.getNewestPost()" in srv_text
    assert "ui.show()" in srv_text
    assert "api.renderPNGFrame" in srv_text
    assert "_renderAnimatedIntro" in srv_text
    assert "_renderAnimatedOutro" in srv_text
    assert "function _hasCustomTemplateLayers()" in srv_text
    assert "function _deleteTempLayers(" in srv_text
    assert "function _clearCompLayers(" in srv_text
    assert "stroke.trimEnd" in srv_text
    assert "api.magicEasing" in srv_text
    assert "cavalry_manifest.json" in srv_text

    payload = json.loads(cues_file.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["dynamic_rendering"] == {"count": 4, "range_spec": "0,3"}
    assert [c["id"] for c in payload["cues"]] == ["intro", "shot_01", "shot_02", "outro"]
    assert payload["cues"][0]["animate"] is True
    assert payload["cues"][3]["animate"] is True
    assert payload["cues"][1]["animate"] is False
    assert payload["cues"][3]["cta"] == "SUBSCRIBE  •  MORE EPISODES"
    assert payload["cues"][1]["location"] == "TEGALLALANG"
    assert payload["cues"][1]["date"] == "6:30 AM"
    assert payload["cues"][2]["location"] == "CAMPUGHAN RIDGE"
    assert payload["cues"][2]["elevation"] == "1,400 FT"
    # Second shot overlaps first by 0.5s dissolve transition
    assert abs(payload["cues"][2]["start_seconds"] - 4.5) < 1e-2
    assert 4.8 in payload["cues"][1]["beat_times"]


def test_cavalry_webserver_trigger_and_wait_polling(tmp_path, monkeypatch):
    cfg = _sample_recipe(tmp_path)
    exported = export_cavalry_cues(cfg, beat_times=[0.8, 3.0])
    cards_dir = exported["cards_dir"]
    received: list[tuple[str, dict]] = []

    class _FakeResp:
        status = 200

        def __init__(self, payload: bytes):
            self._buf = io.BytesIO(payload)

        def read(self):
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=10.0):
        body = json.loads(req.data.decode("utf-8"))
        received.append((req.full_url, body))
        # Simulate Cavalry desktop exporting the alpha title card and manifest after POST
        Image.new("RGBA", (320, 90), (229, 169, 60, 210)).save(cards_dir / "card_00_intro.png")
        (cards_dir / "cavalry_manifest.json").write_text(
            json.dumps({"status": "done", "cards": [{"id": "intro", "file": "card_00_intro.png", "start": 0.4, "duration": 2.5}]}),
            encoding="utf-8",
        )
        return _FakeResp(b"queued")

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    res = trigger_cavalry_webserver(
        exported["cues_file"],
        bridge_url="http://127.0.0.1:8787",
        render_queue_item="rqi_title_cards",
        wait_seconds=2.0,
        poll_interval=0.1,
        cards_dir=cards_dir,
    )

    assert res["status"] == 200
    assert res["cards_found"] == 1
    assert received[0][0] == "http://127.0.0.1:8787/post"
    assert received[0][1]["action"] == "render_cues"
    assert received[0][1]["render_queue_item"] == "rqi_title_cards"
    assert len(received[0][1]["cues"]) == 4


def test_discover_cavalry_cards_sequences_and_real_ffmpeg_composite(tmp_path):
    cfg = _sample_recipe(tmp_path)
    exported = export_cavalry_cues(cfg, beat_times=[1.0])
    cards_dir = exported["cards_dir"]

    # Create a real RGBA transparent title badge PNG for intro
    badge = Image.new("RGBA", (640, 120), (0, 0, 0, 0))
    draw = ImageDraw.Draw(badge)
    draw.rectangle([10, 10, 630, 110], fill=(15, 18, 24, 210), outline=(229, 169, 60, 255), width=3)
    badge.save(cards_dir / "card_00_intro.png")

    # Also test PNG sequence discovery for shot_01 even if a stale single-frame PNG exists
    for frame_idx in range(3):
        frame = Image.new("RGBA", (400, 80), (229, 169, 60, 180))
        frame.save(cards_dir / f"card_01_shot_01_{frame_idx:04d}.png")
    Image.new("RGBA", (400, 80), (229, 169, 60, 180)).save(cards_dir / "card_01_shot_01.png")

    discovered = discover_cavalry_cards(cards_dir, cues_path=exported["cues_file"], total_duration=10.0)
    assert [c["id"] for c in discovered] == ["shot_01", "intro"]
    intro_card = next(c for c in discovered if c["id"] == "intro")
    shot_card = next(c for c in discovered if c["id"] == "shot_01")
    assert intro_card["is_image"] is True
    assert shot_card["is_sequence"] is True
    assert "%04d.png" in shot_card["sequence_pattern"]

    # Real FFmpeg alpha composite smoke test on both static RGBA card and animated PNG sequence
    out_mp4 = tmp_path / "comp.mp4"
    inputs, chain, out_lbl = build_cavalry_overlay_filter(
        [intro_card, shot_card],
        base_label="[vbase]",
        target_res="640x360",
        fps=24,
        first_card_input_idx=1,
    )
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "color=c=0x1E3A5F:s=640x360:d=3.0:r=24",
        *inputs,
        "-filter_complex", f"[0:v]format=yuv420p[vbase];{chain};{out_lbl}format=yuv420p[vout]",
        "-map", "[vout]", "-c:v", "libx264", "-preset", "ultrafast", "-t", "3.0", str(out_mp4),
    ]
    subprocess.run(cmd, check=True)
    assert out_mp4.is_file() and out_mp4.stat().st_size > 1000


def test_suppress_roles_and_validation_and_preset_wiring(tmp_path, monkeypatch):
    # 1. Selective overlay suppression keeps black bars while skipping Cavalry-replaced text cards
    vf = build_timeline_overlays(
        20.0,
        shot_captions=[(5.0, "UBUD")],
        intro_title="HELLO",
        outro_title="BYE",
        aspect="16:9",
        black_bars=True,
        suppress_roles={"intro", "outro"},
    )
    assert "drawbox=x=0:y=0:w=1920:h=120" in vf
    assert "HELLO" not in vf
    assert "BYE" not in vf
    assert "UBUD" in vf

    diary_vf = build_diary_overlays(
        20.0,
        shot_tags=[(1.0, 5.0, "UBUD", "DAY 2")],
        title="HELLO",
        outro_title="BYE",
        aspect="16:9",
        black_bars=True,
        suppress_roles={"intro", "shot", "outro"},
    )
    assert "drawbox=x=0:y=0:w=1920:h=92" in diary_vf
    assert "HELLO" not in diary_vf
    assert "UBUD" not in diary_vf
    assert "BYE" not in diary_vf

    # 2. Project validation handles cavalry mapping & pending cards warning without failing
    cfg = _sample_recipe(tmp_path)
    val_res = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
    assert val_res.valid
    assert any(w.code == "cavalry_cards_pending" for w in val_res.warnings)

    # Fallback cue building works cleanly on recipes without editorial block
    v1_payload = build_cavalry_cues({"shots": cfg["shots"], "title": "V1", "cavalry": True}, beat_times=[1.0])
    assert [c["id"] for c in v1_payload["cues"]] == ["intro", "shot_01", "shot_02"]

    bad_cfg = _sample_recipe(tmp_path)
    bad_cfg["cavalry"] = {"enabled": True, "bridge_url": "ftp://invalid"}
    assert not validate_recipe(bad_cfg, render_template.PRESETS, render_template.resolve_project_path).valid

    # 2b. CLI --plan automatically exports cavalry_cues.json + JS scripts when cavalry is enabled
    import sys

    import yaml

    recipe_path = tmp_path / "cli_recipe.yaml"
    cli_cfg = _sample_recipe(tmp_path)
    cli_cfg["music"] = "sunset_lofi_guitar.mp3"
    cli_cfg["music_rights"] = {
        "asset": "sunset_lofi_guitar.mp3",
        "license_type": "cc0",
        "commercial_use": True,
        "evidence": "assets/audio/AUDIO_LICENSES.md#background-music-catalog-bgm",
    }
    recipe_path.write_text(yaml.safe_dump(cli_cfg, sort_keys=False), encoding="utf-8")
    cli_proc = subprocess.run(
        [sys.executable, str(Path(render_template.__file__).resolve()), "--project", str(recipe_path), "--plan"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=True,
    )
    assert "Cavalry cues JSON" in cli_proc.stdout
    assert (tmp_path / "out" / "cavalry_cues.json").is_file()
    assert (tmp_path / "out" / "cavalry_scripts" / "cavalry_webserver_bridge.js").is_file()

    # 3. Preset wiring composites Cavalry card when present and suppresses built-in intro text
    exported = export_cavalry_cues(cfg, beat_times=[])
    Image.new("RGBA", (640, 120), (229, 169, 60, 200)).save(exported["cards_dir"] / "card_00_intro.png")

    sr = 48000
    tone = 0.2 * np.sin(2 * np.pi * 440.0 * np.linspace(0, 1.0, sr, endpoint=False))
    bgm_wav = tmp_path / "bgm.wav"
    import wave

    stereo = np.column_stack((tone, tone))
    with wave.open(str(bgm_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((stereo * 32767.0).astype("<i2").tobytes())

    out_mp4 = tmp_path / "out" / "final.mp4"
    monkeypatch.setattr(cinematic_landscape, "conform_clip", lambda *a, out_path, **kw: Path(out_path).write_bytes(b"seg") and None)
    monkeypatch.setattr(cinematic_landscape, "assemble_timeline_with_transitions", lambda **kw: Path(kw["raw_master"]).write_bytes(b"raw") and None)
    monkeypatch.setattr(cinematic_landscape, "probe_clip_duration", lambda p: 5.0)
    monkeypatch.setattr(cinematic_landscape, "validate_deliverable", lambda *a, **kw: {"ok": True})
    monkeypatch.setattr(cinematic_landscape.subprocess, "check_output", lambda *a, **kw: b"10.0\n")

    mux_cmds: list[list[str]] = []

    def _fake_run(cmd, check=False, **kw):
        mux_cmds.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"mp4")
        return None

    monkeypatch.setattr(cinematic_landscape.subprocess, "run", _fake_run)

    result = cinematic_landscape.render(
        footage_dir=cfg["footage_dir"],
        output_file=str(out_mp4),
        shots=cfg["shots"],
        title=cfg["title"],
        subtitle=cfg["subtitle"],
        outro_title=cfg["outro_title"],
        music_track=str(bgm_wav),
        cavalry=cfg["cavalry"],
        cavalry_cues_file=str(exported["cues_file"]),
        cavalry_cards_dir=str(exported["cards_dir"]),
        black_bars=True,
        preview=True,
        use_cache=False,
        audio_qc=False,
        sfx_cues=False,
    )

    assert len(result["cavalry_cards"]) == 1
    assert result["cavalry_cards"][0]["id"] == "intro"
    video_mux_cmd = mux_cmds[-1]
    assert str(exported["cards_dir"] / "card_00_intro.png") in video_mux_cmd
    flt = video_mux_cmd[video_mux_cmd.index("-filter_complex") + 1]
    assert "overlay=" in flt
    assert "UBUD // MORNING LIGHT" not in flt
    assert normalize_cavalry_config(False) is None
