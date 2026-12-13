"""Media probing, cached thumbnail generation, and deliverable discovery for Videofy Studio UI."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess  # nosec B404
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from ..app.runner import preview_output_path, resolve_project_path
from ..core.footage_catalog import (
    CATALOG_VERSION,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    _catalog_cache_path,
    _is_ignored_catalog_path,
)


ALL_MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS


def get_or_create_thumbnail(
    media_path: Path,
    *,
    timestamp: float = 0.5,
    cache_dir: Path,
    width: int = 360,
) -> Path:
    """Return a cached JPEG thumbnail for an image or video clip at ``timestamp`` seconds."""
    src = Path(media_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Media file not found: {src}")

    stat = src.stat()
    ts = max(0.0, round(float(timestamp), 2))
    sig = f"{src}:{stat.st_size}:{stat.st_mtime_ns}:{ts}:{width}"
    digest = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]

    thumb_dir = Path(cache_dir).resolve() / "ui_thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    target = thumb_dir / f"{digest}.jpg"
    if target.is_file() and target.stat().st_size > 0:
        return target

    tmp = thumb_dir / f".{digest}.{uuid.uuid4().hex[:8]}.tmp.jpg"
    try:
        ext = src.suffix.casefold()
        if ext in IMAGE_EXTENSIONS:
            with Image.open(src) as im:
                fixed = ImageOps.exif_transpose(im).convert("RGB")
                fixed.thumbnail((width, width))
                fixed.save(tmp, format="JPEG", quality=84, optimize=True)
        elif ext in VIDEO_EXTENSIONS:
            def _extract_at(seek_sec: float) -> bool:
                cmd = [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{max(0.0, seek_sec):.3f}",
                    "-i",
                    str(src),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale={width}:-2",
                    "-q:v",
                    "4",
                    "-y",
                    str(tmp),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
                return proc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0

            if not _extract_at(ts) and ts > 0.0:
                _extract_at(0.0)
            if not tmp.is_file() or tmp.stat().st_size <= 0:
                raise RuntimeError(f"FFmpeg could not extract thumbnail from {src.name}")
        else:
            raise ValueError(f"Unsupported media extension for thumbnail: {ext}")

        os.replace(tmp, target)
        return target
    finally:
        tmp.unlink(missing_ok=True)


def list_footage_directory(
    footage_dir: Path,
    *,
    cache_dir: Path,
    limit: int = 250,
) -> dict[str, Any]:
    """List candidate clips/photos in ``footage_dir`` merged with any cached catalog metadata."""
    root = Path(footage_dir).resolve()
    if not root.is_dir():
        return {"footage_dir": str(root), "exists": False, "cataloged_count": 0, "items": []}

    cached_by_path: dict[str, dict[str, Any]] = {}
    cache_file = _catalog_cache_path(root, Path(cache_dir).resolve())
    if cache_file.is_file():
        try:
            doc = json.loads(cache_file.read_text(encoding="utf-8"))
            if doc.get("version") == CATALOG_VERSION:
                for row in doc.get("items", []):
                    p_str = row.get("path")
                    if p_str:
                        cached_by_path[str(Path(p_str).resolve()).casefold()] = row
        except (OSError, ValueError, TypeError):
            cached_by_path = {}

    files = sorted(
        (
            p
            for p in root.rglob("*")
            if p.is_file()
            and p.suffix.casefold() in ALL_MEDIA_EXTENSIONS
            and not _is_ignored_catalog_path(p, root, cache_dir=cache_dir)
        ),
        key=lambda p: p.name.casefold(),
    )

    items: list[dict[str, Any]] = []
    cataloged_count = 0
    for fpath in files[:limit]:
        resolved = fpath.resolve()
        try:
            rel = resolved.relative_to(root).as_posix()
        except ValueError:
            rel = resolved.name
        cached = cached_by_path.get(str(resolved).casefold())
        is_video = resolved.suffix.casefold() in VIDEO_EXTENSIONS
        size_mb = round(resolved.stat().st_size / (1024 * 1024), 2)
        if cached:
            cataloged_count += 1
            items.append(
                {
                    "name": resolved.name,
                    "rel_path": rel,
                    "path": str(resolved),
                    "media_type": cached.get("media_type", "video" if is_video else "image"),
                    "size_mb": size_mb,
                    "width": int(cached.get("width", 0)),
                    "height": int(cached.get("height", 0)),
                    "duration_seconds": float(cached.get("duration_seconds", 0.0)),
                    "selection_score": float(cached.get("selection_score", 0.0)),
                    "technical_score": float(cached.get("technical_score", 0.0)),
                    "relevance_score": float(cached.get("relevance_score", 0.0)),
                    "recommended_start": float(cached.get("recommended_start", 0.0)),
                    "recommended_end": float(cached.get("recommended_end", 0.0)),
                    "notes": list(cached.get("notes") or []),
                    "cataloged": True,
                }
            )
        else:
            items.append(
                {
                    "name": resolved.name,
                    "rel_path": rel,
                    "path": str(resolved),
                    "media_type": "video" if is_video else "image",
                    "size_mb": size_mb,
                    "width": 0,
                    "height": 0,
                    "duration_seconds": 0.0,
                    "selection_score": None,
                    "technical_score": None,
                    "relevance_score": None,
                    "recommended_start": 0.0,
                    "recommended_end": 5.0 if is_video else 4.0,
                    "notes": [],
                    "cataloged": False,
                }
            )

    items.sort(
        key=lambda row: (
            0 if row["cataloged"] else 1,
            -(row["selection_score"] or 0.0),
            row["name"].casefold(),
        )
    )
    return {
        "footage_dir": str(root),
        "exists": True,
        "total_files": len(files),
        "cataloged_count": cataloged_count,
        "items": items,
    }


def list_project_deliverables(cfg: dict[str, Any]) -> dict[str, Any]:
    """Discover existing preview, final master, visual QC, audio QC, and OpenReel bundle files."""
    base_dir = Path(cfg["_project_dir"]) if cfg.get("_project_dir") else None
    out_raw = cfg.get("output_file") or cfg.get("output")
    qc_raw = cfg.get("qc_file") or cfg.get("qc_sheet") or cfg.get("qc")

    final_path = resolve_project_path(out_raw, base_dir) if out_raw else None
    preview_path = (
        resolve_project_path(cfg["preview_output_file"], base_dir)
        if cfg.get("preview_output_file")
        else (preview_output_path(final_path) if final_path else None)
    )
    qc_path = resolve_project_path(qc_raw, base_dir) if qc_raw else None

    audio_qc_final = final_path.with_name(f"audio_qc_{final_path.stem}.png") if final_path else None
    audio_qc_preview = preview_path.with_name(f"audio_qc_{preview_path.stem}.png") if preview_path else None
    manifest_final = (
        final_path.parent / f"{final_path.stem}_openreel" / "openreel_manifest.json"
        if final_path
        else None
    )
    manifest_preview = (
        preview_path.parent / f"{preview_path.stem}_openreel" / "openreel_manifest.json"
        if preview_path
        else None
    )

    def _file_meta(p: Path | None) -> dict[str, Any] | None:
        if p is None or not p.is_file():
            return None
        st = p.stat()
        return {
            "path": str(p.resolve()),
            "name": p.name,
            "size_mb": round(st.st_size / (1024 * 1024), 2),
            "mtime": st.st_mtime,
        }

    return {
        "final_video": _file_meta(final_path),
        "preview_video": _file_meta(preview_path),
        "qc_sheet": _file_meta(qc_path),
        "audio_qc_sheet": _file_meta(audio_qc_final) or _file_meta(audio_qc_preview),
        "openreel_manifest": _file_meta(manifest_final) or _file_meta(manifest_preview),
    }
