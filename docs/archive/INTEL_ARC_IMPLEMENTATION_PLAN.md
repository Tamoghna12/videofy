# Intel Arc rendering: diagnosis and implementation gate

Status: accepted for Arc video rendering (2026-10-10)

## Diagnosis

The machine has a working Intel Arc 140V. The project-local XPU check and a real
FFmpeg `h264_qsv` encode both pass. A normal recipe also passes preflight.

The failure is in the entry points:

- `scripts/local_production.py` rejects recipes without `drift.package_dir`
  before reaching the Intel Arc renderer. This reproduced with the Ramsgate
  photo-reel recipe. Drift packaging is currently implemented only by the
  cinematic preset, while QSV encoding is available to the other presets.
- `detect_hardware_encoder("qsv")` falls through to automatic selection when
  QSV probing fails. A request for Arc can therefore produce another encoder.
- The fast `--preview` path deliberately uses a CPU encoder. A preview cannot
  be used as proof that a final render used Arc.

## Implementation steps

1. Keep the existing Drift MCP path for recipes that declare a finishing
   package. Let other recipes use the same entry point for an Arc-only render.
2. Make an explicit QSV selection fail clearly when QSV is unavailable.
3. Add a machine-readable Arc-only gate that checks the render result, audio,
   H.264 codec, and encoder identity.
4. Add focused tests for both entry-point paths and encoder selection. Document
   the command for any recipe.

## Acceptance gate

- The Arc preflight completes on this machine with XPU compute and `h264_qsv`.
- A recipe without Drift config passes the production dry run and reaches the
  Arc renderer; a real representative final render passes output QC.
- Explicit `qsv` returns `h264_qsv` or raises an actionable error. It never
  silently selects NVIDIA or CPU.
- A cinematic recipe with Drift config still follows the existing MCP path.
- Focused tests, full suite, lint, and security checks pass.

## Gate results (2026-10-10)

- Arc preflight: XPU compute and live `h264_qsv` encode passed on Intel Arc 140V.
- Representative Arc-only final render: 6.0-second 1080x1920, 24 fps H.264/AAC
  MP4 passed deliverable QC; FFprobe identifies `Lavc62.28.102 h264_qsv`.
  Report: `editorial/baselines/arc_smoke_20261010_arc-smoke_local_production.json`.
- Explicit QSV failure and success paths, plus Arc-only report gates: unit tests
  passed. Full suite: 70 passed, 1 opt-in render smoke skipped, with
  `PYTHONUTF8=1` and an in-workspace pytest temporary directory.
- Existing cinematic Drift path: production dry run passed.
- Ruff, compileall, and Bandit on touched Python code passed.

The gate covers Intel Arc video encoding. Narration, analysis, and some filters
still use the CPU; Drift MCP is available only for recipes with a finishing
package. This is not an all-GPU or standalone deployment claim.
