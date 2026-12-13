"""Centralized runtime configuration and portable path resolution for Videofy.

Resolution order (highest priority first):
1. Explicit keyword overrides passed to ``load_config()``
2. ``VIDEOFY_*`` environment variables
3. Nearest ``videofy.toml`` (walking up from ``cwd``), then ``<workspace_root>/videofy.toml``,
   then ``~/.config/videofy/config.toml``
4. Portable defaults (auto-detecting repository assets when running from a source checkout,
   or user-scoped paths when installed as a reusable package)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


PACKAGE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_ROOT.parent


def _parse_minimal_toml(text: str) -> dict[str, Any]:
    """Minimal safe TOML subset parser used only when stdlib ``tomllib`` is absent."""
    data: dict[str, Any] = {}
    current: dict[str, Any] = data
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            target = data
            for part in section.split("."):
                part = part.strip()
                target = target.setdefault(part, {})
            current = target
            continue
        if "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        val_str = raw_val.strip()
        if (val_str.startswith('"') and val_str.endswith('"')) or (
            val_str.startswith("'") and val_str.endswith("'")
        ):
            value: Any = val_str[1:-1]
        elif val_str.lower() in {"true", "false"}:
            value = val_str.lower() == "true"
        else:
            try:
                value = int(val_str)
            except ValueError:
                try:
                    value = float(val_str)
                except ValueError:
                    value = val_str
        current[key] = value
    return data


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = path.read_bytes()
    if tomllib is not None:
        loaded = tomllib.loads(raw.decode("utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    return _parse_minimal_toml(raw.decode("utf-8"))


def _detect_default_workspace_root(cwd: Path) -> Path:
    """Return the source checkout root when ``assets/`` lives beside the package, else ``cwd``."""
    if (REPO_ROOT / "assets").is_dir():
        return REPO_ROOT
    return cwd


def discover_config_file(
    *,
    cwd: Path | None = None,
    workspace_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path | None:
    """Locate the highest-priority ``videofy.toml`` configuration file, if present."""
    environ = env if env is not None else os.environ
    explicit = environ.get("VIDEOFY_CONFIG")
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        return candidate if candidate.is_file() else None

    start = (cwd or Path.cwd()).resolve()
    for folder in (start, *start.parents):
        cand = folder / "videofy.toml"
        if cand.is_file():
            return cand

    if workspace_root is not None:
        ws_cand = workspace_root.resolve() / "videofy.toml"
        if ws_cand.is_file():
            return ws_cand

    user_cand = Path.home() / ".config" / "videofy" / "config.toml"
    if user_cand.is_file():
        return user_cand

    return None


def _resolve_dir(raw: str | Path | None, *, base: Path, default: Path) -> Path:
    if not raw:
        return default.resolve()
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p.resolve()
    return (base / p).resolve()


@dataclass(frozen=True)
class VideofyConfig:
    """Resolved runtime paths and creator defaults for a Videofy session."""

    workspace_root: Path
    assets_dir: Path
    cache_dir: Path
    output_dir: Path
    projects_dir: Path
    default_handle: str = ""
    default_voice_sample: str | None = None
    default_accel: str = "auto"
    cavalry_url: str = "http://127.0.0.1:8787"
    openreel_endpoint: Path | None = None
    config_file: Path | None = None

    @property
    def luts_dir(self) -> Path:
        return self.assets_dir / "luts"

    @property
    def audio_dir(self) -> Path:
        return self.assets_dir / "audio"

    @property
    def sfx_dir(self) -> Path:
        return self.audio_dir / "sfx"

    @property
    def bgm_dir(self) -> Path:
        return self.audio_dir / "bg_music"

    @property
    def voice_dir(self) -> Path:
        return self.audio_dir / "voice"

    @property
    def pronunciations_file(self) -> Path:
        return self.voice_dir / "pronunciations.json"

    @property
    def templates_dir(self) -> Path:
        return self.projects_dir / "templates"

    def as_dict(self) -> dict[str, Any]:
        return {
            "workspace_root": str(self.workspace_root),
            "assets_dir": str(self.assets_dir),
            "cache_dir": str(self.cache_dir),
            "output_dir": str(self.output_dir),
            "projects_dir": str(self.projects_dir),
            "default_handle": self.default_handle,
            "default_voice_sample": self.default_voice_sample,
            "default_accel": self.default_accel,
            "cavalry_url": self.cavalry_url,
            "openreel_endpoint": str(self.openreel_endpoint) if self.openreel_endpoint else None,
            "config_file": str(self.config_file) if self.config_file else None,
        }


def load_config(
    *,
    cwd: Path | str | None = None,
    config_path: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> VideofyConfig:
    """Load and resolve Videofy configuration from overrides, env vars, and TOML."""
    environ = env if env is not None else os.environ
    work_cwd = Path(cwd).resolve() if cwd is not None else Path.cwd().resolve()
    ov = dict(overrides or {})

    default_ws = _detect_default_workspace_root(work_cwd)
    cfg_file = (
        Path(config_path).expanduser().resolve()
        if config_path is not None
        else discover_config_file(cwd=work_cwd, workspace_root=default_ws, env=environ)
    )
    toml_data = _read_toml(cfg_file) if (cfg_file and cfg_file.is_file()) else {}
    cfg_base = cfg_file.parent if (cfg_file and cfg_file.is_file()) else default_ws

    paths_sec = toml_data.get("paths") if isinstance(toml_data.get("paths"), dict) else {}
    creator_sec = toml_data.get("creator") if isinstance(toml_data.get("creator"), dict) else {}
    render_sec = toml_data.get("render") if isinstance(toml_data.get("render"), dict) else {}
    integrations_sec = (
        toml_data.get("integrations") if isinstance(toml_data.get("integrations"), dict) else {}
    )

    def _pick_dir(
        ov_val: str | Path | None,
        env_val: str | None,
        toml_val: str | Path | None,
        *,
        default: Path,
        ws_base: Path,
    ) -> Path:
        if ov_val:
            return _resolve_dir(ov_val, base=ws_base, default=default)
        if env_val:
            return _resolve_dir(env_val, base=ws_base, default=default)
        if toml_val:
            return _resolve_dir(toml_val, base=cfg_base, default=default)
        return default.resolve()

    workspace_root = _pick_dir(
        ov.get("workspace_root"),
        environ.get("VIDEOFY_HOME"),
        paths_sec.get("workspace_root"),
        default=default_ws,
        ws_base=work_cwd,
    )

    default_assets = (
        workspace_root / "assets"
        if (workspace_root / "assets").is_dir() or not (REPO_ROOT / "assets").is_dir()
        else REPO_ROOT / "assets"
    )
    assets_dir = _pick_dir(
        ov.get("assets_dir"),
        environ.get("VIDEOFY_ASSETS_DIR"),
        paths_sec.get("assets_dir"),
        default=default_assets,
        ws_base=workspace_root,
    )

    default_cache = (
        workspace_root / ".videofy_cache"
        if (workspace_root == REPO_ROOT or (workspace_root / ".videofy_cache").exists())
        else Path.home() / ".cache" / "videofy"
    )
    cache_dir = _pick_dir(
        ov.get("cache_dir"),
        environ.get("VIDEOFY_CACHE_DIR"),
        paths_sec.get("cache_dir"),
        default=default_cache,
        ws_base=workspace_root,
    )

    output_dir = _pick_dir(
        ov.get("output_dir"),
        environ.get("VIDEOFY_OUTPUT_DIR"),
        paths_sec.get("output_dir"),
        default=workspace_root / "edit",
        ws_base=workspace_root,
    )

    projects_dir = _pick_dir(
        ov.get("projects_dir"),
        environ.get("VIDEOFY_PROJECTS_DIR"),
        paths_sec.get("projects_dir"),
        default=workspace_root / "projects",
        ws_base=workspace_root,
    )

    handle = (
        ov.get("default_handle")
        if ov.get("default_handle") is not None
        else environ.get("VIDEOFY_HANDLE")
        if environ.get("VIDEOFY_HANDLE") is not None
        else creator_sec.get("handle", "")
    )
    voice_sample = (
        ov.get("default_voice_sample")
        or environ.get("VIDEOFY_VOICE_SAMPLE")
        or creator_sec.get("voice_sample")
        or None
    )
    accel = str(
        ov.get("default_accel")
        or environ.get("VIDEOFY_ACCEL")
        or render_sec.get("accel")
        or "auto"
    )
    cavalry_url = str(
        ov.get("cavalry_url")
        or environ.get("VIDEOFY_CAVALRY_URL")
        or integrations_sec.get("cavalry_url")
        or "http://127.0.0.1:8787"
    )
    openreel_raw = (
        ov.get("openreel_endpoint")
        or environ.get("VIDEOFY_OPENREEL_ENDPOINT")
        or integrations_sec.get("openreel_endpoint")
    )
    openreel_endpoint = Path(openreel_raw).expanduser().resolve() if openreel_raw else None

    return VideofyConfig(
        workspace_root=workspace_root,
        assets_dir=assets_dir,
        cache_dir=cache_dir,
        output_dir=output_dir,
        projects_dir=projects_dir,
        default_handle=str(handle or ""),
        default_voice_sample=str(voice_sample) if voice_sample else None,
        default_accel=accel,
        cavalry_url=cavalry_url,
        openreel_endpoint=openreel_endpoint,
        config_file=cfg_file if (cfg_file and cfg_file.is_file()) else None,
    )


def get_config() -> VideofyConfig:
    """Return the active Videofy configuration."""
    return load_config()


def get_workspace_root() -> Path:
    """Return the resolved Videofy workspace root."""
    return get_config().workspace_root


def get_default_handle(fallback: str = "") -> str:
    """Return the configured creator handle (or neutral fallback if unconfigured)."""
    handle = get_config().default_handle.strip()
    return handle if handle else fallback
