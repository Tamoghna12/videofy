# Videofy Workspace Map

A quick guide to where everything lives in `d:\vlogging_automation`.

## 1. Creator Folders (Day-to-Day)

| Folder | Purpose | Subfolders |
| :--- | :--- | :--- |
| **`raw_footage/`** | Unedited source clips & reference videos | `talking_head/` (raw A-roll + B-roll/slides per topic)<br>`travel/` (raw travel clips)<br>`references/` (style inspiration clips) |
| **`projects/`** | Declarative YAML recipes & edit plans | `talking_head/` (9:16 talking-head recipes)<br>`travel/<destination>/` (travel trip recipes)<br>`templates/` (reusable starter templates) |
| **`edit/`** | Rendered deliverables & QC sheets | `reels_9x16/` (`talking_head/` + vertical reels)<br>`landscape_16x9/` (widescreen YouTube masters)<br>`photos/` (enhanced photos & carousels)<br>`series/` (curated multi-episode collections)<br>`_qc/` (12-frame QC contact sheets) |
| **`assets/`** | Reusable media library | `audio/bg_music/`, `audio/sfx/`, `audio/voice/`<br>`luts/` (3D `.cube` LUTs)<br>`photos/` |

## 2. Engine & System Folders

| Folder / File | Purpose |
| :--- | :--- |
| **`render_template.py`** | Main CLI entrypoint (`--validate`, `--plan`, `--preview`, render) |
| **`video_templates/`** | Core Python engine (`app/`, `core/`, `presets/`, `integrations/`, `ui/`) |
| **`scripts/`** | Utility scripts (`audio/`, `trips/`, Intel Arc & studio helpers) |
| **`docs/`** | Active guides & architecture docs (`docs/archive/` holds past phase logs) |
| **`editorial/`** | Channel strategy & baseline reports |
| **`tests/`** | Automated pytest suite |
| **`tools/`** | Portable third-party tools (Drift) |
| **`_archive/`** | Safely archived old scratch/phase2/phase3 experiments (gitignored) |
