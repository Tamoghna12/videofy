# Architecture

## System context

Videofy is a portable, installable Python video-production engine orchestrated around FFmpeg/FFprobe, with optional local AI narration (Qwen3-TTS + faster-whisper) and interactive companion integrations (Cavalry Desktop motion graphics, OpenReel Desktop MCP timeline editing, and Drift). Declarative YAML/JSON recipes and local media enter the application; mastered MP4 deliverables, QC contact sheets, social carousels, and companion project bundles leave it.

```text
videofy CLI (`videofy <subcmd>` | `python -m video_templates` | `render_template.py`)
       |
       v
video_templates.config (`VideofyConfig`: env vars > videofy.toml > portable defaults)
       |
       v
video_templates.app (`cli.py` -> `runner.py` / `scaffold.py`)
       |
       +--> project_validation.py (side-effect-free v2 preflight gate)
       +--> story_planner.py & footage_catalog.py (beats, scoring, storyboard PNG)
       +--> presets/ (cinematic_landscape, cinematic_portrait_reel, insta_catchy_reel, ...)
       |      +--> core/conformer.py (HDR HLG->BT.709, speed ramps, smart crop)
       |      +--> core/render_cache.py (atomic content-addressed segment & VO cache)
       |      +--> core/grading.py (3D LUTs, adaptive color, film finish)
       |      +--> core/overlays.py & voiceover.py (kinetic ASS captions, Qwen3-TTS)
       |      +--> core/audio.py, native_audio.py, sfx_cues.py, audio_qc.py
       +--> integrations/ (openreel.py, cavalry.py, drift.py, studio.py)
       |
       v
FFmpeg segment render -> concatenate -> EBU R128 mux/master
       |
       v
FFprobe structural QC -> atomic publication -> optional QC sheet / platform exports
```

## Components

- `video_templates/config.py`: centralized `VideofyConfig` resolving `workspace_root`, `assets_dir`, `cache_dir`, `output_dir`, `projects_dir`, `default_handle`, `default_voice_sample`, and companion URLs from `VIDEOFY_*` env vars and `videofy.toml`.
- `video_templates/app/`:
  - `cli.py`: unified CLI supporting modern subcommands (`init`, `validate`, `plan`, `catalog`, `render`, `sync`, `photos`, `doctor`, `list`, `cache`, `config`, `version`) and 100% backward-compatible flag mode.
  - `runner.py`: recipe loading, path resolution, preflight reporting, atomic staging transaction runner (`run_render_transaction`), inspection workflow, and project render orchestration.
  - `scaffold.py`: `recipe_version: 2` recipe generator and `videofy.toml` config initializer.
- `video_templates/__main__.py` & `render_template.py`: module entrypoint (`python -m video_templates`) and thin backward-compatible root CLI wrapper.
- `video_templates/presets/`: product-level compositions (`cinematic_landscape`, `cinematic_portrait_reel`, `insta_catchy_reel`, `photo_trendy_reel`, `lifestyle_vlog`, `fast_cuts_short`).
- `video_templates/core/`: reusable media, audio, grading, photo-enhancement, validation, planning, cataloging, caching, and speech modules.
- `video_templates/integrations/`: optional studio companions (`openreel.py` rough-cut push & YAML round-trip sync, `cavalry.py` cue export & WebServer bridge, `drift.py` finishing package, `studio.py` unified `--studio-check` / `videofy doctor` preflight).
- `video_templates/ui/`: optional zero-build local Dark Cinema NLE Studio (`videofy ui` / `videofy ui --app`) built on FastAPI + modular ES modules (`security.py` CSRF/path containment, `media.py` cached thumbnails & byte-range streaming, `jobs.py` subprocess FIFO SSE runner, `openreel_bridge.py` live multi-track timeline/diff/launcher, and `server.py`).
- `projects/`:
  - `projects/templates/`: portable `recipe_version: 2` starter templates free of personal paths/handles.
  - `projects/trips/`: personal trip recipe collections organized by destination.
  - `projects/*.yaml` & `projects/phase2/`: showcase examples and editorial baseline recipes.
- `scripts/`: reusable studio operational scripts (`studio_check.py`, `check_arc.py`, `render_arc.ps1`, `launch_openreel.ps1`, `local_production.py`, etc.) with one-off trip generators separated under `scripts/trips/`.

## Architectural rules

1. **Zero personal hardcoding in engine code**: creator handles, asset directories, voice samples, and cache paths resolve through `video_templates.config.get_config()`.
2. **Validate before expensive work**: recipe validation is side-effect free; rendering owns filesystem mutation and does not start after failed preflight.
3. **Treat probe failure as failure**: core code never fabricates media metadata.
4. **Subprocess safety**: always pass argument lists (`shell=True` is prohibited) with explicit UTF-8 decoding.
5. **Lazy optional dependencies**: CLI startup, metadata inspection, configuration, and recipe validation never import OpenCV, Torch, or TTS models eagerly.
6. **Atomic publication**: deliverables and cached artifacts render to `.partial` staging files and promote via retry-safe `os.replace` only after passing QC.
7. **Versioned contracts**: `recipe_version: 2` failures block rendering; music clearance is explicit data.
8. **Deterministic caching**: segment and voiceover cache keys capture source signatures and every parameter affecting pixels or audio.

## Deployment model

Installable via `pip install -e .` (or `pip install .`) into any Python 3.10+ environment with FFmpeg on `PATH`:

```bash
pip install -e .
videofy doctor
videofy init --name "My Film" --footage ./clips --output projects/my_film.yaml
videofy validate projects/my_film.yaml
videofy render projects/my_film.yaml --preview
```

Raw media, rendered deliverables, local `videofy.toml`, caches (`.videofy_cache/`), and scratch experiments (`scratch/`) stay outside version control.
