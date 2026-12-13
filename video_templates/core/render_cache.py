"""Content-addressed segment cache used for targeted regeneration."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping


CACHE_VERSION = 1


def source_signature(path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    stat = resolved.stat()
    return {
        "path": str(resolved),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def segment_cache_key(kind: str, source: Path, settings: Mapping[str, Any]) -> str:
    payload = {
        "cache_version": CACHE_VERSION,
        "kind": kind,
        "source": source_signature(source),
        "settings": dict(settings),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def voiceover_cache_key(
    phrase: str,
    reference_audio: Path | None,
    *,
    speed: float = 0.92,
    tts_backend: str = "auto",
    custom_pronunciations: Mapping[str, Any] | None = None,
) -> str:
    ref_sig = (
        source_signature(Path(reference_audio))
        if reference_audio and Path(reference_audio).is_file()
        else {"path": str(reference_audio or "")}
    )
    payload = {
        "cache_version": CACHE_VERSION,
        "kind": "voiceover-phrase",
        "phrase": phrase.strip(),
        "reference_audio": ref_sig,
        "speed": round(float(speed), 4),
        "tts_backend": str(tts_backend or "auto"),
        "custom_pronunciations": dict(custom_pronunciations or {}),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def preview_encoder_args() -> list[str]:
    return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p"]


class VoiceoverCache:
    """Persist synthesized voiceover phrase WAVs and Whisper word timings across renders."""

    def __init__(self, root: Path | str | None, *, enabled: bool = True):
        self.enabled = bool(enabled and root)
        self.root = Path(root).resolve() if root else None
        self.hits = 0
        self.misses = 0

    def _paths(self, key: str) -> tuple[Path, Path]:
        if self.root is None:
            raise RuntimeError("Voiceover cache has no root")
        folder = self.root / "voiceover" / key[:2]
        return folder / f"{key}.wav", folder / f"{key}.json"

    @staticmethod
    def _valid_wav(path: Path) -> bool:
        return path.is_file() and path.stat().st_size > 1024

    def get(self, key: str, destination_wav: Path) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        cached_wav, cached_meta = self._paths(key)
        if not (self._valid_wav(cached_wav) and cached_meta.is_file()):
            return None
        try:
            metadata = json.loads(cached_meta.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict) or "duration" not in metadata or "words" not in metadata:
                return None
            destination_wav.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cached_wav, destination_wav)
            self.hits += 1
            entry = dict(metadata)
            entry["wav_file"] = str(destination_wav)
            return entry
        except (OSError, ValueError, TypeError):
            return None

    def put(self, key: str, source_wav: Path, metadata: Mapping[str, Any]) -> None:
        if not self.enabled:
            self.misses += 1
            return
        source_wav = Path(source_wav)
        if not self._valid_wav(source_wav):
            raise RuntimeError(f"Voiceover renderer produced an invalid WAV: {source_wav}")
        cached_wav, cached_meta = self._paths(key)
        cached_wav.parent.mkdir(parents=True, exist_ok=True)
        tmp_wav = cached_wav.with_name(f".{cached_wav.stem}.{uuid.uuid4().hex}.partial.wav")
        tmp_meta = cached_meta.with_name(f".{cached_meta.stem}.{uuid.uuid4().hex}.partial.json")
        try:
            shutil.copy2(source_wav, tmp_wav)
            serializable = {
                k: v for k, v in metadata.items() if k in {"text", "raw_text", "duration", "words"}
            }
            tmp_meta.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp_wav, cached_wav)
            os.replace(tmp_meta, cached_meta)
            self.misses += 1
        finally:
            tmp_wav.unlink(missing_ok=True)
            tmp_meta.unlink(missing_ok=True)

    def stats(self) -> dict[str, int | bool | str | None]:
        return {
            "enabled": self.enabled,
            "root": str(self.root) if self.root else None,
            "hits": self.hits,
            "misses": self.misses,
        }


def _safe_replace(src: Path, dst: Path, retries: int = 20, delay: float = 0.25) -> None:
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay)


def _safe_unlink(path: Path, retries: int = 10, delay: float = 0.2) -> None:
    for attempt in range(retries):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == retries - 1:
                break
            time.sleep(delay)


class SegmentCache:
    """Reuse conformed segments when their source and render settings are unchanged."""

    def __init__(self, root: Path | str | None, *, enabled: bool = True):
        self.enabled = bool(enabled and root)
        self.root = Path(root).resolve() if root else None
        self.hits = 0
        self.misses = 0

    def _entry(self, key: str) -> Path:
        if self.root is None:
            raise RuntimeError("Segment cache has no root")
        return self.root / "segments" / key[:2] / f"{key}.mp4"

    @staticmethod
    def _valid(path: Path) -> bool:
        return path.is_file() and path.stat().st_size > 1024

    def materialize(self, key: str, destination: Path, renderer: Callable[[Path], Any]) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not self.enabled:
            renderer(destination)
            self.misses += 1
            return destination

        cached = self._entry(key)
        if self._valid(cached):
            shutil.copy2(cached, destination)
            self.hits += 1
            return destination

        cached.parent.mkdir(parents=True, exist_ok=True)
        temporary = cached.with_name(f".{cached.stem}.{uuid.uuid4().hex}.partial.mp4")
        try:
            renderer(temporary)
            if not self._valid(temporary):
                raise RuntimeError(f"Segment renderer produced an invalid cache entry: {temporary}")
            _safe_replace(temporary, cached)
            shutil.copy2(cached, destination)
            self.misses += 1
            return destination
        finally:
            _safe_unlink(temporary)

    def stats(self) -> dict[str, int | bool | str | None]:
        return {
            "enabled": self.enabled,
            "root": str(self.root) if self.root else None,
            "hits": self.hits,
            "misses": self.misses,
        }


def inspect_cache(cache_dir: Path | str) -> dict[str, Any]:
    """Summarize file counts and byte sizes across Videofy's cache subdirectories."""
    root = Path(cache_dir).resolve()
    buckets = ("segments", "voiceover", "catalogs")
    summary: dict[str, Any] = {
        "root": str(root),
        "exists": root.is_dir(),
        "total_files": 0,
        "total_bytes": 0,
        "partial_files": 0,
        "buckets": {},
    }
    if not root.is_dir():
        return summary

    for bucket in buckets:
        b_dir = root / bucket
        b_files = 0
        b_bytes = 0
        if b_dir.is_dir():
            for item in b_dir.rglob("*"):
                if item.is_file():
                    size = item.stat().st_size
                    b_files += 1
                    b_bytes += size
                    if ".partial." in item.name.casefold() or item.name.startswith("."):
                        summary["partial_files"] += 1
        summary["buckets"][bucket] = {"files": b_files, "bytes": b_bytes}
        summary["total_files"] += b_files
        summary["total_bytes"] += b_bytes

    other_files = 0
    other_bytes = 0
    for item in root.rglob("*"):
        if item.is_file():
            try:
                rel = item.relative_to(root)
                top = rel.parts[0] if rel.parts else ""
            except ValueError:
                top = ""
            if top not in buckets:
                size = item.stat().st_size
                other_files += 1
                other_bytes += size
                if ".partial." in item.name.casefold() or item.name.startswith("."):
                    summary["partial_files"] += 1
    if other_files:
        summary["buckets"]["other"] = {"files": other_files, "bytes": other_bytes}
        summary["total_files"] += other_files
        summary["total_bytes"] += other_bytes

    return summary


def prune_cache(
    cache_dir: Path | str,
    *,
    max_gb: float = 4.0,
    remove_partials: bool = True,
) -> dict[str, Any]:
    """Enforce a disk quota on `.videofy_cache` using LRU eviction (oldest access/mtime first)."""
    root = Path(cache_dir).resolve()
    if not root.is_dir():
        return {"removed_files": 0, "freed_bytes": 0, "remaining_bytes": 0, "remaining_files": 0}

    removed_files = 0
    freed_bytes = 0

    if remove_partials:
        for item in list(root.rglob("*")):
            if item.is_file() and (".partial." in item.name.casefold() or item.name.startswith(".")):
                try:
                    sz = item.stat().st_size
                    item.unlink(missing_ok=True)
                    removed_files += 1
                    freed_bytes += sz
                except OSError:
                    pass

    max_bytes = max(0, int(float(max_gb) * (1024 ** 3)))
    entries: list[tuple[float, int, Path]] = []
    total_bytes = 0
    for item in root.rglob("*"):
        if item.is_file():
            try:
                st = item.stat()
                total_bytes += st.st_size
                # Keep voiceover WAV+JSON grouped or evict segments/other caches fairly by LRU
                entries.append((max(st.st_atime, st.st_mtime), st.st_size, item))
            except OSError:
                pass

    if total_bytes > max_bytes:
        entries.sort(key=lambda row: row[0])
        for _, sz, path in entries:
            if total_bytes <= max_bytes:
                break
            try:
                path.unlink(missing_ok=True)
                total_bytes -= sz
                removed_files += 1
                freed_bytes += sz
                # Remove companion metadata JSON if pruning a cached voiceover WAV
                if path.suffix.casefold() == ".wav":
                    comp = path.with_suffix(".json")
                    if comp.is_file():
                        csz = comp.stat().st_size
                        comp.unlink(missing_ok=True)
                        total_bytes -= csz
                        removed_files += 1
                        freed_bytes += csz
            except OSError:
                pass

    # Clean empty directories bottom-up
    for sub in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            if not any(sub.iterdir()):
                sub.rmdir()
        except OSError:
            pass

    after = inspect_cache(root)
    return {
        "removed_files": removed_files,
        "freed_bytes": freed_bytes,
        "remaining_bytes": after["total_bytes"],
        "remaining_files": after["total_files"],
    }


def sweep_stale_partials(directory: Path | str, *, max_age_hours: float = 6.0) -> dict[str, int]:
    """Remove orphaned `.partial.mp4` staging files and `_tmp_*.partial` dirs older than `max_age_hours`."""
    target = Path(directory)
    if not target.is_dir():
        return {"removed_files": 0, "removed_dirs": 0, "freed_bytes": 0}

    cutoff = time.time() - max(0.0, float(max_age_hours)) * 3600.0
    removed_files = 0
    removed_dirs = 0
    freed_bytes = 0

    for item in list(target.iterdir()):
        try:
            st = item.stat()
            if max_age_hours > 0 and st.st_mtime > cutoff:
                continue
            name_low = item.name.casefold()
            if item.is_file() and name_low.startswith(".") and ".partial" in name_low:
                sz = st.st_size
                item.unlink(missing_ok=True)
                removed_files += 1
                freed_bytes += sz
            elif item.is_dir() and (name_low.startswith("_tmp_.") and ".partial" in name_low):
                dir_sz = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                shutil.rmtree(item, ignore_errors=True)
                if not item.exists():
                    removed_dirs += 1
                    freed_bytes += dir_sz
        except OSError:
            pass

    return {"removed_files": removed_files, "removed_dirs": removed_dirs, "freed_bytes": freed_bytes}
