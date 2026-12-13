"""Drift interchange packaging and localhost MCP client support."""

from __future__ import annotations

import json
import os
import queue
import shutil
# Subprocess calls use argv lists, never a shell, and pinned executable discovery.
import subprocess  # nosec B404
import threading
from pathlib import Path
from typing import Any, Iterable


SCHEMA_VERSION = 1


def locate_drift_executable(project_root: Path) -> Path:
    """Find an explicit, project-local, installed, or PATH Drift executable."""
    configured = os.environ.get("DRIFT_EXECUTABLE")
    candidates = [Path(configured)] if configured else []
    candidates.extend(
        [
            project_root / "tools" / "drift" / "drift.exe",
            Path("C:/Program Files/Drift/drift.exe"),
            Path("C:/Program Files (x86)/Drift/drift.exe"),
        ]
    )
    candidates.extend(sorted((project_root / "tools").glob("drift-*/**/drift.exe"), reverse=True))
    path_match = shutil.which("drift")
    if path_match:
        candidates.append(Path(path_match))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        "Drift was not found. Install the pinned portable build described in docs/DRIFT.md "
        "or set DRIFT_EXECUTABLE."
    )


def _copy(source: Path | None, destination: Path, package_root: Path) -> str | None:
    if source is None or not source.is_file():
        return None
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination.relative_to(package_root).as_posix()


def publish_finishing_package(
    destination: Path,
    *,
    project_name: str,
    aspect: str,
    resolution: str,
    fps: float,
    duration: float,
    reference_mix: Path,
    clean_master: Path,
    segments: Iterable[Path],
    shot_rows: Iterable[dict[str, Any]],
    narration: Path | None = None,
    subtitles: Path | None = None,
    music: Path | None = None,
    ambience: Path | None = None,
) -> Path:
    """Publish editable stems and a portable timeline manifest for Drift."""
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    copied_segments = []
    for index, segment in enumerate(segments):
        relative = Path("media") / "segments" / f"shot_{index:02d}.mp4"
        _copy(Path(segment), destination / relative, destination)
        copied_segments.append(relative.as_posix())

    assets = {
        "reference_mix": _copy(reference_mix, destination / "media" / "reference_mix.mp4", destination),
        "clean_master": _copy(clean_master, destination / "media" / "clean_master.mp4", destination),
        "narration": _copy(narration, destination / "audio" / "narration.wav", destination),
        "subtitles": _copy(subtitles, destination / "captions" / "kinetic_highlight.ass", destination),
        "music": _copy(
            music,
            destination / "audio" / f"music{music.suffix}" if music else destination / "audio/music",
            destination,
        ),
        "ambience": _copy(
            ambience,
            destination / "audio" / f"ambience{ambience.suffix}" if ambience else destination / "audio/ambience",
            destination,
        ),
        "segments": copied_segments,
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generator": "videofy",
        "project": {
            "name": project_name,
            "aspect": aspect,
            "resolution": resolution,
            "fps": fps,
            "duration_seconds": round(duration, 3),
        },
        "assets": assets,
        "timeline": list(shot_rows),
        "drift": {
            "role": "optional finishing and review backend",
            "source_of_truth": "Videofy recipe and this manifest",
            "warning": "The reference mix is for comparison; edit the clean segments and separate stems.",
        },
    }
    manifest_path = destination / "videofy-drift.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


class DriftMcpClient:
    """Minimal newline-delimited MCP client for Drift's headless stdio mode."""

    def __init__(
        self,
        executable: Path,
        project: Path | None = None,
        log_file: Path | None = None,
        timeout_seconds: float = 30,
    ):
        command = [str(executable), "--headless"]
        if project:
            command.append(str(project))
        self._log_handle = open(log_file, "a", encoding="utf-8") if log_file else subprocess.DEVNULL
        # The command is an argv list produced by pinned executable discovery.
        self._process = subprocess.Popen(  # nosec B603
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._next_id = 1
        self._timeout_seconds = timeout_seconds
        self._stdout_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stdout_thread = threading.Thread(target=self._drain_stdout, daemon=True)
        self._stderr_thread.start()
        self._stdout_thread.start()
        self.request(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "videofy", "version": "1.1.0"},
            },
        )
        self.notify("notifications/initialized", {})

    def _drain_stderr(self) -> None:
        stderr = self._process.stderr
        if stderr is None:
            return
        for line in stderr:
            if self._log_handle is not subprocess.DEVNULL:
                self._log_handle.write(line)
                self._log_handle.flush()

    def _drain_stdout(self) -> None:
        stdout = self._process.stdout
        if stdout is None:
            self._stdout_queue.put(None)
            return
        for line in stdout:
            try:
                self._stdout_queue.put(json.loads(line))
            except json.JSONDecodeError:
                continue
        self._stdout_queue.put(None)

    def _send(self, payload: dict[str, Any]) -> None:
        if self._process.poll() is not None:
            raise RuntimeError(f"Drift exited with code {self._process.returncode}")
        if self._process.stdin is None:
            raise RuntimeError("Drift MCP stdin is unavailable")
        self._process.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        self._process.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        request_id = self._next_id
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        while True:
            try:
                response = self._stdout_queue.get(timeout=self._timeout_seconds)
            except queue.Empty as error:
                raise TimeoutError(f"Drift MCP {method} timed out after {self._timeout_seconds}s") from error
            if response is None:
                raise RuntimeError("Drift MCP closed stdout before replying")
            if response.get("id") != request_id:
                continue
            if "error" in response:
                raise RuntimeError(f"Drift MCP {method} failed: {response['error']}")
            return response.get("result")

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        result = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            text = " ".join(block.get("text", "") for block in result.get("content", []))
            raise RuntimeError(f"Drift tool {name} failed: {text}")
        return result

    def call_json(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self.call_tool(name, arguments)
        for block in result.get("content", []):
            if block.get("type") != "text":
                continue
            try:
                value = json.loads(block.get("text", ""))
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                if value.get("ok") is False:
                    raise RuntimeError(f"Drift tool {name} failed: {value}")
                return value
        raise RuntimeError(f"Drift tool {name} returned no JSON object")

    def close(self) -> None:
        if self._process.stdin:
            self._process.stdin.close()
        try:
            self._process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._process.terminate()
            self._process.wait(timeout=10)
        if self._log_handle is not subprocess.DEVNULL:
            self._log_handle.close()

    def __enter__(self) -> "DriftMcpClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def create_drift_project(client: DriftMcpClient, manifest_path: Path, project_path: Path) -> dict[str, Any]:
    """Create and save an editable Drift project from a Videofy finishing package."""
    manifest_path = manifest_path.resolve()
    project_path = project_path.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Unsupported Drift interchange schema: {manifest.get('schema_version')}")
    base = manifest_path.parent

    def packaged_path(relative: str) -> Path:
        value = Path(relative)
        if value.is_absolute():
            raise ValueError(f"Finishing-package asset must be relative: {relative}")
        resolved = (base / value).resolve()
        if base != resolved and base not in resolved.parents:
            raise ValueError(f"Finishing-package asset escapes its package: {relative}")
        if not resolved.is_file():
            raise FileNotFoundError(f"Finishing-package asset is missing: {relative}")
        return resolved

    project = manifest["project"]
    width, height = (int(value) for value in project["resolution"].split("x", 1))
    client.call_json("new_project")
    client.call_json("set_project_setup", {"width": width, "height": height, "fps": round(project["fps"])})
    client.call_json(
        "set_metadata",
        {
            "title": project["name"],
            "author": "Videofy",
            "description": "Editable finishing project generated from videofy-drift.json",
        },
    )

    assets = manifest["assets"]
    import_keys = ["reference_mix", "narration", "music", "ambience"]
    media_paths = [str(packaged_path(assets[key])) for key in import_keys if assets.get(key)]
    segment_paths = [str(packaged_path(relative)) for relative in assets.get("segments", [])]
    timeline = manifest.get("timeline", [])
    if len(timeline) != len(segment_paths):
        raise ValueError("Finishing-package timeline and segment counts do not match")
    imported = client.call_json("import_media", {"paths": segment_paths + media_paths})
    missing = imported.get("missing", [])
    if missing:
        raise FileNotFoundError(f"Drift could not import finishing-package media: {missing}")
    asset_rows = imported.get("assets", [])
    segment_assets = asset_rows[: len(segment_paths)]
    extra_assets = dict(zip([key for key in import_keys if assets.get(key)], asset_rows[len(segment_paths) :]))
    if len(segment_assets) != len(segment_paths):
        raise RuntimeError("Drift did not return an asset for every packaged segment")

    placed_segments = []
    for row, asset in zip(timeline, segment_assets):
        placed = client.call_json("place_clip", {"asset": asset["id"], "at": row["timeline_start"]})
        clip_id = placed.get("clip") or placed.get("id")
        if clip_id:
            client.call_json("set_clip_name", {"clip": clip_id, "name": row.get("caption") or f"Shot {row['index'] + 1}"})
        placed_segments.append(placed)

    placed_audio = {}
    for key in ("narration", "music", "ambience"):
        if key not in extra_assets:
            continue
        placed_audio[key] = client.call_json(
            "place_clip", {"asset": extra_assets[key]["id"], "at": 0, "new_track": True}
        )

    cues = [
        {
            "start": row["voiceover_start"],
            "end": row["voiceover_end"],
            "text": row["voiceover"],
        }
        for row in timeline
        if row.get("voiceover") and row.get("voiceover_start") is not None and row.get("voiceover_end") is not None
    ]
    audio_levels = {"narration": 1.0, "music": 0.18, "ambience": 0.08}
    for key, placed in placed_audio.items():
        clip_id = placed.get("clip") or placed.get("id")
        client.call_json("set_duration", {"clip": clip_id, "duration": project["duration_seconds"]})
        client.call_json("set_volume", {"clip": clip_id, "value": audio_levels[key]})

    ducking_keyframes = 0
    if "music" in placed_audio:
        music_clip = placed_audio["music"].get("clip") or placed_audio["music"].get("id")
        for cue in cues:
            for at, value in (
                (max(0.0, cue["start"] - 0.15), audio_levels["music"]),
                (cue["start"], 0.06),
                (cue["end"], 0.06),
                (cue["end"] + 0.2, audio_levels["music"]),
            ):
                client.call_json("set_volume", {"clip": music_clip, "at": round(at, 3), "value": value})
                ducking_keyframes += 1

    subtitle_clip = None
    if cues:
        subtitle_clip = client.call_json("add_subtitle_clip", {"at": 0})
        subtitle_id = subtitle_clip.get("clip") or subtitle_clip.get("id")
        client.call_json("set_subtitle_cues", {"clip": subtitle_id, "cues": cues})

    project_path.parent.mkdir(parents=True, exist_ok=True)
    client.call_json("save_project", {"path": str(project_path)})
    state = client.call_json("inspect", {"clips": True})
    if state.get("dirty") or Path(state.get("path", "")).resolve() != project_path:
        raise RuntimeError(f"Drift did not confirm the saved project: {state}")
    return {
        "project": str(project_path),
        "segments": len(placed_segments),
        "audio_tracks": sorted(placed_audio),
        "subtitle_cues": len(cues),
        "music_ducking_keyframes": ducking_keyframes,
        "revision": state.get("revision"),
    }
