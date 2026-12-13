# Operations and release runbook

## Initial installation

Install Python 3.11 or 3.13, FFmpeg, FFprobe, and Liberation fonts. Then create an isolated environment:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
videofy --info
```

On PowerShell activate with `.venv\Scripts\Activate.ps1`.

## Normal workflow

```bash
# Preflight one recipe. Do not render until this returns 0.
videofy --project projects/example.yaml --validate

# Render one recipe.
videofy --project projects/example.yaml

# Validate every recipe and expose missing local media.
videofy --project "projects/*.yaml" --validate
```

Absolute paths are supported. Quote wildcard patterns so Videofy handles them consistently on every platform.

## Personal Intel Arc and Drift MCP workflow

For the production path validated on this machine:

```powershell
python scripts/local_production.py `
  --project projects/phase2/lboro_town_walks_solo_sunday.yaml
```

This performs preflight, Intel Arc QSV rendering, finishing-package publication,
editable Drift project creation over local MCP stdio, Drift QSV export, contact
sheet generation, and final deliverable QC. Use `--skip-render` to reuse an
existing package or `--skip-export-gate` when only an editable project is needed.
The optional audience-study gate is not required for personal local production.

## Health checks

- `videofy --info`: verifies FFmpeg encoder availability.
- `videofy --list-presets`: verifies application imports and registry wiring.
- `python -m pytest -m "not render"`: verifies the control plane.
- The synthetic render test verifies the FFmpeg data plane.

## Failure triage

1. Run recipe validation and fix every reported error.
2. Confirm FFmpeg and FFprobe are on `PATH` and inspect `videofy --info`.
3. Retry with `--accel cpu` to separate GPU configuration from pipeline defects.
4. Reproduce with the smallest relevant recipe and preserve the traceback.
5. Inspect disk space, output permissions, source duration, resolution, and stream codecs.
6. If voice generation fails, render without voiceover and verify the optional model environment separately.

## Release procedure

1. Start from a clean branch and review the full diff.
2. Install `.[dev]` in a new virtual environment.
3. Run compilation, unit tests, risk-focused coverage, Ruff, Bandit, and pip-audit.
4. Run the synthetic render and one real portrait plus landscape recipe.
5. Review generated video and audio manually.
6. Merge only after CI and security workflows pass.
7. Tag the release and record dependency, FFmpeg, driver, and model versions used for acceptance.

## Backup and recovery

Recipes, voice profiles, licensed asset manifests, and source media are production data. Back them up independently. Rendered videos can be regenerated only when their exact inputs, tool versions, and external assets remain available.
