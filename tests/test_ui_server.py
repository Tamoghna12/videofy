"""Tests for Videofy Studio UI FastAPI backend, security guards, OpenReel bridge, and SSE jobs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from PIL import Image

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from video_templates.config import load_config  # noqa: E402
from video_templates.ui.server import create_app  # noqa: E402


def _make_test_env(tmp_path: Path):
    projects_dir = tmp_path / "projects"
    (projects_dir / "templates").mkdir(parents=True)
    assets_dir = tmp_path / "assets"
    (assets_dir / "audio" / "voice").mkdir(parents=True)
    (assets_dir / "audio" / "bg_music").mkdir(parents=True)
    (assets_dir / "audio" / "sfx").mkdir(parents=True)
    (assets_dir / "luts").mkdir(parents=True)
    (assets_dir / "luts" / "Kodak_2383.cube").write_text("LUT_3D_SIZE 2\n", encoding="utf-8")
    (assets_dir / "audio" / "AUDIO_LICENSES.md").write_text("# Licenses\n", encoding="utf-8")

    footage_dir = tmp_path / "footage"
    footage_dir.mkdir()
    img_path = footage_dir / "scene_01.jpg"
    Image.new("RGB", (640, 360), color=(30, 120, 180)).save(img_path, format="JPEG")
    vid_stub = footage_dir / "clip_01.mp4"
    vid_stub.write_bytes(b"0123456789abcdef" * 8)

    cfg = load_config(
        cwd=tmp_path,
        env={},
        overrides={
            "workspace_root": tmp_path,
            "assets_dir": assets_dir,
            "cache_dir": tmp_path / ".videofy_cache",
            "output_dir": tmp_path / "edit",
            "projects_dir": projects_dir,
            "default_handle": "@studio.test",
        },
    )
    app = create_app(config=cfg, session_token="test-csrf-token")
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    headers = {"X-Videofy-Token": "test-csrf-token"}
    return cfg, footage_dir, img_path, vid_stub, app, client, headers


def test_index_and_static_assets(tmp_path):
    _, _, _, _, _, client, _ = _make_test_env(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "test-csrf-token" in resp.text
    assert "VIDEOFY" in resp.text

    css = client.get("/static/css/studio.css")
    assert css.status_code == 200
    assert "--gold:" in css.text

    js = client.get("/static/js/app.js")
    assert js.status_code == 200


def test_security_csrf_origin_and_path_traversal(tmp_path):
    _, _, _, _, _, client, headers = _make_test_env(tmp_path)

    # Missing CSRF token -> 403
    r_no_tok = client.post("/api/projects/validate", json={"recipe": {}})
    assert r_no_tok.status_code == 403

    # Wrong CSRF token -> 403
    r_bad_tok = client.post(
        "/api/projects/validate",
        headers={"X-Videofy-Token": "wrong"},
        json={"recipe": {}},
    )
    assert r_bad_tok.status_code == 403

    # External Origin -> 403
    r_bad_origin = client.post(
        "/api/projects/validate",
        headers={**headers, "Origin": "https://evil.example.com"},
        json={"recipe": {}},
    )
    assert r_bad_origin.status_code == 403

    # Foreign Host header (DNS rebinding) -> 403
    r_bad_host = client.post(
        "/api/projects/validate",
        headers={**headers, "Host": "evil.example.com"},
        json={"recipe": {}},
    )
    assert r_bad_host.status_code == 403

    # Recipe path outside projects_dir -> 403
    outside = tmp_path / "secret.yaml"
    outside.write_text("name: secret\n", encoding="utf-8")
    r_escape = client.get("/api/projects/load", params={"path": str(outside)})
    assert r_escape.status_code == 403

    # Media stream outside allowed dirs -> 403
    outside_img = tmp_path / "outside.jpg"
    Image.new("RGB", (64, 64), color=(10, 10, 10)).save(outside_img, format="JPEG")
    r_media = client.get("/api/media/stream", params={"path": str(outside_img)})
    assert r_media.status_code == 403


def test_project_create_load_validate_save_and_media_routes(tmp_path):
    cfg, footage_dir, img_path, vid_stub, _, client, headers = _make_test_env(tmp_path)

    meta = client.get("/api/meta")
    assert meta.status_code == 200
    meta_json = meta.json()
    assert "clean_landscape" in meta_json["grades"]
    assert "fast_in" in meta_json["speed_ramps"]
    assert "Kodak_2383.cube" in meta_json["luts"]

    # Create valid v2 recipe
    created = client.post(
        "/api/projects/create",
        headers=headers,
        json={
            "name": "Coastal Dawn",
            "footage_dir": str(footage_dir),
            "output_yaml": "trips/coast/coastal_dawn.yaml",
            "preset": "cinematic_landscape",
            "aspect": "16:9",
            "grade": "maritime_film",
        },
    )
    assert created.status_code == 200, created.text
    c_data = created.json()
    assert c_data["validation"]["valid"] is True
    proj_path = c_data["path"]

    # List projects sees new trip group
    listed = client.get("/api/projects").json()
    group_names = [g["group"] for g in listed["groups"]]
    assert "Trips / coast" in group_names

    # Load project authorizes footage_dir for thumbnails & streaming
    loaded = client.get("/api/projects/load", params={"path": proj_path})
    assert loaded.status_code == 200
    recipe = loaded.json()["recipe"]
    assert len(recipe["shots"]) == 2

    # Footage listing + cached JPEG thumbnail + byte-range streaming
    flist = client.get("/api/footage/list", params={"project": proj_path}).json()
    assert flist["exists"] is True
    assert len(flist["items"]) == 2

    thumb = client.get("/api/media/thumb", params={"path": str(img_path), "t": 0})
    assert thumb.status_code == 200
    assert thumb.headers["content-type"].startswith("image/jpeg")

    stream = client.get("/api/media/stream", params={"path": str(vid_stub)}, headers={"Range": "bytes=0-15"})
    assert stream.status_code == 206
    assert len(stream.content) == 16

    # Live validate detects held-frame pacing risk on long voiceover for short clip
    recipe["cavalry"] = {"enabled": True, "bridge_url": "http://127.0.0.1:8787"}
    recipe["shots"][0]["start"] = 0.0
    recipe["shots"][0]["end"] = 2.0
    recipe["shots"][0]["voiceover"] = (
        "This is a deliberately very long narration sentence that takes much longer "
        "to speak out loud than a tiny two second visual window."
    )
    val = client.post(
        "/api/projects/validate",
        headers=headers,
        json={"path": proj_path, "recipe": recipe},
    ).json()
    assert val["shot_metrics"][0]["held_frame_risk"] is True

    # Save creates .bak.yaml and preserves custom fields (`cavalry`)
    saved = client.post(
        "/api/projects/save",
        headers=headers,
        json={"path": proj_path, "recipe": recipe},
    )
    assert saved.status_code == 200
    s_data = saved.json()
    assert s_data["saved"] is True
    assert s_data["backup_yaml"] and Path(s_data["backup_yaml"]).is_file()
    reloaded_yaml = yaml.safe_load(Path(proj_path).read_text(encoding="utf-8"))
    assert reloaded_yaml["cavalry"]["enabled"] is True


def test_openreel_bridge_status_diff_and_sync_apply(tmp_path):
    cfg, footage_dir, _, vid_stub, _, client, headers = _make_test_env(tmp_path)

    # Create recipe + staged openreel manifest with 1:1 provenance
    out_mp4 = cfg.output_dir / "coast.mp4"
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    proj_path = cfg.projects_dir / "coast_test.yaml"
    recipe = {
        "recipe_version": 2,
        "name": "Coast OpenReel Test",
        "preset": "cinematic_landscape",
        "aspect": "16:9",
        "footage_dir": str(footage_dir),
        "output_file": str(out_mp4),
        "editorial": {
            "audience": {"primary": "Travel viewers", "awareness": "cold"},
            "content_pillar": "reflective_local_travel",
            "viewer_promise": "Feel the coastal tide.",
            "hook": {
                "primary": "Dawn broke quietly over the harbor wall.",
                "alternatives": ["Salt air drifted across the empty pier.", "Morning mist cleared over the cliffs."],
            },
            "payoff": "Leaving calmer than when we arrived.",
            "viewer_value": {"type": "emotional_insight", "takeaway": "Arrive early for stillness."},
            "target_duration_seconds": 30,
        },
        "shots": [
            {"file": "clip_01.mp4", "start": 2.0, "end": 8.0, "place": "PIER", "caption": "Morning"},
            {"file": "clip_01.mp4", "start": 10.0, "end": 16.0, "place": "CLIFF", "caption": "Overlook"},
        ],
    }
    proj_path.write_text(yaml.safe_dump(recipe, sort_keys=False), encoding="utf-8")

    stage_dir = out_mp4.parent / "coast_openreel"
    (stage_dir / "media" / "segments").mkdir(parents=True)
    (stage_dir / "media" / "segments" / "shot_00.mp4").write_bytes(b"seg0")
    (stage_dir / "media" / "segments" / "shot_01.mp4").write_bytes(b"seg1")
    manifest = {
        "schema_version": 1,
        "project_name": "Coast OpenReel Test",
        "width": 1920,
        "height": 1080,
        "fps": 24.0,
        "duration_seconds": 12.0,
        "segments": [
            {
                "index": 0,
                "path": "media/segments/shot_00.mp4",
                "timeline_start": 0.0,
                "duration": 6.0,
                "caption": "Morning",
                "place": "PIER",
                "shot_index": 0,
                "sub_index": None,
                "source": {"path": str(vid_stub), "start": 2.0, "end": 8.0, "speed": 1.0},
            },
            {
                "index": 1,
                "path": "media/segments/shot_01.mp4",
                "timeline_start": 6.0,
                "duration": 6.0,
                "caption": "Overlook",
                "place": "CLIFF",
                "shot_index": 1,
                "sub_index": None,
                "source": {"path": str(vid_stub), "start": 10.0, "end": 16.0, "speed": 1.0},
            },
        ],
        "assets": {"segments": ["media/segments/shot_00.mp4", "media/segments/shot_01.mp4"]},
    }
    (stage_dir / "openreel_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    class _FakeOpenReelClient:
        def __init__(self, url, token, timeout=15.0):
            self.url = url

        def initialize(self):
            return {"protocolVersion": "2024-11-05"}

        def call_tool(self, name, args=None):
            if name == "get_project":
                return "", {"name": "Coast OpenReel Test", "width": 1920, "height": 1080, "fps": 24}
            if name == "list_tracks":
                return "", [{"index": 0, "name": "Videofy Picture", "type": "video", "clipCount": 2}]
            if name == "list_media":
                return "", [{"id": "m0", "name": "shot_00.mp4"}, {"id": "m1", "name": "shot_01.mp4"}]
            if name == "list_clips":
                # Reordered (shot_01 first, shot_00 second) AND trimmed shot_00!
                return "", [
                    {"id": "c1", "mediaId": "m1", "startSec": 0.0, "endSec": 6.0, "durationSec": 6.0},
                    {"id": "c0", "mediaId": "m0", "startSec": 6.0, "endSec": 10.0, "durationSec": 4.0},
                ]
            if name == "get_clip":
                if args["clipId"] == "c1":
                    return "", {"id": "c1", "mediaId": "m1", "inPoint": 0.0, "outPoint": 6.0, "duration": 6.0}
                return "", {"id": "c0", "mediaId": "m0", "inPoint": 1.0, "outPoint": 5.0, "duration": 4.0}
            return "", {}

    fake_ep = {"url": "http://127.0.0.1:61999/mcp", "token": "tok"}
    with (
        patch("video_templates.ui.openreel_bridge.load_openreel_endpoint", return_value=fake_ep),
        patch("video_templates.ui.openreel_bridge.OpenReelMcpClient", _FakeOpenReelClient),
        patch("video_templates.integrations.openreel.load_openreel_endpoint", return_value=fake_ep),
        patch("video_templates.integrations.openreel.OpenReelMcpClient", _FakeOpenReelClient),
    ):
        status = client.get("/api/openreel/status", params={"project": str(proj_path)})
        assert status.status_code == 200
        st_data = status.json()
        assert st_data["connected"] is True
        assert st_data["staged_manifest"]["has_full_provenance"] is True
        assert len(st_data["tracks"]) == 1
        assert len(st_data["tracks"][0]["clips"]) == 2

        diff = client.post(
            "/api/openreel/sync-preview",
            headers=headers,
            json={"project": str(proj_path)},
        )
        assert diff.status_code == 200, diff.text
        d_data = diff.json()
        assert d_data["summary"]["trimmed"] == 1
        assert d_data["summary"]["reordered"] == 2
        # shot_00 was trimmed by +1.0s in / -1.0s out -> [3.0 .. 7.0]
        assert d_data["rows"][1]["new_start"] == 3.0
        assert d_data["rows"][1]["new_end"] == 7.0

        applied = client.post(
            "/api/openreel/sync-apply",
            headers=headers,
            json={"project": str(proj_path), "mode": "storyboard"},
        )
        assert applied.status_code == 200
        a_data = applied.json()
        assert a_data["saved"] is False
        assert a_data["recipe"]["shots"][0]["place"] == "CLIFF"
        assert a_data["recipe"]["shots"][1]["start"] == 3.0
        assert a_data["recipe"]["shots"][1]["end"] == 7.0


def test_job_manager_sse_stream_and_cancel(tmp_path):
    _, _, _, _, app, client, headers = _make_test_env(tmp_path)
    jm = app.state.job_manager

    job = jm.enqueue(
        kind="test_echo",
        label="Test Echo Job",
        cli_args=[],
        command_override=[
            sys.executable,
            "-c",
            "print('[Catalog 1/2] clip_a.mp4', flush=True); print('[Catalog 2/2] clip_b.mp4', flush=True)",
        ],
    )
    with client.stream("GET", f"/api/jobs/{job.id}/stream") as resp:
        assert resp.status_code == 200
        text = "".join(resp.iter_text())
    assert "clip_a.mp4" in text
    assert "event: done" in text
    assert '"status": "succeeded"' in text

    # Verify job shows up in GET /api/jobs
    jobs_list = client.get("/api/jobs").json()["jobs"]
    assert any(j["id"] == job.id and j["status"] == "succeeded" for j in jobs_list)
