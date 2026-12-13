"""OpenReel Desktop MCP bridge and non-destructive NLE rough-cut packager."""

from __future__ import annotations

import hashlib
import http.server
import json
import mimetypes
import os
import re
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable


SCHEMA_VERSION = 1
DEFAULT_ENDPOINT_REL = Path(".openreel") / "mcp-endpoint.json"

_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_ASS_LINE_RE = re.compile(
    r"^Dialogue:\s*[^,]*,\s*([^,]+),\s*([^,]+),[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$"
)

_TRANSITION_MAP = {
    "dissolve": "crossfade",
    "fade": "crossfade",
    "crossfade": "crossfade",
    "dip_black": "dipToBlack",
    "fadeblack": "dipToBlack",
    "fadewhite": "dipToWhite",
    "whip_left": "whipPan",
    "whip_right": "whipPan",
    "smoothleft": "whipPan",
    "smoothright": "whipPan",
    "zoom_in": "zoom",
    "slideleft": "slide",
    "slideright": "slide",
    "wipeleft": "wipe",
    "wiperight": "wipe",
}


def endpoint_file_path(explicit_path: Path | str | None = None) -> Path:
    """Return the OpenReel Desktop MCP endpoint file path matching OpenReel's convention."""
    if explicit_path:
        return Path(explicit_path).expanduser().resolve()
    override = os.environ.get("OPENREEL_MCP_ENDPOINT_FILE")
    if override and override.strip():
        return Path(override).expanduser().resolve()
    return (Path.home() / DEFAULT_ENDPOINT_REL).resolve()


def load_openreel_endpoint(explicit_path: Path | str | None = None) -> dict[str, Any]:
    """Read `{url, port, token}` from OpenReel Desktop's local MCP descriptor."""
    ep_file = endpoint_file_path(explicit_path)
    if not ep_file.is_file():
        raise FileNotFoundError(
            f"OpenReel Desktop MCP endpoint not found at {ep_file}. "
            "Launch OpenReel Desktop (ideally via scripts/launch_openreel.ps1) so Settings -> MCP is active."
        )
    raw = json.loads(ep_file.read_text(encoding="utf-8"))
    url = str(raw.get("url") or "").strip()
    token = str(raw.get("token") or "").strip()
    if not url or not token:
        raise ValueError(f"Invalid OpenReel MCP endpoint JSON at {ep_file}: missing url or token")
    return {"url": url, "port": int(raw.get("port") or 0), "token": token, "file": str(ep_file)}


def map_transition_type(videofy_type: str | None) -> str | None:
    """Map a Videofy transition identifier onto an OpenReel capability transition name."""
    if not videofy_type:
        return None
    norm = str(videofy_type).strip().casefold()
    return _TRANSITION_MAP.get(norm, "crossfade")


def _ass_time_to_seconds(ts: str) -> float:
    parts = ts.strip().split(":")
    if len(parts) != 3:
        return 0.0
    hours = int(parts[0])
    minutes = int(parts[1])
    seconds = float(parts[2])
    return max(0.0, hours * 3600.0 + minutes * 60.0 + seconds)


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def ass_to_srt_text(ass_text: str) -> str:
    """Convert Videofy kinetic word-highlighted `.ass` subtitles into deduplicated `.srt` cues."""
    merged: list[dict[str, Any]] = []
    for raw_line in ass_text.splitlines():
        match = _ASS_LINE_RE.match(raw_line.strip())
        if not match:
            continue
        start_s = _ass_time_to_seconds(match.group(1))
        end_s = _ass_time_to_seconds(match.group(2))
        if end_s <= start_s:
            continue
        plain = _ASS_TAG_RE.sub("", match.group(3))
        plain = plain.replace("\\N", " ").replace("\\n", " ")
        plain = " ".join(plain.split()).strip()
        if not plain:
            continue

        # Kinetic ASS repeats each 6-word clause once per word highlight; merge consecutive runs.
        if (
            merged
            and merged[-1]["text"] == plain
            and start_s <= merged[-1]["end"] + 0.35
        ):
            merged[-1]["end"] = max(merged[-1]["end"], end_s)
        else:
            merged.append({"start": start_s, "end": max(end_s, start_s + 0.12), "text": plain})

    blocks: list[str] = []
    for idx, cue in enumerate(merged, start=1):
        blocks.append(
            f"{idx}\n"
            f"{_format_srt_time(cue['start'])} --> {_format_srt_time(cue['end'])}\n"
            f"{cue['text']}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def write_srt_from_ass(ass_path: Path, srt_path: Path) -> Path | None:
    """Convert an `.ass` subtitle file into `.srt` on disk; returns None if empty."""
    if not ass_path.is_file():
        return None
    srt_text = ass_to_srt_text(ass_path.read_text(encoding="utf-8", errors="replace"))
    if not srt_text.strip():
        return None
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text(srt_text, encoding="utf-8")
    return srt_path


def _copy_if_file(source: Path | None, destination: Path, root: Path) -> str | None:
    if source is None or not source.is_file():
        return None
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination.relative_to(root).as_posix()


def stage_openreel_roughcut(
    destination: Path,
    *,
    project_name: str,
    aspect: str,
    resolution: str,
    fps: float,
    duration: float,
    segments: Iterable[Path],
    transitions: Iterable[Any],
    durations: Iterable[float] = (),
    shot_rows: Iterable[dict[str, Any]] = (),
    shot_tags: Iterable[tuple[Any, ...]] = (),
    title: str | None = None,
    subtitle: str | None = None,
    narration: Path | None = None,
    native_audio: Path | None = None,
    subtitles_ass: Path | None = None,
    music: Path | None = None,
    ambience: Path | None = None,
    sfx_cues: Path | None = None,
) -> Path:
    """Package clean conformed segments and decoupled audio stems for OpenReel Desktop."""
    root = Path(destination).resolve()
    root.mkdir(parents=True, exist_ok=True)

    seg_list = [Path(s) for s in segments]
    trans_list = list(transitions)
    dur_list = list(durations)
    rows_list = list(shot_rows)
    tags_list = list(shot_tags)

    has_per_seg_rows = len(rows_list) == len(seg_list)
    staged_segments: list[dict[str, Any]] = []
    seg_cursor = 0.0
    for idx, seg_path in enumerate(seg_list):
        rel = Path("media") / "segments" / f"shot_{idx:02d}{seg_path.suffix or '.mp4'}"
        copied_rel = _copy_if_file(seg_path, root / rel, root)
        if not copied_rel:
            continue
        row = rows_list[idx] if has_per_seg_rows else {}
        trans = trans_list[idx] if idx < len(trans_list) else None
        openreel_trans = None
        trans_dur = 0.0
        if isinstance(trans, dict) and trans.get("type"):
            openreel_trans = map_transition_type(str(trans.get("type")))
            trans_dur = float(trans.get("duration") or 0.4)
        seg_dur = float(dur_list[idx]) if idx < len(dur_list) else float(row.get("duration", 0.0))
        staged_segments.append(
            {
                "index": idx,
                "path": copied_rel,
                "timeline_start": round(seg_cursor, 3),
                "duration": round(seg_dur, 3),
                "caption": row.get("caption"),
                "place": row.get("place"),
                "shot_index": row.get("shot_index"),
                "sub_index": row.get("sub_index"),
                "layout": row.get("layout"),
                "source": row.get("source"),
                "transition": openreel_trans,
                "transition_duration": trans_dur,
            }
        )
        seg_cursor += seg_dur

    srt_out = root / "captions" / "subtitles.srt"
    srt_rel: str | None = None
    if subtitles_ass and Path(subtitles_ass).is_file():
        written = write_srt_from_ass(Path(subtitles_ass), srt_out)
        if written:
            srt_rel = written.relative_to(root).as_posix()

    assets = {
        "narration": _copy_if_file(narration, root / "audio" / "narration.wav", root),
        "native_audio": _copy_if_file(native_audio, root / "audio" / "native_audio.wav", root),
        "music": _copy_if_file(
            music,
            root / "audio" / f"music{music.suffix}" if music else root / "audio" / "music.wav",
            root,
        ),
        "ambience": _copy_if_file(
            ambience,
            root / "audio" / f"ambience{ambience.suffix}" if ambience else root / "audio" / "ambience.mp3",
            root,
        ),
        "sfx_cues": _copy_if_file(sfx_cues, root / "audio" / "sfx_cues.wav", root),
        "subtitles_srt": srt_rel,
        "subtitles_ass": _copy_if_file(subtitles_ass, root / "captions" / "kinetic_highlight.ass", root),
    }

    titles: list[dict[str, Any]] = []
    if title:
        intro_text = f"{title}\n{subtitle}" if subtitle else str(title)
        titles.append({"role": "intro", "text": intro_text, "startTime": 0.4, "duration": 3.8})
    cursor = 0.0
    for tag in tags_list:
        if len(tag) >= 2:
            dur_val = float(tag[0])
            place_val = str(tag[1] or "").strip()
            if place_val:
                titles.append(
                    {
                        "role": "location",
                        "text": place_val,
                        "startTime": round(cursor + 0.3, 3),
                        "duration": round(min(3.5, max(1.5, dur_val * 0.6)), 3),
                    }
                )
            cursor += dur_val

    w_str, h_str = str(resolution).lower().split("x")
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "project_name": project_name,
        "aspect": aspect,
        "width": int(w_str),
        "height": int(h_str),
        "fps": round(float(fps), 3),
        "duration_seconds": round(float(duration), 3),
        "segments": staged_segments,
        "assets": assets,
        "titles": titles,
    }
    manifest_path = root / "openreel_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


def _extract_mcp_text_and_json(rpc_response: dict[str, Any]) -> tuple[str, Any]:
    if "error" in rpc_response and rpc_response["error"]:
        err = rpc_response["error"]
        raise RuntimeError(f"OpenReel MCP RPC error {err.get('code')}: {err.get('message')}")
    result = rpc_response.get("result") or {}
    content = result.get("content") or []
    texts = [str(item.get("text") or "") for item in content if isinstance(item, dict) and item.get("type") == "text"]
    joined = "\n".join(texts).strip()
    if result.get("isError"):
        if "Refusing to fetch a private/loopback host" in joined:
            raise RuntimeError(
                f"{joined}\n"
                "OpenReel Desktop blocks 127.0.0.1 fetches by default. "
                "Launch OpenReel Desktop with OPENREEL_ALLOW_LOCAL_FETCH=1 (see scripts/launch_openreel.ps1)."
            )
        raise RuntimeError(f"OpenReel tool failed: {joined or json.dumps(result)}")

    parsed_data: Any = None
    marker = joined.rfind("\n\n")
    if marker != -1:
        tail = joined[marker + 2 :].strip()
        if tail.startswith("{") or tail.startswith("["):
            try:
                parsed_data = json.loads(tail)
            except json.JSONDecodeError:
                parsed_data = None
    return joined, parsed_data


class OpenReelMcpClient:
    """Minimal HTTP JSON-RPC 2.0 client talking directly to OpenReel Desktop's MCP endpoint."""

    def __init__(self, endpoint_url: str, token: str, *, timeout: float = 120.0):
        parsed = urllib.parse.urlparse(endpoint_url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(f"OpenReel MCP endpoint must use http or https scheme: {endpoint_url!r}")
        self.endpoint_url = endpoint_url
        self.token = token
        self.timeout = float(timeout)
        self._next_id = 1
        self._initialized = False

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}).encode("utf-8")
        req = urllib.request.Request(
            self.endpoint_url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # nosec B310
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"OpenReel MCP HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Cannot reach OpenReel Desktop MCP at {self.endpoint_url}: {exc.reason}"
            ) from exc
        return json.loads(raw) if raw else {}

    def initialize(self) -> dict[str, Any]:
        res = self._rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "clientInfo": {"name": "videofy", "version": "2.0"},
                "capabilities": {},
            },
        )
        self._initialized = True
        return res.get("result") or {}

    def list_tools(self) -> list[dict[str, Any]]:
        if not self._initialized:
            self.initialize()
        res = self._rpc("tools/list", {})
        return list((res.get("result") or {}).get("tools") or [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[str, Any]:
        if not self._initialized:
            self.initialize()
        res = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        return _extract_mcp_text_and_json(res)


class LocalAssetServer:
    """Ephemeral loopback HTTP server exposing strictly allowlisted rough-cut files."""

    def __init__(self, files: dict[str, Path]):
        self._routes: dict[str, Path] = {
            f"/{key.lstrip('/')}": path.resolve()
            for key, path in files.items()
            if path.is_file()
        }
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def __enter__(self) -> "LocalAssetServer":
        routes = self._routes

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parsed_path = urllib.parse.urlparse(self.path).path
                file_path = routes.get(parsed_path)
                if file_path is None or not file_path.is_file():
                    self.send_response(404)
                    self.end_headers()
                    return
                size = file_path.stat().st_size
                ctype, _ = mimetypes.guess_type(str(file_path))
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("Accept-Ranges", "none")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                with file_path.open("rb") as fh:
                    while chunk := fh.read(1024 * 512):
                        self.wfile.write(chunk)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def url_for(self, key: str) -> str:
        return f"http://127.0.0.1:{self.port}/{key.lstrip('/')}"

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def _asset_key(path: Path, prefix: str) -> str:
    digest = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}_{path.name}"


def push_rough_cut_to_openreel(
    manifest_path: Path,
    *,
    project_name: str | None = None,
    endpoint_file: Path | str | None = None,
    include_titles: bool = True,
    include_subtitles: bool = True,
) -> dict[str, Any]:
    """Import a staged Videofy rough cut into OpenReel Desktop over MCP."""
    manifest_path = Path(manifest_path).resolve()
    root = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    ep = load_openreel_endpoint(endpoint_file)
    client = OpenReelMcpClient(ep["url"], ep["token"])

    segments = list(manifest.get("segments") or [])
    assets = dict(manifest.get("assets") or {})
    titles = list(manifest.get("titles") or [])

    allowlist: dict[str, Path] = {}
    seg_keys: dict[int, str] = {}
    for seg in segments:
        src = (root / seg["path"]).resolve()
        if src.is_file():
            key = _asset_key(src, f"seg{int(seg['index']):02d}")
            allowlist[key] = src
            seg_keys[int(seg["index"])] = key

    audio_lanes = [
        ("narration", "Videofy Voiceover", 1.00),
        ("native_audio", "Camera Audio (J/L Cuts)", 0.72),
        ("music", "Music Score", 0.42),
        ("ambience", "Ambient Soundscape", 0.18),
        ("sfx_cues", "Transition SFX", 0.65),
    ]
    audio_keys: dict[str, tuple[str, Path]] = {}
    for field, _, _ in audio_lanes:
        rel = assets.get(field)
        if rel:
            src = (root / rel).resolve()
            if src.is_file():
                key = _asset_key(src, field)
                allowlist[key] = src
                audio_keys[field] = (key, src)

    with LocalAssetServer(allowlist) as asset_srv:
        target_name = project_name or str(manifest.get("project_name") or "Videofy Rough Cut")
        _, proj_data = client.call_tool(
            "create_project",
            {
                "name": target_name,
                "width": int(manifest.get("width") or 1920),
                "height": int(manifest.get("height") or 1080),
                "frameRate": round(float(manifest.get("fps") or 24.0), 3),
            },
        )
        project_id = (proj_data or {}).get("id") if isinstance(proj_data, dict) else None

        total_timeline_dur = float(manifest.get("duration_seconds") or 0.0)

        # Reuse default empty video track if create_project already spawned one, else add one
        _, tracks_data = client.call_tool("list_tracks", {})
        video_tracks = [t for t in (tracks_data or []) if t.get("type") == "video"]
        if not video_tracks:
            client.call_tool("add_track", {"trackType": "video"})
            _, tracks_data = client.call_tool("list_tracks", {})
            video_tracks = [t for t in (tracks_data or []) if t.get("type") == "video"]
        v1_track = next((t for t in reversed(video_tracks) if int(t.get("clipCount", 0)) == 0), video_tracks[0])
        v1_id = v1_track["id"]
        v1_idx = int(v1_track.get("index", 0))
        client.call_tool("rename_track", {"trackId": v1_id, "name": "Videofy Picture (V1)"})

        # Import & lay down conformed video segments sequentially
        cursor = 0.0
        v_clip_ids: list[str] = []
        transitions_applied = 0
        for seg_pos, seg in enumerate(segments):
            idx = int(seg["index"])
            key = seg_keys.get(idx)
            if not key:
                continue
            _, m_data = client.call_tool(
                "import_media_from_url",
                {"url": asset_srv.url_for(key), "name": (root / seg["path"]).name},
            )
            media_id = (m_data or {}).get("mediaId") if isinstance(m_data, dict) else None
            if not media_id:
                continue
            clip_dur = float(seg.get("duration") or (m_data or {}).get("durationSec") or 4.0)
            next_seg = segments[seg_pos + 1] if seg_pos + 1 < len(segments) else None
            next_overlap = (
                max(0.0, min(1.0, float(next_seg.get("transition_duration") or 0.0)))
                if next_seg and next_seg.get("transition")
                else 0.0
            )
            effective_dur = (
                clip_dur - next_overlap
                if next_overlap > 0.0 and (clip_dur - next_overlap) >= 0.8
                else clip_dur
            )
            start_at = round(cursor, 3)
            _, c_data = client.call_tool(
                "add_clip",
                {"trackId": v1_id, "mediaId": media_id, "startTime": start_at},
            )
            clip_id = (c_data or {}).get("clipId") or (c_data or {}).get("id") if isinstance(c_data, dict) else None
            if not clip_id:
                _, clips_now = client.call_tool("list_clips", {"trackIndex": v1_idx})
                if isinstance(clips_now, list) and clips_now:
                    clip_id = clips_now[-1]["id"]
            if clip_id:
                if effective_dur < clip_dur - 1e-3:
                    try:
                        client.call_tool(
                            "trim_clip",
                            {"clipId": clip_id, "inPoint": 0.0, "outPoint": round(effective_dur, 3)},
                        )
                    except RuntimeError:
                        effective_dur = clip_dur
                v_clip_ids.append(clip_id)
                if len(v_clip_ids) >= 2 and seg.get("transition"):
                    t_dur = max(0.2, min(1.0, float(seg.get("transition_duration") or 0.4)))
                    try:
                        client.call_tool(
                            "add_transition",
                            {
                                "clipAId": v_clip_ids[-2],
                                "clipBId": v_clip_ids[-1],
                                "transitionType": seg["transition"],
                                "duration": t_dur,
                            },
                        )
                        transitions_applied += 1
                    except RuntimeError:
                        pass
            cursor += effective_dur

        # Create decoupled audio tracks & import WAV stems
        audio_clips_added = 0
        for field, label, vol in audio_lanes:
            if field not in audio_keys:
                continue
            key, src = audio_keys[field]
            client.call_tool("add_track", {"trackType": "audio"})
            _, tracks_data = client.call_tool("list_tracks", {})
            audio_tracks = [t for t in (tracks_data or []) if t.get("type") == "audio"]
            track = audio_tracks[-1]
            track_id = track["id"]
            track_idx = int(track.get("index", len(tracks_data or []) - 1))
            client.call_tool("rename_track", {"trackId": track_id, "name": label})

            _, m_data = client.call_tool(
                "import_media_from_url",
                {"url": asset_srv.url_for(key), "name": src.name},
            )
            media_id = (m_data or {}).get("mediaId") if isinstance(m_data, dict) else None
            if not media_id:
                continue
            _, c_data = client.call_tool(
                "add_clip",
                {"trackId": track_id, "mediaId": media_id, "startTime": 0.0},
            )
            a_clip_id = (c_data or {}).get("clipId") or (c_data or {}).get("id") if isinstance(c_data, dict) else None
            if not a_clip_id:
                _, clips_now = client.call_tool("list_clips", {"trackIndex": track_idx})
                if isinstance(clips_now, list) and clips_now:
                    a_clip_id = clips_now[-1]["id"]
            if a_clip_id:
                media_dur = float((m_data or {}).get("durationSec") or 0.0) if isinstance(m_data, dict) else 0.0
                if total_timeline_dur > 0.5 and media_dur > total_timeline_dur + 0.1:
                    try:
                        client.call_tool(
                            "trim_clip",
                            {"clipId": a_clip_id, "inPoint": 0.0, "outPoint": round(total_timeline_dur, 3)},
                        )
                        client.call_tool(
                            "set_clip_fade",
                            {"clipId": a_clip_id, "fadeIn": 0.3, "fadeOut": 1.8},
                        )
                    except RuntimeError:
                        pass
                try:
                    client.call_tool("set_clip_volume", {"clipId": a_clip_id, "volume": float(vol)})
                except RuntimeError:
                    pass
                audio_clips_added += 1

        subtitles_imported = False
        if include_subtitles and assets.get("subtitles_srt"):
            srt_path = (root / assets["subtitles_srt"]).resolve()
            if srt_path.is_file():
                srt_content = srt_path.read_text(encoding="utf-8")
                if srt_content.strip():
                    client.call_tool("import_srt", {"srtContent": srt_content})
                    subtitles_imported = True

        titles_added = 0
        if include_titles:
            for item in titles:
                try:
                    client.call_tool(
                        "create_text_clip",
                        {
                            "clip": {
                                "text": item["text"],
                                "startTime": float(item["startTime"]),
                                "duration": float(item["duration"]),
                            }
                        },
                    )
                    titles_added += 1
                except RuntimeError:
                    pass

        try:
            client.call_tool("save_project", {})
        except RuntimeError:
            pass

    return {
        "project_id": project_id,
        "project_name": target_name,
        "endpoint": ep["url"],
        "video_clips": len(v_clip_ids),
        "audio_tracks": audio_clips_added,
        "transitions": transitions_applied,
        "subtitles_imported": subtitles_imported,
        "titles_added": titles_added,
        "manifest_file": str(manifest_path),
    }


def _find_manifest_for_project(cfg: dict[str, Any], project_path: Path) -> Path:
    out_raw = cfg.get("output_file") or cfg.get("output")
    candidates: list[Path] = []
    if out_raw:
        out_p = Path(out_raw)
        if not out_p.is_absolute():
            out_p = (project_path.parent / out_p).resolve()
        candidates.extend(
            [
                out_p.parent / f"{out_p.stem}_openreel" / "openreel_manifest.json",
                out_p.parent / f"{out_p.stem}.preview_openreel" / "openreel_manifest.json",
            ]
        )
    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        "No openreel_manifest.json found for this recipe. Render once with --openreel or --openreel-stage-only first."
    )


def _format_rel_source(src_path_str: str, footage_dir: Path | None) -> str:
    p = Path(src_path_str)
    if footage_dir:
        try:
            return p.resolve().relative_to(footage_dir.resolve()).as_posix()
        except ValueError:
            pass
    return p.as_posix()


def _apply_nle_trim_to_shot(
    target_dict: dict[str, Any],
    orig_src: dict[str, Any] | None,
    *,
    in_pt: float,
    out_pt: float,
    nle_speed: float,
    footage_dir: Path | None,
) -> None:
    if not orig_src:
        return
    base_speed = float(orig_src.get("speed", 1.0))
    o_start = float(orig_src.get("start", 0.0))
    o_end = float(orig_src.get("end", o_start + 4.0))
    new_st = round(o_start + in_pt * base_speed, 3)
    new_et = round(min(o_end, o_start + out_pt * base_speed), 3)
    if new_et <= new_st:
        new_et = round(new_st + max(0.3, (out_pt - in_pt) * base_speed), 3)
    target_dict["file"] = _format_rel_source(str(orig_src["path"]), footage_dir)
    target_dict["start"] = new_st
    target_dict["end"] = new_et
    if abs(nle_speed - 1.0) > 0.01:
        target_dict["speed"] = round(base_speed * nle_speed, 3)


def sync_openreel_to_project(
    project_path: Path | str,
    *,
    manifest_path: Path | str | None = None,
    endpoint_file: Path | str | None = None,
    output_yaml: Path | str | None = None,
    in_place: bool = False,
) -> dict[str, Any]:
    """Pull clip trims/ordering from live OpenReel Desktop back into a Videofy YAML recipe."""
    import copy
    import yaml

    proj_p = Path(project_path).resolve()
    cfg = yaml.safe_load(proj_p.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict):
        raise ValueError(f"Invalid YAML project recipe: {proj_p}")

    resolved_manifest = Path(manifest_path).resolve() if manifest_path else _find_manifest_for_project(cfg, proj_p)
    manifest = json.loads(resolved_manifest.read_text(encoding="utf-8"))

    seg_by_name: dict[str, dict[str, Any]] = {}
    for seg in manifest.get("segments") or []:
        seg_name = Path(str(seg.get("path") or "")).name
        if seg_name:
            seg_by_name[seg_name] = seg

    ep = load_openreel_endpoint(endpoint_file)
    client = OpenReelMcpClient(ep["url"], ep["token"])

    _, tracks_data = client.call_tool("list_tracks", {})
    video_tracks = [t for t in (tracks_data or []) if t.get("type") == "video"]
    if not video_tracks:
        raise RuntimeError("No video track found in active OpenReel Desktop project.")
    v_track = next(
        (t for t in video_tracks if str(t.get("name", "")).startswith("Videofy Picture")),
        max(video_tracks, key=lambda t: int(t.get("clipCount", 0))),
    )
    v_idx = int(v_track.get("index", 0))

    _, media_data = client.call_tool("list_media", {})
    media_name_by_id = {
        str(m["id"]): str(m.get("name") or "")
        for m in (media_data or [])
        if isinstance(m, dict) and "id" in m
    }

    _, clips_raw = client.call_tool("list_clips", {"trackIndex": v_idx, "limit": 500})
    clips_sorted = sorted(
        (c for c in (clips_raw or []) if isinstance(c, dict) and "id" in c),
        key=lambda c: float(c.get("startSec", 0.0)),
    )
    if not clips_sorted:
        raise RuntimeError(f"No clips found on OpenReel track '{v_track.get('name')}' (index {v_idx}).")

    raw_fdir = cfg.get("footage_dir") or cfg.get("footage")
    footage_dir = Path(raw_fdir) if raw_fdir else None
    if footage_dir and not footage_dir.is_absolute():
        footage_dir = (proj_p.parent / footage_dir).resolve()

    orig_shots = list(cfg.get("shots") or [])
    synced_entries: list[dict[str, Any]] = []
    skipped_unmapped = 0

    for clip_row in clips_sorted:
        clip_id = str(clip_row["id"])
        _, detail = client.call_tool("get_clip", {"clipId": clip_id})
        detail = detail if isinstance(detail, dict) else {}
        media_id = str(detail.get("mediaId") or clip_row.get("mediaId") or "")
        media_name = media_name_by_id.get(media_id, "")
        seg_meta = seg_by_name.get(media_name)
        if not seg_meta:
            skipped_unmapped += 1
            continue

        orig_src = seg_meta.get("source") if isinstance(seg_meta.get("source"), dict) else None
        shot_idx = seg_meta.get("shot_index")
        sub_idx = seg_meta.get("sub_index")
        in_pt = max(0.0, float(detail.get("inPoint", 0.0)))
        clip_dur_val = float(detail.get("duration") or clip_row.get("durationSec") or seg_meta.get("duration") or 0.0)
        out_pt = float(detail.get("outPoint") if detail.get("outPoint") is not None else (in_pt + clip_dur_val))
        if out_pt <= in_pt:
            out_pt = in_pt + max(0.2, clip_dur_val)
        nle_speed = float(detail.get("speed") or clip_row.get("speed") or 1.0)

        synced_entries.append(
            {
                "shot_index": shot_idx,
                "sub_index": sub_idx,
                "seg_meta": seg_meta,
                "orig_src": orig_src,
                "in_pt": in_pt,
                "out_pt": out_pt,
                "nle_speed": nle_speed,
            }
        )

    new_shots: list[dict[str, Any]] = []
    idx_cursor = 0
    while idx_cursor < len(synced_entries):
        cur = synced_entries[idx_cursor]
        s_idx = cur["shot_index"]
        orig_shot = copy.deepcopy(orig_shots[s_idx]) if (isinstance(s_idx, int) and 0 <= s_idx < len(orig_shots) and isinstance(orig_shots[s_idx], dict)) else {}

        # Preserve contiguous sub-clips belonging to the same multi-clip scene block
        if cur["sub_index"] is not None and isinstance(orig_shot.get("clips"), list):
            group: list[dict[str, Any]] = [cur]
            j = idx_cursor + 1
            while (
                j < len(synced_entries)
                and synced_entries[j]["shot_index"] == s_idx
                and synced_entries[j]["sub_index"] is not None
            ):
                group.append(synced_entries[j])
                j += 1
            new_clips: list[dict[str, Any]] = []
            orig_sub_list = orig_shot.get("clips") or []
            for g in group:
                sub_pos = int(g["sub_index"])
                base_sub = (
                    copy.deepcopy(orig_sub_list[sub_pos])
                    if 0 <= sub_pos < len(orig_sub_list) and isinstance(orig_sub_list[sub_pos], dict)
                    else {}
                )
                _apply_nle_trim_to_shot(
                    base_sub,
                    g["orig_src"],
                    in_pt=g["in_pt"],
                    out_pt=g["out_pt"],
                    nle_speed=g["nle_speed"],
                    footage_dir=footage_dir,
                )
                new_clips.append(base_sub)
            orig_shot["clips"] = new_clips
            new_shots.append(orig_shot)
            idx_cursor = j
            continue

        _apply_nle_trim_to_shot(
            orig_shot,
            cur["orig_src"],
            in_pt=cur["in_pt"],
            out_pt=cur["out_pt"],
            nle_speed=cur["nle_speed"],
            footage_dir=footage_dir,
        )
        if orig_shot:
            new_shots.append(orig_shot)
        idx_cursor += 1

    updated_cfg = copy.deepcopy(cfg)
    updated_cfg["shots"] = new_shots

    backup_file: Path | None = None
    if output_yaml:
        dest_yaml = Path(output_yaml).resolve()
    elif in_place:
        backup_file = proj_p.with_name(f"{proj_p.stem}.bak{proj_p.suffix}")
        shutil.copy2(proj_p, backup_file)
        dest_yaml = proj_p
    else:
        dest_yaml = proj_p.with_name(f"{proj_p.stem}.synced{proj_p.suffix}")

    dest_yaml.parent.mkdir(parents=True, exist_ok=True)
    dest_yaml.write_text(yaml.safe_dump(updated_cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")

    return {
        "project_yaml": str(dest_yaml),
        "backup_yaml": str(backup_file) if backup_file else None,
        "manifest_used": str(resolved_manifest),
        "synced_clips": len(synced_entries),
        "synced_shots": len(new_shots),
        "skipped_unmapped": skipped_unmapped,
    }
