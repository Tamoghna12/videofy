"""First-class OpenReel Desktop MCP studio bridge for Videofy Studio UI.

Provides:
- Executable discovery & 1-click launch with ``OPENREEL_ALLOW_LOCAL_FETCH=1``
- Live MCP state & multi-track timeline inspection
- Non-destructive dry-run sync diff comparing live OpenReel trims/reordering vs recipe YAML
- Fast push of an already-staged ``openreel_manifest.json`` rough-cut bundle
- Sync application into the live Storyboard, ``.synced.yaml``, or in-place (with ``.bak.yaml``)
"""

from __future__ import annotations

import copy
import json
import os
import platform
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import yaml

from ..app.runner import load_project_file, resolve_project_path
from ..integrations.openreel import (
    OpenReelMcpClient,
    _apply_nle_trim_to_shot,
    _find_manifest_for_project,
    load_openreel_endpoint,
    push_rough_cut_to_openreel,
    sync_openreel_to_project,
)


def locate_openreel_executable(explicit_path: str | Path | None = None) -> Path | None:
    """Locate the installed OpenReel Desktop binary on Windows, macOS, or Linux."""
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path).expanduser())

    system = platform.system()
    if system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA")
        prog_files = os.environ.get("ProgramFiles")
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "@openreeldesktop" / "OpenReel.exe")
            candidates.append(Path(local_app) / "Programs" / "OpenReel" / "OpenReel.exe")
        if prog_files:
            candidates.append(Path(prog_files) / "OpenReel" / "OpenReel.exe")
    elif system == "Darwin":
        candidates.append(Path("/Applications/OpenReel.app/Contents/MacOS/OpenReel"))
    else:
        candidates.extend(
            [
                Path.home() / ".local" / "bin" / "openreel",
                Path("/usr/local/bin/openreel"),
                Path("/usr/bin/openreel"),
            ]
        )

    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def launch_openreel_desktop(*, exe_path: str | Path | None = None) -> dict[str, Any]:
    """Launch OpenReel Desktop directly with ``OPENREEL_ALLOW_LOCAL_FETCH=1``."""
    exe = locate_openreel_executable(exe_path)
    if exe is None:
        raise FileNotFoundError(
            "OpenReel Desktop executable was not found in standard install paths. "
            "Install OpenReel Desktop or launch it manually with OPENREEL_ALLOW_LOCAL_FETCH=1."
        )

    env = os.environ.copy()
    env["OPENREEL_ALLOW_LOCAL_FETCH"] = "1"
    kwargs: dict[str, Any] = {"env": env}
    if platform.system() == "Windows":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen([str(exe)], **kwargs)
    return {
        "launched": True,
        "executable": str(exe),
        "pid": proc.pid,
        "hint": "Enable Settings -> MCP -> 'Trusted local - auto-allow' inside OpenReel Desktop if not already enabled.",
    }


def inspect_staged_manifest(project_path: Path | None) -> dict[str, Any]:
    """Inspect the staged ``*_openreel/openreel_manifest.json`` bundle for a project recipe."""
    if project_path is None or not project_path.is_file():
        return {"exists": False}
    try:
        cfg = load_project_file(project_path)
        manifest_path = _find_manifest_for_project(cfg, project_path)
    except Exception:
        return {"exists": False}

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"exists": True, "path": str(manifest_path), "error": str(exc)}

    segments = list(data.get("segments") or [])
    provenance_count = sum(
        1 for seg in segments if isinstance(seg, dict) and isinstance(seg.get("source"), dict) and seg.get("source", {}).get("path")
    )
    assets = dict(data.get("assets") or {})
    st = manifest_path.stat()
    return {
        "exists": True,
        "path": str(manifest_path),
        "project_name": data.get("project_name"),
        "width": data.get("width"),
        "height": data.get("height"),
        "fps": data.get("fps"),
        "duration_seconds": data.get("duration_seconds"),
        "segment_count": len(segments),
        "provenance_count": provenance_count,
        "has_full_provenance": len(segments) > 0 and provenance_count == len(segments),
        "stems": [k for k in ("voiceover", "music", "sfx", "native_audio") if assets.get(k)],
        "has_subtitles": bool(assets.get("subtitles_srt")),
        "mtime": st.st_mtime,
    }


def inspect_openreel_state(
    project_path: Path | None = None,
    *,
    endpoint_file: Path | str | None = None,
) -> dict[str, Any]:
    """Return live OpenReel Desktop MCP connection info, tracks, clips, and staged manifest status."""
    exe = locate_openreel_executable()
    staged = inspect_staged_manifest(project_path)
    seg_by_name: dict[str, dict[str, Any]] = {}
    if staged.get("exists") and staged.get("path"):
        try:
            mdata = json.loads(Path(staged["path"]).read_text(encoding="utf-8"))
            for seg in mdata.get("segments") or []:
                name = Path(str(seg.get("path") or "")).name
                if name:
                    seg_by_name[name] = seg
        except Exception:
            seg_by_name = {}

    base: dict[str, Any] = {
        "connected": False,
        "executable": str(exe) if exe else None,
        "staged_manifest": staged,
        "project": None,
        "tracks": [],
        "timeline_duration": 0.0,
        "error": None,
    }

    try:
        ep = load_openreel_endpoint(endpoint_file)
    except Exception as exc:
        base["error"] = str(exc)
        return base

    try:
        client = OpenReelMcpClient(ep["url"], ep["token"], timeout=5.0)
        client.initialize()
        _, proj = client.call_tool("get_project", {})
        _, tracks_raw = client.call_tool("list_tracks", {})
        _, media_raw = client.call_tool("list_media", {})
        media_by_id = {
            str(m["id"]): m
            for m in (media_raw or [])
            if isinstance(m, dict) and "id" in m
        }

        tracks_out: list[dict[str, Any]] = []
        max_end = 0.0
        for tr in (tracks_raw or []):
            if not isinstance(tr, dict):
                continue
            tr_idx = int(tr.get("index", 0))
            _, clips_raw = client.call_tool("list_clips", {"trackIndex": tr_idx, "limit": 250})
            clips_out: list[dict[str, Any]] = []
            for cl in sorted(
                (c for c in (clips_raw or []) if isinstance(c, dict)),
                key=lambda c: float(c.get("startSec", 0.0)),
            ):
                start_s = round(float(cl.get("startSec", 0.0)), 3)
                dur_s = round(float(cl.get("durationSec") or cl.get("duration") or 0.0), 3)
                end_s = round(float(cl.get("endSec") or (start_s + dur_s)), 3)
                max_end = max(max_end, end_s)
                mid = str(cl.get("mediaId") or "")
                m_info = media_by_id.get(mid, {})
                m_name = str(m_info.get("name") or cl.get("name") or mid or "clip")
                seg_meta = seg_by_name.get(m_name)
                src_info = seg_meta.get("source") if isinstance(seg_meta, dict) else None
                clips_out.append(
                    {
                        "id": str(cl.get("id") or ""),
                        "media_id": mid,
                        "media_name": m_name,
                        "start_sec": start_s,
                        "end_sec": end_s,
                        "duration_sec": dur_s,
                        "source_file": Path(src_info["path"]).name if isinstance(src_info, dict) and src_info.get("path") else None,
                        "shot_index": seg_meta.get("shot_index") if isinstance(seg_meta, dict) else None,
                        "sub_index": seg_meta.get("sub_index") if isinstance(seg_meta, dict) else None,
                        "caption": seg_meta.get("caption") if isinstance(seg_meta, dict) else None,
                        "place": seg_meta.get("place") if isinstance(seg_meta, dict) else None,
                    }
                )
            tracks_out.append(
                {
                    "index": tr_idx,
                    "name": str(tr.get("name") or f"Track {tr_idx}"),
                    "type": str(tr.get("type") or "video"),
                    "clip_count": len(clips_out),
                    "clips": clips_out,
                }
            )

        base["connected"] = True
        base["endpoint_url"] = ep["url"]
        base["project"] = proj if isinstance(proj, dict) else {"name": str(proj)}
        base["tracks"] = tracks_out
        base["timeline_duration"] = round(max_end, 3)
        return base
    except Exception as exc:
        base["error"] = str(exc)
        return base


def _flatten_recipe_clips(shots: list[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for s_idx, shot in enumerate(shots):
        if not isinstance(shot, dict):
            continue
        if isinstance(shot.get("clips"), list):
            for c_idx, sub in enumerate(shot["clips"]):
                if isinstance(sub, dict):
                    rows.append(
                        {
                            "key": (s_idx, c_idx),
                            "shot_index": s_idx,
                            "sub_index": c_idx,
                            "file": Path(str(sub.get("file") or "")).name,
                            "start": round(float(sub.get("start", 0.0)), 3) if sub.get("start") is not None else 0.0,
                            "end": round(float(sub.get("end", 0.0)), 3) if sub.get("end") is not None else 0.0,
                            "caption": shot.get("caption") or "",
                            "place": shot.get("place") or "",
                        }
                    )
        else:
            rows.append(
                {
                    "key": (s_idx, None),
                    "shot_index": s_idx,
                    "sub_index": None,
                    "file": Path(str(shot.get("file") or "")).name,
                    "start": round(float(shot.get("start", 0.0)), 3) if shot.get("start") is not None else 0.0,
                    "end": round(float(shot.get("end", 0.0)), 3) if shot.get("end") is not None else 0.0,
                    "caption": shot.get("caption") or "",
                    "place": shot.get("place") or "",
                }
            )
    return rows


def compute_openreel_sync_diff(
    project_path: Path,
    *,
    endpoint_file: Path | str | None = None,
) -> dict[str, Any]:
    """Non-destructive dry-run sync comparing live OpenReel Desktop clips against recipe shots."""
    proj_p = Path(project_path).resolve()
    cfg = load_project_file(proj_p)
    manifest_path = _find_manifest_for_project(cfg, proj_p)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    seg_by_name: dict[str, dict[str, Any]] = {}
    for seg in manifest.get("segments") or []:
        seg_name = Path(str(seg.get("path") or "")).name
        if seg_name:
            seg_by_name[seg_name] = seg

    ep = load_openreel_endpoint(endpoint_file)
    client = OpenReelMcpClient(ep["url"], ep["token"], timeout=15.0)
    client.initialize()

    _, tracks_data = client.call_tool("list_tracks", {})
    video_tracks = [t for t in (tracks_data or []) if isinstance(t, dict) and t.get("type") == "video"]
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
        raise RuntimeError(f"No clips found on OpenReel video track '{v_track.get('name')}'.")

    footage_dir = resolve_project_path(cfg.get("footage_dir") or cfg.get("footage"), proj_p.parent)
    orig_shots = list(cfg.get("shots") or [])
    orig_flat = _flatten_recipe_clips(orig_shots)
    orig_order = [r["key"] for r in orig_flat]
    orig_by_key = {r["key"]: r for r in orig_flat}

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
        in_pt = max(0.0, float(detail.get("inPoint", 0.0)))
        clip_dur_val = float(detail.get("duration") or clip_row.get("durationSec") or seg_meta.get("duration") or 0.0)
        out_pt = float(detail.get("outPoint") if detail.get("outPoint") is not None else (in_pt + clip_dur_val))
        if out_pt <= in_pt:
            out_pt = in_pt + max(0.2, clip_dur_val)
        nle_speed = float(detail.get("speed") or clip_row.get("speed") or 1.0)

        synced_entries.append(
            {
                "shot_index": seg_meta.get("shot_index"),
                "sub_index": seg_meta.get("sub_index"),
                "seg_meta": seg_meta,
                "orig_src": orig_src,
                "in_pt": in_pt,
                "out_pt": out_pt,
                "nle_speed": nle_speed,
            }
        )

    new_shots: list[dict[str, Any]] = []
    diff_rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, Any]] = set()
    new_pos = 0
    idx_cursor = 0

    def _record_diff(key: tuple[Any, Any], updated_entry: dict[str, Any], seg_meta: dict[str, Any]) -> None:
        nonlocal new_pos
        seen_keys.add(key)
        old = orig_by_key.get(key)
        old_pos = orig_order.index(key) if key in orig_order else -1
        old_start = old["start"] if old else 0.0
        old_end = old["end"] if old else 0.0
        new_start = round(float(updated_entry.get("start", 0.0)), 3)
        new_end = round(float(updated_entry.get("end", 0.0)), 3)
        trimmed = abs(new_start - old_start) >= 0.05 or abs(new_end - old_end) >= 0.05
        reordered = old_pos != -1 and old_pos != new_pos
        if trimmed and reordered:
            status = "trimmed+reordered"
        elif trimmed:
            status = "trimmed"
        elif reordered:
            status = "reordered"
        else:
            status = "unchanged"
        diff_rows.append(
            {
                "position": new_pos,
                "old_position": old_pos,
                "shot_index": key[0],
                "sub_index": key[1],
                "file": Path(str(updated_entry.get("file") or "")).name,
                "place": seg_meta.get("place") or (old["place"] if old else ""),
                "caption": seg_meta.get("caption") or (old["caption"] if old else ""),
                "old_start": old_start,
                "old_end": old_end,
                "new_start": new_start,
                "new_end": new_end,
                "delta_seconds": round((new_end - new_start) - (old_end - old_start), 3),
                "status": status,
            }
        )
        new_pos += 1

    while idx_cursor < len(synced_entries):
        cur = synced_entries[idx_cursor]
        s_idx = cur["shot_index"]
        orig_shot = (
            copy.deepcopy(orig_shots[s_idx])
            if (isinstance(s_idx, int) and 0 <= s_idx < len(orig_shots) and isinstance(orig_shots[s_idx], dict))
            else {}
        )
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
                _record_diff((s_idx, sub_pos), base_sub, g["seg_meta"])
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
            _record_diff((s_idx, None), orig_shot, cur["seg_meta"])
            new_shots.append(orig_shot)
        idx_cursor += 1

    removed_rows: list[dict[str, Any]] = []
    for old_row in orig_flat:
        if old_row["key"] not in seen_keys:
            removed_rows.append(
                {
                    "position": -1,
                    "old_position": orig_order.index(old_row["key"]),
                    "shot_index": old_row["shot_index"],
                    "sub_index": old_row["sub_index"],
                    "file": old_row["file"],
                    "place": old_row["place"],
                    "caption": old_row["caption"],
                    "old_start": old_row["start"],
                    "old_end": old_row["end"],
                    "new_start": None,
                    "new_end": None,
                    "delta_seconds": round(-(old_row["end"] - old_row["start"]), 3),
                    "status": "removed",
                }
            )

    all_rows = diff_rows + removed_rows
    summary = {
        "total_openreel_clips": len(synced_entries),
        "synced_shots": len(new_shots),
        "trimmed": sum(1 for r in diff_rows if "trimmed" in r["status"]),
        "reordered": sum(1 for r in diff_rows if "reordered" in r["status"]),
        "unchanged": sum(1 for r in diff_rows if r["status"] == "unchanged"),
        "removed": len(removed_rows),
        "skipped_unmapped": skipped_unmapped,
    }
    clean_cfg = {k: v for k, v in cfg.items() if not str(k).startswith("_")}
    synced_recipe = copy.deepcopy(clean_cfg)
    synced_recipe["shots"] = new_shots

    return {
        "manifest_used": str(manifest_path),
        "summary": summary,
        "rows": all_rows,
        "synced_recipe": synced_recipe,
        "synced_yaml": yaml.safe_dump(synced_recipe, sort_keys=False, allow_unicode=True),
    }


def push_staged_to_openreel(
    project_path: Path,
    *,
    project_name: str | None = None,
    endpoint_file: Path | str | None = None,
) -> dict[str, Any]:
    """Push an already-staged ``openreel_manifest.json`` bundle straight into OpenReel Desktop."""
    proj_p = Path(project_path).resolve()
    cfg = load_project_file(proj_p)
    manifest_path = _find_manifest_for_project(cfg, proj_p)
    return push_rough_cut_to_openreel(
        manifest_path,
        project_name=project_name,
        endpoint_file=endpoint_file,
    )


def apply_openreel_sync(
    project_path: Path,
    *,
    mode: str = "storyboard",
    endpoint_file: Path | str | None = None,
) -> dict[str, Any]:
    """Apply live OpenReel Desktop edits to the Storyboard, ``.synced.yaml``, or in-place YAML."""
    proj_p = Path(project_path).resolve()
    if mode == "storyboard":
        diff = compute_openreel_sync_diff(proj_p, endpoint_file=endpoint_file)
        return {
            "mode": "storyboard",
            "saved": False,
            "project_yaml": str(proj_p),
            "backup_yaml": None,
            "summary": diff["summary"],
            "recipe": diff["synced_recipe"],
            "raw_yaml": diff["synced_yaml"],
        }
    if mode == "synced_yaml":
        res = sync_openreel_to_project(proj_p, endpoint_file=endpoint_file, in_place=False)
        saved_path = Path(res["project_yaml"])
        raw = saved_path.read_text(encoding="utf-8")
        return {
            "mode": "synced_yaml",
            "saved": True,
            **res,
            "recipe": yaml.safe_load(raw),
            "raw_yaml": raw,
        }
    if mode == "in_place":
        res = sync_openreel_to_project(proj_p, endpoint_file=endpoint_file, in_place=True)
        saved_path = Path(res["project_yaml"])
        raw = saved_path.read_text(encoding="utf-8")
        return {
            "mode": "in_place",
            "saved": True,
            **res,
            "recipe": yaml.safe_load(raw),
            "raw_yaml": raw,
        }
    raise ValueError(f"Unsupported sync apply mode: {mode!r}")
