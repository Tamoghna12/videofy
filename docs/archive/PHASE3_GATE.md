# Phase 3 gate - Drift finishing workflow

Status: **COMPLETE (PASSED 2026-10-04)**

Phase 3 is complete. Every required gate has reproducible evidence, and Phase 4
may now start.

| Gate | Required evidence | Status |
| --- | --- | --- |
| Pinned installation | Stable binary and published checksum verified | Passed |
| MCP connection | Headless initialize, import, place, inspect and save | Passed |
| Interchange contract | Portable relative paths; path escape rejected | Passed |
| Automated tests | 55 passed, 1 opt-in render test skipped; Ruff and compileall passed | Passed |
| Real finishing package | Eight segments, three audio stems, captions and portable manifest | Passed |
| Editable project | Eight video clips, three audio tracks, one subtitle track/eight cues | Passed |
| Visual inspection | Twelve-frame Drift contact sheet reviewed | Passed |
| Export | Intel QSV H.264/AAC, 1080x1920, 41.583 s; deliverable validation passed | Passed |
| Documentation | Setup, operations, recovery, security and limitations | Passed |

## Evidence

- Machine-readable gate report: `editorial/baselines/phase3_gate.json`
- Editable project: `phase3/drift-workspaces/lboro_phase3.drift`
- Drift export: `phase3/drift-workspaces/lboro_phase3_export.mp4`
- Visual contact sheet: `phase3/drift-workspaces/lboro_phase3_contact.jpg`
- Portable package: `phase3/drift-workspaces/lboro_finishing_package/`

The generated workspace and pinned portable editor binary are intentionally
Git-ignored. The gate report, integration code, tests and documentation are
versioned.

## Measured result

- Project: 8 video clips, 3 independently editable audio tracks, 8 subtitle
  cues, and 32 music-ducking keyframes.
- Export: H.264 video and AAC audio, 1080x1920 portrait, 24 fps target,
  41.583 seconds, 51.03 MB.
- GPU evidence: Drift advertised `h264_qsv`, the export job explicitly requested
  it, and Drift reported successful completion. The MP4 container does not retain
  an optional encoder implementation tag, so the report preserves the request,
  capability and completed-job evidence separately.
- Security: the package rejects absolute paths and traversal outside its root;
  MCP uses local subprocess stdio with request timeouts; Bandit reports no issues
  for the Phase 3 integration and gate scripts.

Re-run the complete gate with:

```powershell
python scripts/gate_phase3.py `
  --manifest phase3/drift-workspaces/lboro_finishing_package/videofy-drift.json `
  --project phase3/drift-workspaces/lboro_phase3.drift `
  --export phase3/drift-workspaces/lboro_phase3_export.mp4 `
  --contact-sheet phase3/drift-workspaces/lboro_phase3_contact.jpg `
  --report editorial/baselines/phase3_gate.json
```

Any failed check changes the report gate to `failed` and returns a non-zero exit
code. Phase 4 must not start in that state.
