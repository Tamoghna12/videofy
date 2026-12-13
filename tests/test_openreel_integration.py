"""Unit tests for Videofy -> OpenReel Desktop MCP rough-cut integration."""

from __future__ import annotations

import json
import urllib.request
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import pytest

from video_templates.integrations import openreel as openreel_mod
from video_templates.integrations.openreel import (
    ass_to_srt_text,
    endpoint_file_path,
    load_openreel_endpoint,
    map_transition_type,
    push_rough_cut_to_openreel,
    stage_openreel_roughcut,
    sync_openreel_to_project,
)


def test_ass_to_srt_deduplicates_kinetic_clauses():
    ass = "\n".join(
        [
            "[Events]",
            "Dialogue: 0,0:00:01.00,0:00:01.25,Default,,0,0,0,,{\\c&H00D0D0D0\\b0}We {\\r}{\\c&H00D0D0D0\\b0}boarded {\\r}{\\c&H00D0D0D0\\b0}early{\\r}",
            "Dialogue: 0,0:00:01.25,0:00:01.60,Default,,0,0,0,,{\\c&H0000D7FF\\b1}We {\\r}{\\c&H00D0D0D0\\b0}boarded {\\r}{\\c&H00D0D0D0\\b0}early{\\r}",
            "Dialogue: 0,0:00:01.60,0:00:02.10,Default,,0,0,0,,{\\c&H00D0D0D0\\b0}We {\\r}{\\c&H0000D7FF\\b1}boarded {\\r}{\\c&H00D0D0D0\\b0}early{\\r}",
            "Dialogue: 0,0:00:02.10,0:00:02.70,Default,,0,0,0,,{\\c&H00D0D0D0\\b0}We {\\r}{\\c&H00D0D0D0\\b0}boarded {\\r}{\\c&H0000D7FF\\b1}early{\\r}",
            "Dialogue: 0,0:00:04.00,0:00:05.50,Default,,0,0,0,,{\\c&H0000D7FF\\b1}across{\\r} {\\c&H00D0D0D0\\b0}sapphire water{\\r}",
        ]
    )
    srt = ass_to_srt_text(ass)
    assert srt.count("We boarded early") == 1
    assert "00:00:01,000 --> 00:00:02,700" in srt
    assert "00:00:04,000 --> 00:00:05,500" in srt
    assert "across sapphire water" in srt


def test_endpoint_resolution_and_transition_mapping(tmp_path, monkeypatch):
    ep_file = tmp_path / "mcp-endpoint.json"
    ep_file.write_text(
        json.dumps({"url": "http://127.0.0.1:56892/mcp", "port": 56892, "token": "secret123"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENREEL_MCP_ENDPOINT_FILE", str(ep_file))
    assert endpoint_file_path() == ep_file.resolve()
    loaded = load_openreel_endpoint()
    assert loaded["token"] == "secret123"
    assert map_transition_type("dip_black") == "dipToBlack"
    assert map_transition_type("whip_left") == "whipPan"
    assert map_transition_type("dissolve") == "crossfade"


class _FakeHttpResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeAssetServer:
    def __init__(self, files: dict[str, Path]):
        self.files = files

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def url_for(self, key: str) -> str:
        return f"http://127.0.0.1:49999/{key}"


def test_stage_and_push_rough_cut_via_mock_mcp(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    seg0 = src_dir / "seg_00.mp4"
    seg1 = src_dir / "seg_01.mp4"
    seg0.write_bytes(b"MP4SEG0")
    seg1.write_bytes(b"MP4SEG1")
    vox = src_dir / "timeline_spaced_voiceover.wav"
    vox.write_bytes(b"RIFFVOX")
    nat = src_dir / "native_audio.wav"
    nat.write_bytes(b"RIFFNAT")
    mus = src_dir / "dynamic_music.wav"
    mus.write_bytes(b"RIFFMUS")
    ass = src_dir / "subs.ass"
    ass.write_text("Dialogue: 0,0:00:00.50,0:00:02.00,Default,,0,0,0,,Hello Nusa Penida\n", encoding="utf-8")

    manifest_path = stage_openreel_roughcut(
        tmp_path / "openreel_out",
        project_name="Bali Day 2 Rough Cut",
        aspect="16:9",
        resolution="1920x1080",
        fps=24.0,
        duration=8.5,
        segments=[seg0, seg1],
        transitions=[None, {"type": "dip_black", "duration": 0.4}],
        durations=[4.2, 4.3],
        shot_rows=[{"caption": "Pier"}, {"caption": "Broken Beach"}],
        shot_tags=[(4.2, "SANUR PIER", "21 OCT"), (4.3, "BROKEN BEACH", "21 OCT")],
        title="NUSA PENIDA",
        subtitle="DAY 2",
        narration=vox,
        native_audio=nat,
        subtitles_ass=ass,
        music=mus,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["segments"]) == 2
    assert manifest["segments"][1]["transition"] == "dipToBlack"
    assert manifest["assets"]["subtitles_srt"] == "captions/subtitles.srt"

    ep_file = tmp_path / "ep.json"
    ep_file.write_text(
        json.dumps({"url": "http://127.0.0.1:56892/mcp", "port": 56892, "token": "tok-xyz"}),
        encoding="utf-8",
    )

    calls: list[tuple[str, dict]] = []
    imported_urls: list[str] = []
    tracks_state: list[dict] = []
    clips_state: dict[int, list[dict]] = {}
    media_counter = 0

    def _fake_urlopen(req, timeout=0):
        nonlocal media_counter
        assert req.headers.get("Authorization") == "Bearer tok-xyz"
        body = json.loads(req.data.decode("utf-8"))
        method = body.get("method")
        req_id = body.get("id")
        if method == "initialize":
            return _FakeHttpResponse({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2024-11-05"}})
        name = body["params"]["name"]
        args = body["params"].get("arguments") or {}
        calls.append((name, args))
        payload: dict | list = {}
        if name == "create_project":
            payload = {"id": "proj-1", "name": args["name"]}
        elif name == "add_track":
            idx = len(tracks_state)
            tracks_state.append({"id": f"trk-{idx}", "index": idx, "type": args["trackType"], "name": args["trackType"]})
            clips_state[idx] = []
            payload = {"actionId": f"act-{idx}"}
        elif name == "list_tracks":
            payload = tracks_state
        elif name == "import_media_from_url":
            imported_urls.append(args["url"])
            media_counter += 1
            payload = {"mediaId": f"med-{media_counter}", "durationSec": 4.2}
        elif name == "add_clip":
            t_idx = next(t["index"] for t in tracks_state if t["id"] == args["trackId"])
            cid = f"clip-{t_idx}-{len(clips_state[t_idx])}"
            clips_state[t_idx].append({"id": cid, "mediaId": args["mediaId"]})
            payload = {"actionId": f"act-{cid}"}
        elif name == "list_clips":
            payload = clips_state.get(int(args.get("trackIndex", 0)), [])
        return _FakeHttpResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"{name} ok\n\n{json.dumps(payload)}"}],
                    "isError": False,
                },
            }
        )

    with patch.object(openreel_mod, "LocalAssetServer", _FakeAssetServer), patch.object(
        urllib.request, "urlopen", side_effect=_fake_urlopen
    ):
        res = push_rough_cut_to_openreel(manifest_path, endpoint_file=ep_file)

    assert res["project_id"] == "proj-1"
    assert res["video_clips"] == 2
    assert res["audio_tracks"] == 3
    assert res["transitions"] == 1
    assert res["subtitles_imported"] is True
    assert res["titles_added"] == 3
    assert len(imported_urls) == 5
    assert any(c[0] == "save_project" for c in calls)


def test_loopback_blocked_error_surfaces_actionable_hint(tmp_path):
    seg0 = tmp_path / "seg_00.mp4"
    seg0.write_bytes(b"MP4")
    manifest_path = stage_openreel_roughcut(
        tmp_path / "stage",
        project_name="Test",
        aspect="16:9",
        resolution="1920x1080",
        fps=24.0,
        duration=2.0,
        segments=[seg0],
        transitions=[None],
        durations=[2.0],
    )
    ep_file = tmp_path / "ep_blocked.json"
    ep_file.write_text(
        json.dumps({"url": "http://127.0.0.1:56892/mcp", "port": 56892, "token": "t"}),
        encoding="utf-8",
    )

    def _blocked_urlopen(req, timeout=0):
        body = json.loads(req.data.decode("utf-8"))
        req_id = body.get("id")
        if body.get("method") == "initialize":
            res = {"protocolVersion": "2024-11-05"}
        else:
            name = body["params"]["name"]
            if name == "import_media_from_url":
                res = {
                    "content": [{"type": "text", "text": "Refusing to fetch a private/loopback host (127.0.0.1)"}],
                    "isError": True,
                }
            elif name == "list_tracks":
                res = {"content": [{"type": "text", "text": 'ok\n\n[{"id":"v1","index":0,"type":"video"}]'}], "isError": False}
            else:
                res = {"content": [{"type": "text", "text": 'ok\n\n{"id":"p1"}'}], "isError": False}
        return _FakeHttpResponse({"jsonrpc": "2.0", "id": req_id, "result": res})

    with patch.object(openreel_mod, "LocalAssetServer", _FakeAssetServer), patch.object(
        urllib.request, "urlopen", side_effect=_blocked_urlopen
    ):
        with pytest.raises(RuntimeError, match="OPENREEL_ALLOW_LOCAL_FETCH=1"):
            push_rough_cut_to_openreel(manifest_path, endpoint_file=ep_file)


def test_sync_openreel_to_project_round_trip_trims_and_preserves_metadata(tmp_path):
    import yaml

    footage_dir = tmp_path / "footage"
    footage_dir.mkdir()
    proj_yaml = tmp_path / "trip.yaml"
    recipe = {
        "recipe_version": 2,
        "name": "Round Trip Test",
        "footage_dir": str(footage_dir),
        "output_file": str(tmp_path / "out" / "trip.mp4"),
        "grade": "maritime_film",
        "shots": [
            {
                "place": "SANUR PIER",
                "voiceover": "Leaving at dawn.",
                "clips": [
                    {"file": "clip_a.MP4", "start": 10.0, "end": 16.0},
                    {"file": "clip_b.MP4", "start": 2.0, "end": 7.0},
                ],
            },
            {
                "place": "BROKEN BEACH",
                "file": "clip_c.MP4",
                "start": 5.0,
                "end": 12.0,
                "speed_ramp": "hero_slowmo",
            },
        ],
    }
    proj_yaml.write_text(yaml.safe_dump(recipe, sort_keys=False), encoding="utf-8")

    seg_dir = tmp_path / "segs"
    seg_dir.mkdir()
    segs = [seg_dir / f"s{i}.mp4" for i in range(3)]
    for s in segs:
        s.write_bytes(b"MP4")

    manifest_path = stage_openreel_roughcut(
        tmp_path / "out" / "trip_openreel",
        project_name="Round Trip Test",
        aspect="16:9",
        resolution="1920x1080",
        fps=24.0,
        duration=15.0,
        segments=segs,
        transitions=[None, None, None],
        durations=[6.0, 5.0, 7.0],
        shot_rows=[
            {"shot_index": 0, "sub_index": 0, "caption": "Sanur", "source": {"path": str(footage_dir / "clip_a.MP4"), "start": 10.0, "end": 16.0, "speed": 1.0}},
            {"shot_index": 0, "sub_index": 1, "caption": "Sanur", "source": {"path": str(footage_dir / "clip_b.MP4"), "start": 2.0, "end": 7.0, "speed": 1.0}},
            {"shot_index": 1, "sub_index": None, "caption": "Arch", "source": {"path": str(footage_dir / "clip_c.MP4"), "start": 5.0, "end": 12.0, "speed": 1.2}},
        ],
    )
    ep_file = tmp_path / "ep_sync.json"
    ep_file.write_text(json.dumps({"url": "http://127.0.0.1:56892/mcp", "port": 56892, "token": "t"}), encoding="utf-8")

    # Simulate trimming shot_00 to [1.0..4.5], dropping shot_01, and trimming shot_02 to [0.5..3.0]
    def _sync_urlopen(req, timeout=0):
        body = json.loads(req.data.decode("utf-8"))
        req_id = body.get("id")
        if body.get("method") == "initialize":
            return _FakeHttpResponse({"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2024-11-05"}})
        name = body["params"]["name"]
        args = body["params"].get("arguments") or {}
        payload: dict | list = {}
        if name == "list_tracks":
            payload = [{"id": "v1", "index": 0, "type": "video", "name": "Videofy Picture (V1)", "clipCount": 2}]
        elif name == "list_media":
            payload = [
                {"id": "m0", "name": "shot_00.mp4"},
                {"id": "m1", "name": "shot_01.mp4"},
                {"id": "m2", "name": "shot_02.mp4"},
            ]
        elif name == "list_clips":
            payload = [
                {"id": "c0", "mediaId": "m0", "startSec": 0.0, "durationSec": 3.5},
                {"id": "c2", "mediaId": "m2", "startSec": 3.5, "durationSec": 2.5},
            ]
        elif name == "get_clip":
            if args["clipId"] == "c0":
                payload = {"id": "c0", "mediaId": "m0", "inPoint": 1.0, "outPoint": 4.5, "duration": 3.5}
            else:
                payload = {"id": "c2", "mediaId": "m2", "inPoint": 0.5, "outPoint": 3.0, "duration": 2.5}
        return _FakeHttpResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"ok\n\n{json.dumps(payload)}"}], "isError": False},
            }
        )

    with patch.object(urllib.request, "urlopen", side_effect=_sync_urlopen):
        res = sync_openreel_to_project(proj_yaml, manifest_path=manifest_path, endpoint_file=ep_file, in_place=True)

    assert res["synced_clips"] == 2
    assert res["synced_shots"] == 2
    assert res["backup_yaml"] and Path(res["backup_yaml"]).is_file()
    updated = yaml.safe_load(proj_yaml.read_text(encoding="utf-8"))
    assert updated["grade"] == "maritime_film"
    assert updated["shots"][0]["voiceover"] == "Leaving at dawn."
    assert updated["shots"][0]["clips"][0]["start"] == 11.0
    assert updated["shots"][0]["clips"][0]["end"] == 14.5
    # Speed=1.2 on shot_02: 5.0 + 0.5*1.2 = 5.6; 5.0 + 3.0*1.2 = 8.6
    assert updated["shots"][1]["start"] == 5.6
    assert updated["shots"][1]["end"] == 8.6
    assert updated["shots"][1]["speed_ramp"] == "hero_slowmo"
