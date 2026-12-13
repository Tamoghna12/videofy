"""Hyperframes motion-graphics overlay hook for Videofy.

Workflow:
  1. ``export_hyperframes_cues`` writes ``hyperframes_cues.json`` describing every
     timed 9:16 (or 16:9) motion-graphic card/diagram/callout cue in a recipe.
  2. Either the Hyperframes skill/agent or the optional local ``hyperframes`` CLI
     renders transparent alpha overlays (``.mov`` ProRes 4444, ``.webm`` VP9+alpha,
     ``.png``, or ``.apng``) into ``hyperframes.overlays_dir``.
  3. ``talking_head_reel`` calls ``discover_hyperframes_overlays`` and composites
     ready overlays with alpha blending on top of the timeline, gracefully falling
     back to built-in FFmpeg callouts for any cue whose overlay is not yet rendered.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any, Mapping, Sequence

HYPERFRAMES_SCHEMA_VERSION = 1
HYPERFRAMES_OVERLAY_EXTENSIONS = (".mov", ".webm", ".png", ".apng", ".mp4")
STILL_OVERLAY_EXTENSIONS = frozenset({".png", ".webp"})


from ..config import get_config


def _resolve_rel_path(value: str | Path | None, base_dir: Path | None) -> Path | None:
    if not value:
        return None
    candidate = Path(str(value)).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    ws_root = get_config().workspace_root
    first_part = candidate.parts[0].casefold() if candidate.parts else ""
    if first_part in {"projects", "raw_footage", "edit", "assets"}:
        return (ws_root / candidate).resolve()
    if base_dir is not None and (base_dir / candidate).exists():
        return (base_dir / candidate).resolve()
    if (ws_root / candidate).exists():
        return (ws_root / candidate).resolve()
    if base_dir is not None:
        return (base_dir / candidate).resolve()
    return (ws_root / candidate).resolve()


def normalize_hyperframes_config(
    raw: Any,
    *,
    base_dir: Path | None = None,
    output_file: Path | None = None,
    footage_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Normalize recipe ``hyperframes`` settings with project-relative defaults."""
    if raw is None or raw is False:
        return None
    if raw is True:
        cfg: dict[str, Any] = {}
    elif isinstance(raw, Mapping):
        if raw.get("enabled") is False:
            return None
        cfg = dict(raw)
    else:
        raise ValueError("hyperframes configuration must be a boolean or mapping")

    anchor_dir = (
        footage_dir
        if footage_dir is not None
        else (output_file.parent if output_file is not None else (base_dir or Path.cwd()))
    )

    cues_file = (
        _resolve_rel_path(cfg.get("cues_file"), base_dir)
        if cfg.get("cues_file")
        else (anchor_dir / "hyperframes_cues.json").resolve()
    )
    overlays_dir = (
        _resolve_rel_path(cfg.get("overlays_dir"), base_dir)
        if cfg.get("overlays_dir")
        else (anchor_dir / "hyperframes_overlays").resolve()
    )

    fade_duration = float(cfg.get("fade_duration", 0.15))
    if fade_duration < 0.0:
        raise ValueError("hyperframes.fade_duration must be >= 0")

    raw_cues = cfg.get("cues")
    cues: list[dict[str, Any]] = []
    if raw_cues is not None:
        if not isinstance(raw_cues, list):
            raise ValueError("hyperframes.cues must be a list")
        for idx, item in enumerate(raw_cues):
            if not isinstance(item, Mapping):
                raise ValueError(f"hyperframes.cues[{idx}] must be a mapping")
            cue_id = str(item.get("id") or f"cue_{idx + 1:02d}").strip()
            start = float(item.get("start", item.get("at", 0.0)))
            duration = float(item.get("duration", 3.0))
            end = float(item.get("end", start + duration))
            if start < 0.0 or end <= start:
                raise ValueError(f"hyperframes.cues[{idx}] requires start >= 0 and end > start")
            normalized_cue = dict(item)
            normalized_cue.update(
                {
                    "id": cue_id,
                    "kind": str(item.get("kind", "callout_card")).strip(),
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "duration": round(end - start, 3),
                    "title": str(item.get("title", "")).strip(),
                    "subtitle": str(item.get("subtitle", "")).strip(),
                    "items": list(item.get("items") or []),
                    "stagger": float(item.get("stagger", 0.55)),
                    "x": item.get("x", 0),
                    "y": item.get("y", 0),
                    "sfx": item.get("sfx"),
                    "file": item.get("file"),
                    "theme": dict(item.get("theme") or {}) if isinstance(item.get("theme"), Mapping) else {},
                }
            )
            cues.append(normalized_cue)

    return {
        "enabled": True,
        "cues_file": cues_file,
        "overlays_dir": overlays_dir,
        "fade_duration": round(fade_duration, 3),
        "fallback_to_builtin": bool(cfg.get("fallback_to_builtin", True)),
        "auto_render": bool(cfg.get("auto_render", False)),
        "cli_command": str(cfg["cli_command"]).strip() if cfg.get("cli_command") else None,
        "cues": cues,
    }


def export_hyperframes_cues(
    cfg: Mapping[str, Any],
    *,
    cues_file: Path | str | None = None,
    overlays_dir: Path | str | None = None,
    timeline_duration: float | None = None,
    width: int = 1080,
    height: int = 1920,
    fps: int = 24,
) -> dict[str, Any]:
    """Export a schema-versioned ``hyperframes_cues.json`` handoff file for motion-graphics rendering."""
    base_dir = Path(cfg["_project_dir"]) if cfg.get("_project_dir") else None
    footage_dir = Path(cfg["footage_dir"]) if cfg.get("footage_dir") else None
    if footage_dir and not footage_dir.is_absolute() and base_dir:
        footage_dir = (base_dir / footage_dir).resolve()

    hf_cfg = normalize_hyperframes_config(
        cfg.get("hyperframes") if cfg.get("hyperframes") is not None else True,
        base_dir=base_dir,
        footage_dir=footage_dir,
    )
    assert hf_cfg is not None

    target_cues_file = Path(cues_file).resolve() if cues_file else Path(hf_cfg["cues_file"]).resolve()
    target_overlays_dir = Path(overlays_dir).resolve() if overlays_dir else Path(hf_cfg["overlays_dir"]).resolve()
    target_cues_file.parent.mkdir(parents=True, exist_ok=True)
    target_overlays_dir.mkdir(parents=True, exist_ok=True)

    cues_payload: list[dict[str, Any]] = []
    for cue in hf_cfg["cues"]:
        cues_payload.append(
            {
                "id": cue["id"],
                "kind": cue["kind"],
                "start": cue["start"],
                "end": cue["end"],
                "duration": cue["duration"],
                "title": cue["title"],
                "subtitle": cue["subtitle"],
                "items": cue["items"],
                "theme": cue["theme"],
                "width": int(width),
                "height": int(height),
                "fps": int(fps),
                "expected_output": str((target_overlays_dir / f"{cue['id']}.mov").resolve()),
                "accepted_extensions": list(HYPERFRAMES_OVERLAY_EXTENSIONS),
            }
        )

    payload = {
        "schema_version": HYPERFRAMES_SCHEMA_VERSION,
        "project_name": str(cfg.get("name") or "Talking-Head Reel"),
        "aspect": str(cfg.get("aspect") or "9:16"),
        "width": int(width),
        "height": int(height),
        "fps": int(fps),
        "timeline_duration": round(float(timeline_duration), 3) if timeline_duration is not None else None,
        "overlays_dir": str(target_overlays_dir),
        "cues": cues_payload,
    }
    target_cues_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {
        "cues_file": target_cues_file,
        "overlays_dir": target_overlays_dir,
        "cue_count": len(cues_payload),
        "payload": payload,
    }


def _find_overlay_asset(overlays_dir: Path, cue_id: str, explicit_file: str | None = None) -> Path | None:
    if explicit_file:
        cand = Path(explicit_file)
        if not cand.is_absolute():
            cand = (overlays_dir / cand).resolve()
        if cand.is_file():
            return cand

    if not overlays_dir.is_dir():
        return None

    for ext in HYPERFRAMES_OVERLAY_EXTENSIONS:
        direct = overlays_dir / f"{cue_id}{ext}"
        if direct.is_file():
            return direct.resolve()

    lowered = cue_id.casefold()
    for p in sorted(overlays_dir.iterdir(), key=lambda x: x.name.casefold()):
        if p.is_file() and p.suffix.lower() in HYPERFRAMES_OVERLAY_EXTENSIONS and p.stem.casefold() == lowered:
            return p.resolve()

    return None


def discover_hyperframes_overlays(
    overlays_dir: Path | str,
    cues: Sequence[Mapping[str, Any]] | None = None,
    *,
    fade_duration: float = 0.15,
) -> list[dict[str, Any]]:
    """Discover rendered Hyperframes overlay files matching recipe cues or ``hyperframes_manifest.json``."""
    root = Path(overlays_dir)
    if not root.is_dir():
        return []

    manifest_entries: dict[str, dict[str, Any]] = {}
    manifest_path = root / "hyperframes_manifest.json"
    if manifest_path.is_file():
        try:
            raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            items = raw_manifest.get("overlays") if isinstance(raw_manifest, dict) else raw_manifest
            if isinstance(items, list):
                for entry in items:
                    if isinstance(entry, dict) and entry.get("id"):
                        manifest_entries[str(entry["id"])] = entry
        except (OSError, json.JSONDecodeError):
            pass

    discovered: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for cue in cues or []:
        cue_id = str(cue.get("id") or "").strip()
        if not cue_id:
            continue
        m_entry = manifest_entries.get(cue_id, {})
        explicit = m_entry.get("file") or cue.get("file")
        asset = _find_overlay_asset(root, cue_id, explicit_file=str(explicit) if explicit else None)
        if asset is None:
            continue
        start = float(cue.get("start", m_entry.get("start", 0.0)))
        end = float(cue.get("end", start + float(cue.get("duration", m_entry.get("duration", 3.0)))))
        if end <= start:
            continue
        discovered.append(
            {
                "id": cue_id,
                "path": asset,
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(end - start, 3),
                "x": cue.get("x", m_entry.get("x", 0)),
                "y": cue.get("y", m_entry.get("y", 0)),
                "fade_duration": float(cue.get("fade_duration", fade_duration)),
                "is_still": asset.suffix.lower() in STILL_OVERLAY_EXTENSIONS,
                "sfx": cue.get("sfx") or m_entry.get("sfx") or "pop_bubble_ui.mp3",
            }
        )
        seen_ids.add(cue_id)

    # Also include any manifest-only entries not already covered by recipe cues
    for cue_id, m_entry in manifest_entries.items():
        if cue_id in seen_ids:
            continue
        asset = _find_overlay_asset(root, cue_id, explicit_file=str(m_entry.get("file") or ""))
        if asset is None:
            continue
        start = float(m_entry.get("start", 0.0))
        end = float(m_entry.get("end", start + float(m_entry.get("duration", 3.0))))
        if end <= start:
            continue
        discovered.append(
            {
                "id": cue_id,
                "path": asset,
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(end - start, 3),
                "x": m_entry.get("x", 0),
                "y": m_entry.get("y", 0),
                "fade_duration": float(m_entry.get("fade_duration", fade_duration)),
                "is_still": asset.suffix.lower() in STILL_OVERLAY_EXTENSIONS,
                "sfx": m_entry.get("sfx") or "pop_bubble_ui.mp3",
            }
        )

    discovered.sort(key=lambda item: item["start"])
    return discovered


def locate_hyperframes_cli(custom_command: str | None = None) -> list[str] | None:
    """Locate an installed Hyperframes CLI command if available on PATH."""
    if custom_command:
        parts = shlex.split(custom_command)
        if parts and (shutil.which(parts[0]) or Path(parts[0]).is_file()):
            return parts
        return None
    for binary in ("hyperframes", "hyperframes.cmd", "hyperframes.exe"):
        found = shutil.which(binary)
        if found:
            return [found]
    return None


def render_hyperframes_overlays(
    cues_file: Path | str,
    overlays_dir: Path | str,
    *,
    cli_command: str | None = None,
    timeout_s: int = 300,
) -> dict[str, Any]:
    """Optionally invoke a local Hyperframes CLI to render cues into ``overlays_dir``."""
    cmd_prefix = locate_hyperframes_cli(cli_command)
    cues_path = Path(cues_file).resolve()
    out_dir = Path(overlays_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if not cmd_prefix:
        return {
            "status": "cli_unavailable",
            "cues_file": str(cues_path),
            "overlays_dir": str(out_dir),
            "detail": (
                "No local `hyperframes` CLI detected on PATH. "
                "Render cues with the Hyperframes skill into overlays_dir or use built-in callout fallbacks."
            ),
        }

    cmd = [*cmd_prefix, "render", "--cues", str(cues_path), "--out", str(out_dir)]
    proc = subprocess.run(  # nosec B603
        cmd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    return {
        "status": "ok" if proc.returncode == 0 else "error",
        "returncode": proc.returncode,
        "command": cmd,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
        "overlays_dir": str(out_dir),
    }
