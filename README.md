# 🎬 Videofy

> **Declarative, FFmpeg-Based Video Production Studio**  
> Turn raw camera folders or YAML recipes into mastered 16:9 widescreen films, 9:16 vertical reels, and Lightroom-style photo carousels — with multi-vendor GPU acceleration, automatic HLG HDR-to-BT.709 tone mapping, zero-shot voice cloning, 3-layer broadcast soundscapes, Cavalry motion graphics, and round-trip OpenReel Desktop MCP editing.

[![CI Pipeline](https://github.com/Tamoghna12/videofy/actions/workflows/ci.yml/badge.svg)](https://github.com/Tamoghna12/videofy/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-5.0+-green.svg)](https://ffmpeg.org/)
[![Hardware Acceleration](https://img.shields.io/badge/GPU-NVENC%20%7C%20Intel%20QSV%20%7C%20Apple%20VT-orange.svg)](#-hardware-acceleration)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## ⚡ Quick Start (Install & Run Anywhere)

Videofy installs as a standalone Python package exposing the `videofy` CLI (`python -m video_templates` and legacy `python render_template.py` remain 100% supported):

```bash
git clone https://github.com/Tamoghna12/videofy.git
cd videofy

python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1

python -m pip install -e .
```

Verify your toolchain (FFmpeg HDR, GPU encoder, TTS/Whisper, Cavalry, OpenReel MCP):

```bash
videofy doctor
```

Configure your creator defaults once (optional — stored in local `videofy.toml` or `~/.config/videofy/config.toml`):

```bash
videofy config --init --handle "@your.handle"
videofy config
```

Scaffold, inspect, preview, and master your first project in 5 commands:

```bash
# 1. Rank clips + auto-export an annotated visual storyboard PNG
videofy catalog /path/to/raw_clips --catalog-limit 24

# 2. Scaffold a schema-v2 YAML recipe
videofy init --name "Kyoto Dawn" --footage /path/to/raw_clips --output projects/kyoto_dawn.yaml

# 3. Validate media paths, shot timings, editorial fields, and music rights
videofy validate projects/kyoto_dawn.yaml
videofy plan projects/kyoto_dawn.yaml

# 4. Fast 540p draft preview (writes *.preview.mp4, populates segment cache)
videofy render projects/kyoto_dawn.yaml --preview

# 5. Full HD final master (reuses unchanged cached segments)
videofy render projects/kyoto_dawn.yaml
```

---

## 🧭 Command Reference

| Command | Purpose |
| :--- | :--- |
| `videofy ui [--app] [--project <recipe.yaml>]` | Launch the local **Dark Cinema NLE Studio UI** (Visual Storyboard, clip scrub/trim modal, live Story Plan beat bar, audio auditioning, integrated OpenReel Desktop MCP studio, and SSE render/QC console) |
| `videofy doctor [--json]` | Unified preflight check for Python, FFmpeg HDR (`zscale`+`tonemap`), Intel Arc/NVENC/VT, TTS/Whisper, Cavalry (`:8787`), and OpenReel Desktop MCP |
| `videofy init --name <title> --footage <dir> -o <recipe.yaml>` | Scaffold a valid `recipe_version: 2` YAML project (or pass `--config` to generate `videofy.toml`) |
| `videofy catalog <recipe.yaml \| footage_dir>` | Score clips, detect lighting/scene mood tags, stream progress, and export an annotated visual storyboard PNG |
| `videofy validate <recipe...>` | Side-effect-free preflight gate (non-zero exit on invalid timing, missing media, or missing music rights) |
| `videofy plan <recipe...>` | Print narrative beat timeline, spoken word budget, hook/payoff alignment, and Cavalry cue exports |
| `videofy render <recipe...> [--preview] [--openreel] [--cavalry]` | Render final master, fast half-res preview, or push an un-burned rough cut live to OpenReel Desktop |
| `videofy sync <recipe.yaml> [--in-place]` | Pull trimmed/reordered clips back from OpenReel Desktop into `<recipe>.synced.yaml` (or update in-place with `.bak.yaml`) |
| `videofy photos <dir> [--categorize] [--carousel-style gallery_matte]` | Automated Lightroom-style batch photo enhancement + 4:5 / 1:1 social carousel builder |
| `videofy list {presets\|luts\|music\|sfx\|concepts\|templates}` | Browse built-in presets, 3D LUTs, CC0/royalty-free audio, narrative concepts, and starter YAML templates |
| `videofy cache {status\|prune\|clean-partials}` | Inspect disk usage or LRU-prune `.videofy_cache` |
| `videofy audit-audio <media.mp4>` | Measure integrated LUFS, true peak, spectral balance, silence gaps, and export an audio QC spectrogram PNG |
| `videofy config [--init] [--json]` | Inspect or initialize `videofy.toml` workspace configuration |
| `videofy info` / `videofy version` | Show detected GPU encoders or active Videofy version |

> **Backward Compatibility**: Every legacy flag command (`python render_template.py --project ... --validate --plan --catalog --preview --openreel --sync-openreel --studio-check`) continues to work identically.

---

## ⚙️ Configuration & Portability (`videofy.toml`)

Videofy resolves settings in deterministic priority order:

1. CLI flags / explicit Python arguments
2. Environment variables (`VIDEOFY_HOME`, `VIDEOFY_ASSETS_DIR`, `VIDEOFY_CACHE_DIR`, `VIDEOFY_OUTPUT_DIR`, `VIDEOFY_PROJECTS_DIR`, `VIDEOFY_HANDLE`, `VIDEOFY_VOICE_SAMPLE`, `VIDEOFY_ACCEL`, `VIDEOFY_CAVALRY_URL`, `VIDEOFY_OPENREEL_ENDPOINT`, `VIDEOFY_CONFIG`)
3. Nearest `videofy.toml` (walking up from current working directory), workspace `videofy.toml`, or `~/.config/videofy/config.toml`
4. Portable defaults

See [`videofy.toml.example`](videofy.toml.example) for a documented configuration template.

---

## 🐍 Reusable Python SDK

Use Videofy programmatically from your own scripts, notebooks, or automation pipelines:

```python
import video_templates as videofy

cfg = videofy.get_config()
recipe = videofy.scaffold_project_recipe(
    name="Coastal Morning",
    footage_dir="raw_footage/coast",
    preset="cinematic_landscape",
    grade="maritime_film",
)
recipe_path = videofy.write_project_recipe("projects/coastal_morning.yaml", recipe)
loaded = videofy.load_project_file(recipe_path)
assert videofy.validate_project(loaded)
```

---

## 🎞️ Interactive Companion Workflows

- **OpenReel Desktop (Visual NLE Round-Trip via MCP)**:
  1. Launch OpenReel Desktop with local asset fetching enabled (`scripts/launch_openreel.ps1` on Windows) and enable *Settings -> MCP -> Trusted local*.
  2. Push an un-burned 1080p rough cut + separate audio stems + SRT captions: `videofy render projects/my_film.yaml --openreel`.
  3. Visually trim or reorder clips on OpenReel's timeline, then sync changes back into YAML: `videofy sync projects/my_film.yaml`.
- **Cavalry Desktop (Motion Graphics Title Cards)**:
  Export `cavalry_cues.json` + JS bridge scripts with `videofy plan projects/my_film.yaml --cavalry-cues` and composite alpha-channel renders via `--cavalry-cards <dir>` or `--cavalry-trigger`.
- **Drift Headless Finishing**: See [`docs/DRIFT.md`](docs/DRIFT.md) and [`docs/PHASE4.md`](docs/PHASE4.md).

---

## 📦 Preset Catalog

| Preset | Aspect Ratio | Best For |
| :--- | :---: | :--- |
| **`cinematic_landscape`** | `16:9` (`1920×1080`) | Widescreen travel documentaries, audio-driven shot pacing, 3-layer soundscapes, kinetic subtitles |
| **`cinematic_portrait_reel`** | `9:16` (`1080×1920`) | Narrative Instagram Reels, TikTok, and YouTube Shorts with letterbox captions and word highlighting |
| **`insta_catchy_reel`** | `9:16` (`1080×1920`) | Hybrid video + animated 3D Polaroid photo snaps with shutter flashes and beat-drop sync |
| **`photo_trendy_reel`** | `9:16` (`1080×1920`) | Beat-synced photo-dump reels with alternating Ken Burns motion and shutter foley |
| **`lifestyle_vlog`** | `9:16` (`1080×1920`) | Warm editorial daily vlogs with relaxed pacing and clean lower-thirds |
| **`fast_cuts_short`** | `9:16` (`1080×1920`) | Rapid 15–20s beat-synced micro-montages |

---

## ⚡ Hardware Acceleration

| GPU / Platform | Encoder | Flag |
| :--- | :--- | :--- |
| **NVIDIA GeForce / RTX** | `h264_nvenc` | `--accel nvenc` |
| **Intel Arc / Core Ultra** | `h264_qsv` / `h264_vaapi` | `--accel qsv` |
| **Apple Silicon (M1–M4)** | `h264_videotoolbox` | `--accel videotoolbox` |
| **AMD Radeon (Linux)** | `h264_vaapi` | `--accel vaapi` |
| **Universal Fallback** | `libx264` | `--accel cpu` |

On Windows Intel Arc 140V machines, see [`docs/INTEL_ARC.md`](docs/INTEL_ARC.md) and `scripts/render_arc.ps1`.

---

## 🏗️ Workspace Organization

```text
videofy/
├── video_templates/          # Installable Python package (`config.py`, `app/`, `core/`, `presets/`, `integrations/`)
├── render_template.py        # Thin backward-compatible CLI wrapper
├── projects/
│   ├── templates/            # Reusable starter recipe_version: 2 templates
│   ├── trips/                # Personal trip recipes organized by destination
│   └── *.yaml                # Curated showcase & editorial baseline recipes
├── assets/                   # Open-source BGM/SFX library, voice samples, 250+ 3D LUTs
├── scripts/                  # Reusable studio scripts (`scripts/trips/` for trip-specific helpers)
├── docs/                     # Architecture, operations, testing, security & companion docs
└── tests/                    # Automated unit, CLI, integration & FFmpeg smoke tests
```

---

## 📚 Further Reading

- [Architecture](docs/ARCHITECTURE.md)
- [Operations Runbook](docs/OPERATIONS.md)
- [Personal Editing Workflow](docs/PERSONAL_WORKFLOW.md)
- [Editorial Recipe Schema (v2)](docs/EDITORIAL_RECIPE_SCHEMA.md)
- [Testing Strategy](docs/TESTING.md)
- [Security Design](docs/SECURITY.md)
- [Contributing Guide](CONTRIBUTING.md)

## 📜 License

MIT License. See [LICENSE](LICENSE).
