"""Videofy application layer: recipe orchestration, scaffolding, and CLI."""

from __future__ import annotations

from .cli import build_parser, main
from .runner import (
    PRESET_DESCRIPTIONS,
    WORKSPACE_ROOT,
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
from .scaffold import (
    init_workspace_config,
    scaffold_project_recipe,
    write_project_recipe,
)

__all__ = [
    "PRESET_DESCRIPTIONS",
    "WORKSPACE_ROOT",
    "build_parser",
    "expand_project_paths",
    "init_workspace_config",
    "inspect_project_workflow",
    "load_project_file",
    "main",
    "preview_output_path",
    "render_project",
    "resolve_project_path",
    "run_render_transaction",
    "scaffold_project_recipe",
    "validate_project",
    "verify_render_result",
    "write_project_recipe",
]
