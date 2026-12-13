# Phase 4 - Personal local production

Status: **COMPLETE - LOCAL PRODUCTION READY**

## Scope decision

This installation is a personal, local production tool. Human-panel validation
and platform analytics are not release requirements. They remain available as
optional creative research, but they do not block rendering, Drift editing, or
publishing your own work.

The production gate is technical and local:

1. Recipe preflight passes.
2. Intel Arc QSV rendering completes and creates the finishing package.
3. Drift MCP creates and saves an editable project over subprocess stdio.
4. Drift offers and completes the Intel QSV export job.
5. The MP4 passes codec, resolution, duration, audio, and deliverable QC.

All five conditions passed in the Phase 3 gate. Phase 4 packages them into one
repeatable personal-production command.

The packaged workflow was executed successfully on 2026-10-04 using the existing
Loughborough finishing package. Its Phase 4 report records all 13 checks as
passed, `human_validation_required: false`, an editable eight-clip Drift project,
three audio tracks, eight subtitle cues, Intel `h264_qsv`, and a valid 1080x1920
H.264/AAC export:

`editorial/baselines/lboro_town_walks_solo_sunday_personal-ready_local_production.json`

## Normal command

For the full editable-project workflow, the selected recipe must contain a
`drift.package_dir` value. Other recipes run an Arc-only video workflow with
H.264/AAC and deliverable gates; they do not create a Drift project or export.

```powershell
python scripts/local_production.py `
  --project projects/phase2/lboro_town_walks_solo_sunday.yaml
```

This command validates the recipe, renders through the Intel Arc wrapper,
publishes portable finishing media, creates a new timestamped `.drift` project
through MCP, exports it with Drift's `h264_qsv` option, creates a contact sheet,
and writes a machine-readable gate report.

## Fast path with an existing finishing package

```powershell
python scripts/local_production.py `
  --project projects/phase2/lboro_town_walks_solo_sunday.yaml `
  --skip-render
```

Use `--skip-export-gate` when you only want the editable Drift project. Use
`--dry-run` to inspect every output path without changing files. Existing named
artifacts are protected unless `--force` is explicit.

## Source of truth and recovery

- The YAML recipe remains authoritative.
- The finishing package is reproducible intermediate media.
- The `.drift` project is the editable local finishing artifact.
- The final MP4 and JSON gate report are the release evidence.
- If a Drift project is damaged, create a new one from the manifest rather than
  overwriting a manually edited project.

## Optional audience research

The Phase 4 audience-study implementation remains in
`video_templates/core/audience_validation.py`, with its study under
`editorial/phase4/`. Run it only when you personally want comparative feedback;
an empty or collecting study is not a production failure for this deployment.
