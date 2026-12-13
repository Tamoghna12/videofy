"""Project recipe and workspace config scaffolding for reusable Videofy workflows."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from ..config import get_config


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    return slug or "untitled_project"


def _discover_starter_shots(footage_path: Path, max_shots: int = 4) -> list[dict[str, Any]]:
    """Inspect ``footage_path`` for media files and build starter shot entries."""
    if not footage_path.is_dir():
        return []
    candidates = sorted(
        (p for p in footage_path.iterdir() if p.is_file() and p.suffix.lower() in MEDIA_EXTENSIONS),
        key=lambda p: p.name.casefold(),
    )
    if not candidates:
        return []

    shots: list[dict[str, Any]] = []
    for idx, media in enumerate(candidates[:max_shots]):
        is_image = media.suffix.lower() in IMAGE_EXTENSIONS
        shot: dict[str, Any] = {
            "file": media.name,
            "caption": f"SCENE {idx + 1:02d}",
        }
        if is_image:
            shot["duration"] = 4.0
        else:
            shot["start"] = 0.0
            shot["end"] = 5.0
        shots.append(shot)
    return shots


def scaffold_project_recipe(
    *,
    name: str,
    footage_dir: str | Path,
    output_file: str | Path | None = None,
    preset: str = "cinematic_landscape",
    aspect: str | None = None,
    grade: str = "clean_landscape",
    title: str | None = None,
    subtitle: str = "A Personal Visual Story",
    handle: str | None = None,
    music: str | None = None,
    sfx: str | None = None,
    target_duration: int = 60,
    include_shots: bool = True,
    max_shots: int = 4,
) -> dict[str, Any]:
    """Build a clean, portable ``recipe_version: 2`` project dictionary."""
    cfg = get_config()
    resolved_aspect = aspect or ("16:9" if preset == "cinematic_landscape" else "9:16")
    slug = _slugify(name)
    footage_str = Path(footage_dir).as_posix()
    out_path = (
        Path(output_file)
        if output_file is not None
        else (cfg.output_dir / f"{slug}.mp4")
    )
    qc_path = out_path.with_name(f"qc_sheet_{out_path.stem}.png")
    resolved_handle = handle if handle is not None else cfg.default_handle
    clean_title = (title or name).strip().upper()
    outro_sub = f"Follow the journey • {resolved_handle}" if resolved_handle else "Thanks for watching"

    recipe: dict[str, Any] = {
        "recipe_version": 2,
        "name": name,
        "description": f"Declarative Videofy recipe for {name}.",
        "preset": preset,
        "aspect": resolved_aspect,
        "black_bars": resolved_aspect == "16:9",
        "editorial": {
            "audience": {
                "primary": "Travel and visual storytelling viewers",
                "awareness": "cold",
            },
            "content_pillar": "reflective_local_travel",
            "viewer_promise": f"Experience the atmosphere, pacing, and story of {name}.",
            "hook": {
                "primary": f"Stepping into {name} with fresh eyes and no rushed itinerary.",
                "alternatives": [
                    f"What {name} feels like when you slow down and notice the details.",
                    f"Why an unhurried walk through {name} reveals more than any guidebook.",
                ],
            },
            "payoff": f"Leaving {name} with a calmer perspective worth remembering.",
            "viewer_value": {
                "type": "emotional_insight",
                "takeaway": f"Slowing down turns {name} from a checklist stop into a lasting memory.",
            },
            "target_duration_seconds": int(target_duration),
        },
        "footage_dir": footage_str,
        "output_file": out_path.as_posix(),
        "qc_file": qc_path.as_posix(),
        "grade": grade,
        "lut": None,
        "native_audio": True,
        "max_duration": float(target_duration),
        "title": clean_title,
        "subtitle": subtitle,
        "outro_title": clean_title,
        "outro_subtitle": outro_sub,
    }
    if resolved_handle:
        recipe["handle"] = resolved_handle
    if cfg.default_voice_sample:
        recipe["voice_sample"] = cfg.default_voice_sample

    if music:
        recipe["music"] = music
        license_doc = cfg.audio_dir / "AUDIO_LICENSES.md"
        evidence_path = (
            "assets/audio/AUDIO_LICENSES.md"
            if license_doc.is_file()
            else "LOCAL_OR_LICENSED_MUSIC_EVIDENCE"
        )
        recipe["music_rights"] = {
            "asset": music,
            "license_type": "cc0",
            "commercial_use": True,
            "evidence": evidence_path,
        }
    if sfx:
        recipe["sfx"] = sfx

    if include_shots:
        starter_shots = _discover_starter_shots(Path(footage_dir), max_shots=max_shots)
        if starter_shots:
            recipe["shots"] = starter_shots

    return recipe


def write_project_recipe(
    target_path: Path | str,
    recipe: dict[str, Any],
    *,
    overwrite: bool = False,
) -> Path:
    """Serialize a scaffolded recipe dictionary cleanly to YAML."""
    dst = Path(target_path).expanduser().resolve()
    if dst.exists() and not overwrite:
        raise FileExistsError(f"Recipe already exists: {dst} (pass overwrite=True / --force to replace)")
    dst.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Generated by Videofy (`videofy init`).\n"
        "# Validate before rendering: videofy validate <this-file>\n\n"
    )
    body = yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True)
    dst.write_text(header + body, encoding="utf-8", newline="\n")
    return dst


def init_workspace_config(
    target_path: Path | str = "videofy.toml",
    *,
    handle: str = "",
    assets_dir: str | None = None,
    cache_dir: str | None = None,
    output_dir: str | None = None,
    projects_dir: str | None = None,
    voice_sample: str | None = None,
    accel: str = "auto",
    cavalry_url: str = "http://127.0.0.1:8787",
    overwrite: bool = False,
) -> Path:
    """Create a starter ``videofy.toml`` configuration file for a workspace or user."""
    dst = Path(target_path).expanduser().resolve()
    if dst.exists() and not overwrite:
        raise FileExistsError(f"Config file already exists: {dst} (pass overwrite=True / --force to replace)")
    dst.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "# Videofy workspace configuration (copy to videofy.toml or ~/.config/videofy/config.toml)",
        "# Environment variables (VIDEOFY_HANDLE, VIDEOFY_ASSETS_DIR, VIDEOFY_CACHE_DIR, etc.) take precedence.",
        "",
        "[creator]",
        f'handle = "{handle}"',
    ]
    if voice_sample:
        lines.append(f'voice_sample = "{voice_sample}"')
    else:
        lines.append('# voice_sample = "conversational"')

    lines.extend([
        "",
        "[paths]",
        f'assets_dir = "{assets_dir}"' if assets_dir else '# assets_dir = "assets"',
        f'cache_dir = "{cache_dir}"' if cache_dir else '# cache_dir = ".videofy_cache"',
        f'output_dir = "{output_dir}"' if output_dir else '# output_dir = "edit"',
        f'projects_dir = "{projects_dir}"' if projects_dir else '# projects_dir = "projects"',
        "",
        "[render]",
        f'accel = "{accel}"',
        "",
        "[integrations]",
        f'cavalry_url = "{cavalry_url}"',
        '# openreel_endpoint = "~/.openreel/mcp-endpoint.json"',
        "",
    ])
    dst.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return dst
