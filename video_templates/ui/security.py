"""Security primitives for the local Videofy Studio UI server.

Enforces:
- Per-session cryptographic CSRF token (`X-Videofy-Token`) on all mutating HTTP requests
- Loopback Origin / Host verification to block cross-site/DNS-rebinding calls from external tabs
- Canonical path containment for project recipe read/write and media/asset streaming
"""

from __future__ import annotations

import hmac
import secrets
import urllib.parse
from pathlib import Path
from typing import Iterable

from fastapi import HTTPException, Request

from ..config import VideofyConfig


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
RECIPE_EXTENSIONS = frozenset({".yaml", ".yml", ".json"})
STREAMABLE_EXTENSIONS = frozenset(
    {
        ".mp4",
        ".mov",
        ".mkv",
        ".avi",
        ".webm",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".mp3",
        ".wav",
        ".ogg",
        ".aac",
        ".m4a",
        ".flac",
        ".srt",
        ".ass",
    }
)


class SessionSecurity:
    """Holds per-launch CSRF token and allowed filesystem roots."""

    def __init__(
        self,
        config: VideofyConfig,
        *,
        token: str | None = None,
        extra_recipe_paths: Iterable[Path] = (),
        allow_remote_host: bool = False,
    ) -> None:
        self.config = config
        self.token = token or secrets.token_urlsafe(32)
        self.allow_remote_host = bool(allow_remote_host)
        self.extra_recipe_paths: set[Path] = {Path(p).expanduser().resolve() for p in extra_recipe_paths}

    def register_recipe_path(self, path: Path) -> None:
        self.extra_recipe_paths.add(path.expanduser().resolve())

    def verify_mutation_request(self, request: Request) -> None:
        """Validate session CSRF token and loopback origin for mutating endpoints."""
        header_tok = request.headers.get("X-Videofy-Token", "")
        if not header_tok or not hmac.compare_digest(header_tok, self.token):
            raise HTTPException(status_code=403, detail="Missing or invalid X-Videofy-Token header.")

        if not self.allow_remote_host:
            origin = request.headers.get("Origin")
            if origin:
                parsed = urllib.parse.urlparse(origin)
                if parsed.hostname not in LOOPBACK_HOSTS:
                    raise HTTPException(status_code=403, detail=f"Origin not allowed: {origin}")

            host_hdr = request.headers.get("Host", "")
            if host_hdr:
                host_only = host_hdr.split(":", 1)[0].strip("[]").lower()
                if host_only not in LOOPBACK_HOSTS:
                    raise HTTPException(status_code=403, detail=f"Host header not allowed: {host_hdr}")

    def _is_within(self, candidate: Path, root: Path) -> bool:
        try:
            cand = candidate.resolve()
            base = root.resolve()
            return cand == base or base in cand.parents
        except OSError:
            return False

    def resolve_recipe_path(self, raw_path: str | Path, *, must_exist: bool = True) -> Path:
        """Resolve a recipe path and guarantee it stays within permitted recipe roots."""
        if not raw_path or not str(raw_path).strip():
            raise HTTPException(status_code=400, detail="Recipe path is required.")
        raw = Path(str(raw_path)).expanduser()
        if raw.is_absolute():
            resolved = raw.resolve()
        else:
            cand_proj = (self.config.projects_dir / raw).resolve()
            cand_ws = (self.config.workspace_root / raw).resolve()
            resolved = cand_proj if (cand_proj.exists() or not cand_ws.exists()) else cand_ws

        if resolved.suffix.lower() not in RECIPE_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"Unsupported recipe extension: {resolved.suffix}")

        allowed_roots = [self.config.projects_dir, self.config.workspace_root / "projects"]
        allowed = any(self._is_within(resolved, root) for root in allowed_roots) or (
            resolved in self.extra_recipe_paths
        )
        if not allowed:
            raise HTTPException(
                status_code=403,
                detail=f"Recipe path is outside allowed projects directory: {resolved}",
            )
        if must_exist and not resolved.is_file():
            raise HTTPException(status_code=404, detail=f"Recipe file not found: {resolved}")
        return resolved

    def resolve_media_path(
        self,
        raw_path: str | Path,
        *,
        allowed_dirs: Iterable[Path] = (),
        allowed_files: Iterable[Path] = (),
    ) -> Path:
        """Resolve a streamable media/asset file strictly inside allowed directories or files."""
        if not raw_path or not str(raw_path).strip():
            raise HTTPException(status_code=400, detail="Media path is required.")
        resolved = Path(str(raw_path)).expanduser().resolve()
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail=f"Media file not found: {resolved}")
        if resolved.suffix.lower() not in STREAMABLE_EXTENSIONS:
            raise HTTPException(status_code=403, detail=f"File type not permitted for media streaming: {resolved.suffix}")

        base_dirs = [
            self.config.assets_dir,
            self.config.cache_dir,
            self.config.output_dir,
            *[Path(d) for d in allowed_dirs if d],
        ]
        exact_files = {Path(f).expanduser().resolve() for f in allowed_files if f}
        if resolved in exact_files or any(self._is_within(resolved, root) for root in base_dirs):
            return resolved
        raise HTTPException(status_code=403, detail=f"Media path outside authorized studio roots: {resolved}")
