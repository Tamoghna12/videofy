#!/usr/bin/env python3
"""
render_template.py - Backward-compatible CLI entrypoint & shim for Videofy.

The full application layer now lives inside ``video_templates.app`` (installable
via ``pip install -e .`` and executable as ``videofy`` or ``python -m video_templates``).
This root wrapper preserves 100% compatibility with existing scripts, CI workflows,
and direct ``python render_template.py ...`` invocations.
"""

from __future__ import annotations

import sys
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from video_templates.app.cli import (  # noqa: E402
    build_parser,
    main,
    print_concepts,
    print_luts,
    print_music,
    print_presets,
    print_sfx,
    print_system_info,
    print_templates,
)
from video_templates.app.runner import (  # noqa: E402
    PRESET_DESCRIPTIONS,
    _run_catalog_report,
    _safe_replace,
    _safe_unlink,
    expand_project_paths,
    inspect_project_workflow,
    load_project_file,
    preview_output_path,
    render_project,
    resolve_project_path,
    run_render_transaction,
    validate_project,
    verify_render_result,
)
from video_templates.presets import PRESETS  # noqa: E402

__all__ = [
    "PRESETS",
    "PRESET_DESCRIPTIONS",
    "WORKSPACE_ROOT",
    "_run_catalog_report",
    "_safe_replace",
    "_safe_unlink",
    "build_parser",
    "expand_project_paths",
    "inspect_project_workflow",
    "load_project_file",
    "main",
    "preview_output_path",
    "print_concepts",
    "print_luts",
    "print_music",
    "print_presets",
    "print_sfx",
    "print_system_info",
    "print_templates",
    "render_project",
    "resolve_project_path",
    "run_render_transaction",
    "validate_project",
    "verify_render_result",
]

if __name__ == "__main__":
    raise SystemExit(main())
