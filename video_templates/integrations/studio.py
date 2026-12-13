"""Unified studio preflight checks across Intel Arc QSV, FFmpeg HDR, TTS, Cavalry, and OpenReel MCP."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..config import REPO_ROOT
from .openreel import OpenReelMcpClient, load_openreel_endpoint


WORKSPACE_ROOT = REPO_ROOT


def _probe_cavalry(url: str = "http://127.0.0.1:8787") -> dict[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return {
            "status": "error",
            "url": url,
            "detail": f"Unsupported URL scheme: {parsed.scheme!r}",
        }
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:  # nosec B310
            return {"status": "ready", "url": url, "detail": f"HTTP {resp.status}"}
    except urllib.error.HTTPError as exc:
        return {"status": "ready", "url": url, "detail": f"listening (HTTP {exc.code})"}
    except Exception as exc:
        return {
            "status": "offline",
            "url": url,
            "detail": str(getattr(exc, "reason", exc)),
            "hint": "Optional unless using --cavalry-trigger: open Cavalry Desktop and start its WebServer listener.",
        }


def _probe_openreel(endpoint_file: Path | str | None = None) -> dict[str, Any]:
    try:
        ep = load_openreel_endpoint(endpoint_file)
    except Exception as exc:
        return {
            "status": "offline",
            "detail": str(exc),
            "hint": "Run .\\scripts\\launch_openreel.ps1 and enable Settings -> MCP -> Trusted local - auto-allow.",
        }
    try:
        client = OpenReelMcpClient(ep["url"], ep["token"], timeout=3.0)
        _, state = client.call_tool("get_editor_state", {})
        proj = (state or {}).get("project") if isinstance(state, dict) else {}
        settings = (proj or {}).get("settings") or {}
        proj_desc = (
            f"{proj.get('name')} ({settings.get('width')}x{settings.get('height')}@{settings.get('fps')})"
            if isinstance(proj, dict) and proj.get("name")
            else "connected"
        )
        return {
            "status": "ready",
            "url": ep["url"],
            "detail": f"active project: {proj_desc}",
        }
    except Exception as exc:
        return {
            "status": "offline",
            "url": ep["url"],
            "detail": str(exc),
            "hint": "Run .\\scripts\\launch_openreel.ps1 to restart OpenReel Desktop cleanly.",
        }


def _probe_ffmpeg_and_qsv() -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        flt = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        has_hdr = flt.returncode == 0 and "zscale" in flt.stdout and "tonemap" in flt.stdout
        ff_res = {
            "status": "ready" if flt.returncode == 0 else "error",
            "detail": "ffmpeg ok | HDR zscale+tonemap ready" if has_hdr else "ffmpeg ok | HDR filters missing",
        }
    except Exception as exc:
        ff_res = {"status": "error", "detail": str(exc)}

    qsv_detail = "software libx264 fallback"
    qsv_status = "warn"
    try:
        qsv_run = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x128:rate=24",
                "-frames:v", "2", "-pix_fmt", "nv12", "-c:v", "h264_qsv", "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        has_qsv = qsv_run.returncode == 0
    except Exception:
        has_qsv = False

    xpu_name = None
    try:
        import torch

        if hasattr(torch, "xpu") and torch.xpu.is_available():
            xpu_name = torch.xpu.get_device_name(0)
    except Exception:
        pass

    if has_qsv and xpu_name:
        qsv_status = "ready"
        qsv_detail = f"h264_qsv + Intel XPU ({xpu_name})"
    elif has_qsv:
        qsv_status = "ready"
        qsv_detail = "h264_qsv encoder ready (CPU PyTorch)"
    elif xpu_name:
        qsv_detail = f"XPU ({xpu_name}) without h264_qsv"

    return ff_res, {"status": qsv_status, "detail": qsv_detail}


def _probe_tts_and_whisper(workspace_root: Path) -> dict[str, Any]:
    voice_dir = workspace_root / "assets" / "audio" / "voice"
    samples = sorted(p.name for p in voice_dir.glob("*.wav")) if voice_dir.is_dir() else []
    has_qwen = importlib.util.find_spec("qwen_tts") is not None
    has_whisper = importlib.util.find_spec("faster_whisper") is not None
    status = "ready" if (samples and has_whisper) else "warn"
    return {
        "status": status,
        "detail": (
            f"voice_samples={len(samples)}, faster_whisper={'yes' if has_whisper else 'no'}, "
            f"qwen_tts={'yes' if has_qwen else 'fallback'}"
        ),
    }


def run_studio_check(
    *,
    workspace_root: Path = WORKSPACE_ROOT,
    cavalry_url: str = "http://127.0.0.1:8787",
    openreel_endpoint: Path | str | None = None,
) -> dict[str, Any]:
    """Run all local hardware, AI, and companion NLE/motion-graphics readiness probes."""
    ffmpeg_info, arc_info = _probe_ffmpeg_and_qsv()
    checks = {
        "python": {
            "status": "ready" if ".venv" in sys.executable.lower() else "warn",
            "detail": f"{sys.executable} ({sys.version.split()[0]})",
        },
        "ffmpeg": ffmpeg_info,
        "intel_arc_qsv": arc_info,
        "voice_and_whisper": _probe_tts_and_whisper(workspace_root),
        "cavalry_webserver": _probe_cavalry(cavalry_url),
        "openreel_desktop_mcp": _probe_openreel(openreel_endpoint),
    }
    return {"checks": checks, "core_ready": ffmpeg_info["status"] == "ready"}


def format_studio_check(report: dict[str, Any]) -> str:
    """Format studio preflight diagnostics into a clean CLI summary."""
    icons = {"ready": "[OK]", "warn": "[WARN]", "offline": "[OFFLINE]", "error": "[FAIL]"}
    lines = ["Videofy Studio Preflight Check", "=" * 68]
    for name, info in (report.get("checks") or {}).items():
        badge = icons.get(str(info.get("status")), "[?]")
        lines.append(f"  {badge:<9} {name:<22} {info.get('detail', '')}")
        if info.get("hint"):
            lines.append(f"            hint: {info['hint']}")
    lines.append("=" * 68)
    return "\n".join(lines)
