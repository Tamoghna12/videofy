# Testing strategy

## Test layers

1. Unit tests cover technical/editorial validation, metadata parsing, post-render contracts, and download policy.
2. CLI integration tests cover absolute paths, glob expansion, exit codes, and batch validation.
3. Synthetic render tests create deterministic source media with FFmpeg and validate the produced MP4 with FFprobe.
4. Manual acceptance tests cover subjective color, audio, subtitle readability, and GPU-specific behavior.
5. Workflow tests cover story-plan diagnostics, stable footage ranking, preview sidecar paths, cache-key invalidation, and atomic cache publication.

## Local commands

```bash
python -m compileall -q render_template.py video_templates
python -m pytest -m "not render"
python -m ruff check render_template.py video_templates tests download_audio_library.py expand_audio_library.py
```

Run the real media gate:

```bash
VIDEOFY_RUN_RENDER_TESTS=1 python -m pytest -m render tests/test_render_smoke.py
```

PowerShell:

```powershell
$env:VIDEOFY_RUN_RENDER_TESTS='1'
python -m pytest -m render tests/test_render_smoke.py
Remove-Item Env:VIDEOFY_RUN_RENDER_TESTS
```

Risk-focused coverage:

```bash
python -m pytest \
  --cov=video_templates.core.project_validation \
  --cov=video_templates.core.downloads \
  --cov=video_templates.mcp_bridge \
  tests/test_project_validation.py tests/test_security.py tests/test_media_probe.py
```

Phase 3 Drift integration:

```powershell
python -m pytest tests/test_drift_integration.py
python -m bandit -q video_templates/integrations/drift.py scripts/create_drift_project.py scripts/gate_phase3.py
python scripts/gate_phase3.py `
  --manifest phase3/drift-workspaces/lboro_finishing_package/videofy-drift.json `
  --project phase3/drift-workspaces/lboro_phase3.drift `
  --export phase3/drift-workspaces/lboro_phase3_export.mp4 `
  --contact-sheet phase3/drift-workspaces/lboro_phase3_contact.jpg `
  --report editorial/baselines/phase3_gate.json
```

The final command validates the saved editable project, track and cue counts,
visual contact sheet, Intel QSV availability and completed export, duration,
resolution, codecs, audio presence, and the normal deliverable contract.

Phase 4 target-viewer study:

```powershell
python -m pytest tests/test_audience_validation.py
python -m video_templates.core.audience_validation editorial/phase4/study.yaml --check-assets
python -m video_templates.core.audience_validation editorial/phase4/study.yaml --check-assets --gate
```

The first two commands must return 0. The formal gate intentionally returns 2
while fewer than five genuine paired target-viewer reviews exist for any pair.

## CI gates

- Unit tests: Windows/Linux, Python 3.11/3.13
- Compilation of all production modules
- Ruff correctness rules
- Branch-aware coverage threshold on security and validation boundaries
- CPU-based synthetic FFmpeg render
- Bandit, pip-audit, CodeQL, and Dependabot

## Manual release checklist

- Validate representative 9:16 and 16:9 recipes.
- Render once on CPU and once on each supported local accelerator.
- Inspect intro/outro safe areas and kinetic subtitles.
- Check integrated loudness, clipping, speech intelligibility, and music ducking.
- Confirm a failed recipe returns non-zero and does not stop diagnosis of later recipes.
- Confirm generated deliverables play after being copied to a separate machine.
- Confirm new recipes use `recipe_version: 2`, resolve music-rights evidence, and pass editorial preflight.
- Record viewer-quality changes in a new dated baseline rather than rewriting the Phase 0 baseline.
- Run a representative preview twice and confirm the second run reports cache hits.
- Change one selected source at the same timeline position and confirm only that segment is regenerated.

## Quality roadmap

The initial Ruff gate covers correctness-breaking diagnostics so existing creative code is not reformatted wholesale. Expand it incrementally to import ordering, bugbear, upgrade, and full style rules. Raise whole-application coverage as duplicated preset orchestration is moved into testable shared components.
