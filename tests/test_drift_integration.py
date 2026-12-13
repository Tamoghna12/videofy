import json
from pathlib import Path

import pytest

from video_templates.integrations.drift import create_drift_project, publish_finishing_package


def test_finishing_package_is_portable_and_complete(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    files = {}
    for name in ("mix.mp4", "clean.mp4", "shot.mp4", "voice.wav", "captions.ass", "music.mp3"):
        files[name] = inputs / name
        files[name].write_bytes(name.encode())
    package = tmp_path / "package"
    manifest_path = publish_finishing_package(
        package,
        project_name="Test",
        aspect="9:16",
        resolution="1080x1920",
        fps=24,
        duration=4.5,
        reference_mix=files["mix.mp4"],
        clean_master=files["clean.mp4"],
        segments=[files["shot.mp4"]],
        shot_rows=[{"index": 0, "timeline_start": 0, "duration": 4.5}],
        narration=files["voice.wav"],
        subtitles=files["captions.ass"],
        music=files["music.mp3"],
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["assets"]["reference_mix"] == "media/reference_mix.mp4"
    assert manifest["assets"]["segments"] == ["media/segments/shot_00.mp4"]
    for value in (manifest["assets"]["reference_mix"], *manifest["assets"]["segments"]):
        assert (package / value).is_file()


class FakeClient:
    def __init__(self):
        self.calls = []
        self.clip_counter = 0

    def call_json(self, name, arguments=None):
        arguments = arguments or {}
        self.calls.append((name, arguments))
        if name == "import_media":
            return {
                "ok": True,
                "assets": [
                    {"id": f"asset-{index}", "name": Path(path).name}
                    for index, path in enumerate(arguments["paths"])
                ],
            }
        if name == "place_clip":
            self.clip_counter += 1
            return {"ok": True, "id": f"clip-{self.clip_counter}"}
        if name == "add_subtitle_clip":
            return {"ok": True, "id": "subtitles"}
        if name == "inspect":
            saved = next(args["path"] for op, args in self.calls if op == "save_project")
            return {"ok": True, "dirty": False, "path": saved, "revision": 8}
        return {"ok": True}


def make_manifest(tmp_path):
    package = tmp_path / "package"
    for relative in ("media/segments/shot_00.mp4", "audio/narration.wav"):
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    manifest = {
        "schema_version": 1,
        "project": {
            "name": "Pilot",
            "resolution": "1080x1920",
            "fps": 24,
            "duration_seconds": 4,
        },
        "assets": {
            "segments": ["media/segments/shot_00.mp4"],
            "reference_mix": None,
            "narration": "audio/narration.wav",
            "music": None,
            "ambience": None,
        },
        "timeline": [{
            "index": 0, "timeline_start": 0, "duration": 4,
            "caption": "HOOK", "voiceover": "Start here.",
            "voiceover_start": 0.1, "voiceover_end": 2.2,
        }],
    }
    manifest_path = package / "videofy-drift.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_path


def test_create_drift_project_places_segments_stems_and_cues(tmp_path):
    manifest_path = make_manifest(tmp_path)
    client = FakeClient()
    output = tmp_path / "pilot.drift"
    result = create_drift_project(client, manifest_path, output)
    assert result == {
        "project": str(output.resolve()), "segments": 1,
        "audio_tracks": ["narration"], "subtitle_cues": 1,
        "music_ducking_keyframes": 0, "revision": 8,
    }
    operations = [name for name, _ in client.calls]
    assert operations[:7] == [
        "new_project", "set_project_setup", "set_metadata", "import_media",
        "place_clip", "set_clip_name", "place_clip",
    ]
    assert operations[-4:] == ["add_subtitle_clip", "set_subtitle_cues", "save_project", "inspect"]
    assert ("set_duration", {"clip": "clip-2", "duration": 4}) in client.calls
    assert ("set_volume", {"clip": "clip-2", "value": 1.0}) in client.calls


def test_create_drift_project_rejects_path_escape(tmp_path):
    manifest_path = make_manifest(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["assets"]["segments"] = ["../../outside.mp4"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="escapes"):
        create_drift_project(FakeClient(), manifest_path, tmp_path / "pilot.drift")
