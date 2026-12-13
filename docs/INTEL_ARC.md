# Intel Arc on this machine

Hardware detected: Intel Arc 140V (8 GB), Windows graphics driver 32.0.101.8626.
The project-local `.venv-arc` environment isolates the Intel PyTorch build from
the existing CPU Python installation. It inherits other installed dependencies;
this is a local-machine setup, not yet a standalone reproducible deployment.

## Setup

```powershell
python -m venv --system-site-packages .venv-arc
.venv-arc/Scripts/python.exe -m pip install --upgrade torch torchvision torchaudio --index-url https://download.pytorch.org/whl/xpu
.venv-arc/Scripts/python.exe scripts/check_arc.py
```

Installation follows [PyTorch's native Intel GPU instructions](https://docs.pytorch.org/docs/2.14/notes/get_start_xpu.html).
The check executes a real XPU matrix operation and a short QSV encode; merely
listing a GPU or an encoder does not establish that either works.

## Render

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/render_arc.ps1 --project 'projects/phase2/*.yaml' --no-segment-cache
```

The execution-policy option applies only to this process; it does not change the
machine's saved PowerShell policy.
The launcher selects the local Python for both rendering and speech subprocesses,
requests FFmpeg Quick Sync (`h264_qsv`), and sets narration speed to 1.0.
It runs the hardware check first and stops if GPU compute or encoding fails.
The launcher defaults Qwen narration to CPU (`VIDEOFY_TTS_DEVICE=cpu`). Real XPU
speech generation aborted with `AssertHandler::printMessage`, both with bfloat16
and with float32/eager attention, despite a successful matrix-operation check.
XPU speech is therefore **not validated for use** on this driver/runtime combination.
`--no-segment-cache` forces fresh
segments; omit it for normal cached renders. An explicit QSV request stops with
an error if QSV is unavailable; `auto` mode still allows CPU fallback.

For a recipe without `drift.package_dir`, run the personal production command:

```powershell
python scripts/local_production.py --project projects/ramsgate_photo_dump_beat_reel.yaml
```

It renders on Arc and gates the final MP4 for deliverable quality, `h264_qsv`,
and AAC. The JSON gate report is written under `editorial/baselines/`. Recipes
with `drift.package_dir` continue through the editable Drift MCP workflow.

Verified GPU support covers H.264 encoding, not Qwen speech inference. Footage analysis,
Whisper transcription, Python orchestration and many FFmpeg filters remain CPU
work. This is not an all-GPU pipeline or a measured speedup claim.

The Qwen repo-id loader may request Hugging Face metadata even when weights are
cached. On an offline machine with the tested model snapshot already cached,
set `HF_HUB_OFFLINE=1`; the service then loads that pinned local snapshot.
Keep the original CPU command available for troubleshooting:

```powershell
python render_template.py --project 'projects/phase2/*.yaml' --accel cpu --voiceover-speed 1.0
```

Hardware preflight passed with `torch 2.14.1+xpu`: XPU matrix multiplication and
live `h264_qsv` encoding both succeeded on the Arc 140V. Installed companion
packages are `torchvision 0.29.1+xpu` and `torchaudio 2.11.0+xpu`.
End-to-end hybrid validation passed: all three Phase 2 candidates rendered with
CPU Qwen narration and Intel Quick Sync encoding. `ffprobe` reports
`Lavc62.28.102 h264_qsv` on each finished video. See
[the comparison report](PHASE2_COMPARISON.md) for durations and audio measurements.
Do not interpret XPU detection as evidence that speech synthesis works on the GPU.

`pip check` reports inherited dependency mismatches: installed `librosa 1.0.0`
versus the application's `<1` requirement, and `opencv-python 5.0.0.93` versus
`<5`. These packages were not changed globally. This environment is for the
verified local workflow, not a claim of dependency-clean production packaging.

## Fresh full-workflow test (2026-10-10)

An isolated copy of the eight-shot Loughborough narrated recipe was rendered
from scratch with the segment cache disabled. On this machine, where the model
snapshot is cached and network access is restricted, the command was:

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/render_arc.ps1 `
  --project phase3/drift-workspaces/arc_full_20261010.yaml --no-segment-cache
python scripts/local_production.py `
  --project phase3/drift-workspaces/arc_full_20261010.yaml `
  --run-id arc-full-gate2 --skip-render
```

The first command generated eight new narrated shots and a 40.46-second
1080x1920/24 fps H.264/AAC MP4. All eight finishing-package video segments and
the rendered MP4 have `h264_qsv` encoder tags. Qwen narration ran on CPU. The
second command created a new editable Drift project and export; all 13 Drift
gate checks passed. Both complete MP4s decoded without FFmpeg errors, and the
full test suite passed (71 tests; one opt-in smoke test skipped).

Artifacts: `phase3/drift-workspaces/arc_full_20261010.mp4`,
`phase3/drift-workspaces/arc_full_20261010_package/`, and
`editorial/baselines/arc_full_20261010_arc-full-gate2_local_production.json`.
Drift offers and accepts `h264_qsv`, but its exported MP4 contains no encoder
tag, so that export's actual encoder is not independently proven by FFprobe.
