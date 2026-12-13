# Contributing to Videofy 🎬

Thank you for contributing to **Videofy**! This guide covers workspace structure, local development, adding presets or integrations, and running verification checks.

---

## 🏗️ Workspace & Package Layout

```text
videofy/
├── pyproject.toml                  # Packaging, CLI entrypoint (`videofy`), extras, lint/test config
├── videofy.toml.example            # Copyable local workspace configuration template
├── render_template.py              # Thin backward-compatible CLI shim -> video_templates.app
├── video_templates/
│   ├── __init__.py                 # Lazy public Python SDK & __version__
│   ├── __main__.py                 # `python -m video_templates` entrypoint
│   ├── config.py                   # Centralized VideofyConfig (env vars > videofy.toml > defaults)
│   ├── app/
│   │   ├── cli.py                  # Subcommand + backward-compatible flag CLI
│   │   ├── runner.py               # Recipe loading, validation, atomic render transactions
│   │   └── scaffold.py             # `videofy init` recipe & config generator
│   ├── core/                       # FFmpeg conformer, HDR tone-map, grading, audio, TTS, catalog, cache
│   ├── presets/                    # Built-in video presets (lazy registry)
│   └── integrations/               # OpenReel Desktop MCP, Cavalry Desktop, Drift, Studio doctor
├── projects/
│   ├── templates/                  # Generic, reusable recipe_version: 2 starter templates
│   └── trips/                      # Personal trip recipe collections (grouped by destination)
├── assets/
│   ├── audio/                      # Open-source BGM, procedural SFX, voice samples & licenses
│   └── luts/                       # 250+ curated 3D .cube LUTs
├── scripts/                        # Reusable studio helpers (`scripts/trips/` holds trip-specific scripts)
├── docs/                           # Architecture, operations, testing, security & companion guides
└── tests/                          # Unit, CLI, integration, and opt-in FFmpeg render smoke tests
```

---

## 🧩 Adding a New Preset

1. Create `video_templates/presets/my_preset.py` implementing `def render(footage_dir, output_file, **kwargs):`.
2. Add `"my_preset"` to `_PRESET_MODULES` in `video_templates/presets/__init__.py` and add a description to `PRESET_DESCRIPTIONS` in `video_templates/app/runner.py`.
3. Verify via CLI:
   ```bash
   videofy list presets
   videofy render --preset my_preset --footage path/to/footage
   ```

---

## 🧪 Local Development & Verification

```bash
python -m venv .venv
# Activate your venv, then:
python -m pip install -e ".[dev]"

# Environment preflight
videofy doctor

# Static analysis & security checks
python -m ruff check render_template.py video_templates scripts tests download_audio_library.py expand_audio_library.py
python -m bandit -ll -c pyproject.toml -r render_template.py video_templates scripts

# Unit & integration test suite
python -m pytest -q

# Opt-in FFmpeg render smoke tests
VIDEOFY_RUN_RENDER_TESTS=1 python -m pytest -m render tests/test_render_smoke.py
```

---

## 📤 Pull Request Checklist

- [ ] No hardcoded personal paths, handles, or machine-specific directories inside `video_templates/` (read defaults via `video_templates.config.get_config()`).
- [ ] All subprocess calls use argument arrays (never `shell=True`) and explicit UTF-8 encoding.
- [ ] `ruff check` and `pytest -q` pass with zero failures.
- [ ] New CLI options or config keys are covered by unit tests in `tests/`.
- [ ] Raw media, `.mp4` deliverables, local `videofy.toml`, and `scratch/` artifacts remain untracked.
