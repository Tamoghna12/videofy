"""Videofy modular video-template engine and reusable Python SDK.

Public attributes are loaded lazily to keep optional AI/computer-vision
dependencies out of lightweight metadata, configuration, and validation calls.
"""

from __future__ import annotations

from importlib import import_module


__version__ = "1.3.0"

_EXPORTS = {
    # Configuration & Application SDK
    "VideofyConfig": ("video_templates.config", "VideofyConfig"),
    "get_config": ("video_templates.config", "get_config"),
    "load_config": ("video_templates.config", "load_config"),
    "load_project_file": ("video_templates.app.runner", "load_project_file"),
    "resolve_project_path": ("video_templates.app.runner", "resolve_project_path"),
    "validate_project": ("video_templates.app.runner", "validate_project"),
    "render_project": ("video_templates.app.runner", "render_project"),
    "scaffold_project_recipe": ("video_templates.app.scaffold", "scaffold_project_recipe"),
    "write_project_recipe": ("video_templates.app.scaffold", "write_project_recipe"),
    "init_workspace_config": ("video_templates.app.scaffold", "init_workspace_config"),
    # Core & Presets
    "PRESETS": ("video_templates.presets", "PRESETS"),
    "validate_recipe": ("video_templates.core.project_validation", "validate_recipe"),
    "build_story_plan": ("video_templates.core.story_planner", "build_story_plan"),
    "catalog_footage": ("video_templates.core.footage_catalog", "catalog_footage"),
    "probe_media": ("video_templates.mcp_bridge", "probe_media"),
    "validate_deliverable": ("video_templates.mcp_bridge", "validate_deliverable"),
    "detect_hardware_encoder": ("video_templates.core.accel", "detect_hardware_encoder"),
    "get_hardware_info": ("video_templates.core.accel", "get_hardware_info"),
    "detect_beats": ("video_templates.core.beat_sync", "detect_beats"),
    "snap_timeline_to_beats": ("video_templates.core.beat_sync", "snap_timeline_to_beats"),
    "calculate_smart_crop": ("video_templates.core.smart_crop", "calculate_smart_crop"),
    "run_studio_check": ("video_templates.integrations.studio", "run_studio_check"),
}

__all__ = ["__version__", *list(_EXPORTS)]


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(name)
    module_name, attribute = _EXPORTS[name]
    value = getattr(import_module(module_name), attribute)
    globals()[name] = value
    return value
