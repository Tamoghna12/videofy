"""Unified Videofy CLI supporting modern subcommands and backward-compatible flag mode."""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404
import sys
import traceback
from pathlib import Path
from typing import Sequence

from .. import __version__
from ..config import get_config
from ..core.render_cache import inspect_cache, prune_cache, sweep_stale_partials
from ..presets import PRESETS
from .runner import (
    PRESET_DESCRIPTIONS,
    WORKSPACE_ROOT,
    _run_catalog_report,
    expand_project_paths,
    inspect_project_workflow,
    load_project_file,
    preview_output_path,
    render_project,
    run_render_transaction,
    validate_project,
)
from .scaffold import init_workspace_config, scaffold_project_recipe, write_project_recipe


SUBCOMMANDS = frozenset(
    {
        "ui",
        "studio",
        "init",
        "render",
        "validate",
        "plan",
        "talk-plan",
        "catalog",
        "sync",
        "photos",
        "doctor",
        "info",
        "list",
        "cache",
        "audit-audio",
        "config",
        "version",
    }
)


def _configure_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")


def print_presets() -> None:
    print("\n🎬 Available Video Templates Presets:")
    print("=" * 70)
    for name, desc in PRESET_DESCRIPTIONS.items():
        print(f"  • {name:<22} : {desc}")
    print("=" * 70 + "\n")


def print_luts() -> None:
    lut_dir = get_config().luts_dir
    if not lut_dir.exists():
        print(f"No LUT directory found at {lut_dir}.")
        return
    lut_paths = list(lut_dir.rglob("*.cube")) + list(lut_dir.rglob("*.CUBE"))
    luts = sorted({str(path.resolve()).casefold(): path for path in lut_paths}.values())
    print(f"\n🎨 Available 3D LUTs ({len(luts)} found):")
    print("=" * 70)
    for i, lut in enumerate(luts[:30]):
        print(f"  [{i + 1:02d}] {lut.name}")
    if len(luts) > 30:
        print(f"  ... and {len(luts) - 30} more in {lut_dir}")
    print("=" * 70 + "\n")


def print_templates() -> None:
    tpl_dir = get_config().templates_dir
    templates = sorted(tpl_dir.glob("*.yaml")) if tpl_dir.is_dir() else []
    print(f"\n📄 Starter Project Recipe Templates ({len(templates)} found in {tpl_dir}):")
    print("=" * 70)
    for tpl in templates:
        print(f"  • {tpl.name}")
    print("=" * 70)
    print("  👉 Scaffold a new recipe: videofy init --name \"My Trip\" --footage <dir> --output projects/my_trip.yaml\n")


def print_system_info() -> None:
    from ..core.accel import get_hardware_info

    info = get_hardware_info()
    print("\n⚡ System & Hardware Acceleration Status:")
    print("=" * 70)
    print(f"  Active Encoder     : {info['active_encoder']} ({info['acceleration_type'].upper()})")
    print("  Available Encoders :")
    for enc, avail in info["available_encoders"].items():
        status = "✅ YES" if avail else "❌ NO"
        print(f"    • {enc:<35} : {status}")
    print("=" * 70 + "\n")


def print_music(category: str | None = None) -> None:
    from ..core.audio import list_audio_items

    items = list_audio_items(kind="music", category=category)
    cat_str = f" [Category: {category}]" if category else ""
    print(f"\n🎵 Videofy Open-Source Music Catalog{cat_str} ({len(items)} tracks):")
    print("=" * 90)
    print(f"  {'ID / Track Name':<28} | {'Category':<18} | {'BPM':<5} | {'License':<15} | {'Mood / Description'}")
    print("-" * 90)
    for item in items:
        bpm = str(item.get("bpm", "--"))
        print(
            f"  {item['id']:<28} | {item.get('category', ''):<18} | {bpm:<5} | "
            f"{item.get('license', 'CC'):<15} | {item.get('mood', '')}"
        )
    print("=" * 90)
    print("  👉 Usage in render:  --music <id> (e.g. --music happy_summer or --music experience_einaudi)\n")


def print_sfx(category: str | None = None) -> None:
    from ..core.audio import list_audio_items

    items = list_audio_items(kind="sfx", category=category)
    cat_str = f" [Category: {category}]" if category else ""
    print(f"\n💥 Videofy Open-Source SFX & Ambience Library{cat_str} ({len(items)} items):")
    print("=" * 90)
    print(f"  {'ID / Sound Name':<28} | {'Category':<14} | {'Dur':<6} | {'License':<15} | {'Mood / Description'}")
    print("-" * 90)
    for item in items:
        dur = f"{item.get('duration', 0.0):.1f}s" if item.get("duration") else "--"
        print(
            f"  {item['id']:<28} | {item.get('category', ''):<14} | {dur:<6} | "
            f"{item.get('license', 'CC0')[:15]:<15} | {item.get('mood', '')}"
        )
    print("=" * 90)
    print("  👉 Usage in render:  --sfx <id> (e.g. --sfx whoosh_fast or --sfx ocean_waves_crashing)\n")


def print_concepts(concept_id: str | None = None) -> None:
    from ..core.storytelling import format_concept_card, get_concept, list_all_concepts

    if concept_id:
        c = get_concept(concept_id)
        if c:
            print(format_concept_card(concept_id))
        else:
            print(f"\n❌ Unknown concept ID: '{concept_id}'. Use --list-concepts to see all.\n")
        return

    concepts = list_all_concepts()
    print(f"\n🧠 Narrative Storytelling & Viral Hook Dictionary ({len(concepts)} concepts):")
    print("=" * 105)
    print(f"  {'ID / Scenario Key':<35} | {'Voice':<14} | {'Grade':<14} | {'Concept Title'}")
    print("-" * 105)
    for c in concepts:
        print(
            f"  {c['id']:<35} | {c['voice_profile_tag'].upper():<14} | "
            f"{c['recommended_grade']:<14} | {c['name']}"
        )
    print("=" * 105)
    print("  👉 For details on any concept: videofy list concepts --id <id>\n")


def _run_studio_check_cmd(*, cavalry_url: str | None, openreel_endpoint: str | None, as_json: bool) -> int:
    from ..integrations.studio import format_studio_check, run_studio_check

    app_cfg = get_config()
    report = run_studio_check(
        workspace_root=app_cfg.workspace_root,
        cavalry_url=cavalry_url or app_cfg.cavalry_url,
        openreel_endpoint=openreel_endpoint or app_cfg.openreel_endpoint,
    )
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(format_studio_check(report))
    return 0 if report.get("core_ready") else 1


def _run_audit_audio_cmd(media_path: str, qc_out: str | None = None) -> int:
    from ..core.audio_qc import audit_media_audio

    media_p = Path(media_path).resolve()
    if not media_p.is_file():
        print(f"❌ Media file not found: {media_p}", file=sys.stderr)
        return 1
    png_out = Path(qc_out).resolve() if qc_out else media_p.with_name(f"audio_qc_{media_p.stem}.png")
    report = audit_media_audio(media_p, output_png=png_out)
    met = report["metrics"]
    print(f"\n🎛️  Audio QC Report: {media_p.name}")
    print("=" * 70)
    print(
        f"  Score      : {report['score']}/100 ({report['verdict']})\n"
        f"  Loudness   : {met['integrated_lufs']:.2f} LUFS | True Peak: {met['true_peak_dbtp']:.2f} dBTP | Dur: {met['duration_s']:.2f}s\n"
        f"  Bands (%)  : {met['bands_pct']}\n"
        f"  QC Sheet   : {report.get('qc_png')}"
    )
    for iss in report["issues"]:
        print(f"  [{iss['severity'].upper()}] {iss['code']}: {iss['detail']}")
    print("=" * 70 + "\n")
    return 0 if report["status"] != "fail" else 2


def _run_photo_enhancer_cmd(args, footage_path: Path) -> int:
    from ..core.photo_enhancer import enhance_photo_collection

    app_cfg = get_config()
    out_dir = Path(args.output).resolve() if args.output else (app_cfg.output_dir / "photos" / footage_path.name)
    lut_val = None if (args.lut and args.lut.lower() == "none") else args.lut
    use_categorize = bool(args.categorize or (args.grade and args.grade.lower() == "auto"))
    use_smart_cull = bool(args.smart_cull or use_categorize)
    grade_val = args.grade or ("auto" if use_categorize else "warm_cinema")
    print("\n" + "=" * 72)
    print("📸 Launching Videofy Lightroom Photo Enhancer & Carousel Engine")
    print(f"📂 Source Folder     : {footage_path}")
    print(f"🎯 Output Directory  : {out_dir}")
    print(f"🎨 Film Grade / LUT  : {grade_val} (LUT: {lut_val or 'None'})")
    print(f"🧠 Smart Culling     : {'ENABLED' if use_smart_cull else 'DISABLED'}")
    print(f"🗂️ Scene Categorize  : {'ENABLED (Per-Category Auto-Grade)' if use_categorize else 'DISABLED'}")
    print(f"🖼️ Carousel Format   : {args.carousel_aspect} [{args.carousel_style}] (limit={args.carousel_limit})")
    print("=" * 72 + "\n")
    manifest = enhance_photo_collection(
        footage_dir=footage_path,
        output_dir=out_dir,
        grade=grade_val,
        lut_name=lut_val,
        carousel=True,
        carousel_aspect=args.carousel_aspect,
        carousel_style=args.carousel_style,
        carousel_limit=args.carousel_limit,
        title=args.title,
        subtitle=args.subtitle,
        handle=args.handle if args.handle is not None else app_cfg.default_handle,
        extract_video_stills=bool(args.extract_stills),
        qc_sheet_path=Path(args.qc).resolve() if args.qc else None,
        smart_cull=use_smart_cull,
        categorize=use_categorize,
    )
    exif_prof = manifest.get("exif_collection_profile", {})
    if exif_prof:
        print(
            f"📷 EXIF Telemetry    : Camera={exif_prof.get('primary_camera') or 'N/A'} | "
            f"Span={exif_prof.get('date_span') or 'N/A'}"
        )
        print(f"🔭 Optical Lenses    : {exif_prof.get('optical_lenses', {})}")
        print(f"☀️ EXIF Light Meter  : {exif_prof.get('light_meter_buckets', {})}")
    cull_info = manifest.get("culling_summary", {})
    if use_smart_cull and cull_info:
        total_rej = (
            cull_info.get("rejected_blurry", 0)
            + cull_info.get("rejected_exposure", 0)
            + cull_info.get("rejected_utility_doc", 0)
        )
        print(
            f"🧹 Smart Culling     : {cull_info.get('total_scanned', 0)} scanned -> "
            f"{cull_info.get('selected_keepers', 0)} keepers | "
            f"{cull_info.get('burst_alternates', 0)} burst alternates | "
            f"{total_rej} rejects ({cull_info.get('rejected_utility_doc', 0)} utility/doc)"
        )
    for c_key, c_meta in manifest.get("categories", {}).items():
        print(
            f"🗂️ Category [{c_key}] : {c_meta['count']} photo(s) | "
            f"LUT: {c_meta.get('recommended_lut')} | Shade: {c_meta.get('shading_profile')} | "
            f"Grade: {c_meta['recommended_grade']}"
        )
    for s_id, s_meta in manifest.get("instagram_series", {}).items():
        print(
            f"📱 IG Series [{s_id}] : {s_meta['total_masters']} masters | "
            f"{s_meta['total_carousel_slides']} slides -> {s_meta['title']}"
        )
    if manifest.get("timeline_by_date"):
        print(f"📅 EXIF Timeline     : {manifest['timeline_by_date']}")
    print(f"✅ Upgraded Masters  : {manifest['total_photos_upgraded']} photos -> {manifest['masters_dir']}")
    if manifest["carousel_dir"]:
        print(f"✅ Social Carousel   : {len(manifest['carousel_slides'])} slides -> {manifest['carousel_dir']}")
    print(f"🔍 Before/After QC   : {manifest['qc_sheet']}\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the flat backward-compatible Videofy argument parser."""
    parser = argparse.ArgumentParser(
        prog="videofy",
        description=(
            "Videofy Engine CLI - Declarative, FFmpeg-based video production studio.\n\n"
            "Subcommands:\n"
            "  ui          Launch the local Dark Cinema NLE Studio web UI (alias: studio)\n"
            "  init        Scaffold a new v2 YAML project recipe or videofy.toml config\n"
            "  validate    Run preflight validation on one or more project recipes\n"
            "  plan        Inspect narrative beats, timing, and Cavalry cue exports\n"
            "  catalog     Score footage and export an annotated visual storyboard PNG\n"
            "  render      Render one or more recipes (final, --preview, or --openreel)\n"
            "  sync        Pull OpenReel Desktop timeline edits back into YAML\n"
            "  photos      Batch-enhance photos and generate 4:5 / 1:1 social carousels\n"
            "  doctor      Verify hardware encoders, FFmpeg HDR, TTS/Whisper, Cavalry & OpenReel\n"
            "  list        List presets, LUTs, music, SFX, storytelling concepts, or templates\n"
            "  cache       Inspect, prune, or clean .videofy_cache\n"
            "  config      Show resolved paths and active videofy.toml settings\n"
            "  version     Print Videofy version\n\n"
            "All legacy flags (--project, --footage, --studio-check, etc.) remain fully supported."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-c", "--config", "--project", dest="projects", type=str, nargs="+", default=None,
        help="Path to one or more declarative project recipe files (.yaml or .json)",
    )
    parser.add_argument(
        "--validate", "--dry-run", dest="dry_run", action="store_true",
        help="Validate project configuration, verify media paths and shot timings without rendering",
    )
    parser.add_argument(
        "--init-project", type=str, default=None, metavar="RECIPE_YAML",
        help="Scaffold a clean recipe_version: 2 starter YAML at RECIPE_YAML and exit",
    )
    parser.add_argument(
        "--init-config", type=str, nargs="?", const="videofy.toml", default=None, metavar="TOML_PATH",
        help="Write a starter videofy.toml configuration file and exit",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite existing files during scaffolding")
    parser.add_argument(
        "--finishing-package", type=str, default=None,
        help="Publish editable Drift stems and timeline manifest to this directory",
    )

    parser.add_argument(
        "-p", "--preset", choices=list(PRESETS.keys()), default=None,
        help="Video preset override (ad-hoc default: insta_catchy_reel)",
    )
    parser.add_argument("-f", "--footage", type=str, help="Path to folder containing raw video and photo footage")
    parser.add_argument("-o", "--output", type=str, help="Output deliverable MP4 path")
    parser.add_argument("--qc", type=str, default=None, help="Optional output path for visual QC contact sheet (.png)")

    parser.add_argument("--title", type=str, default=None, help="Main title for intro card")
    parser.add_argument("--subtitle", type=str, default=None, help="Subtitle for intro card")
    parser.add_argument("--outro-title", type=str, default=None, help="Title for outro CTA card")
    parser.add_argument("--outro-subtitle", type=str, default=None, help="Subtitle for outro CTA card")
    parser.add_argument("--handle", type=str, default=None, help="Creator social handle (e.g. @creator)")

    parser.add_argument("-d", "--duration", type=float, default=None, help="Target timeline max duration in seconds")
    parser.add_argument("--clip-duration", type=float, default=None, help="Length per video clip in seconds")
    parser.add_argument("--card-duration", type=float, default=None, help="Length per photo Polaroid card in seconds")
    parser.add_argument(
        "--aspect", choices=["9:16", "16:9", "1:1", "4:5"], default=None,
        help="Target aspect ratio (default: 16:9 for landscape, 9:16 for reels/portrait)",
    )

    parser.add_argument("--lut", type=str, default=None, help="3D LUT filename or 'none'")
    parser.add_argument(
        "--grade", type=str, default=None,
        help="Tone curve preset (summer_vibrant, culinary_warm, clean_landscape, moody_contrast, odyssey)",
    )
    parser.add_argument("--music", type=str, default=None, help="Background music filename (in bg_music/) or path")
    parser.add_argument("--sfx", type=str, default=None, help="SFX audio filename or path")

    parser.add_argument(
        "--accel", choices=["auto", "nvenc", "qsv", "videotoolbox", "vaapi", "cpu"], default="auto",
        help="GPU hardware acceleration encoder (default: auto)",
    )
    parser.add_argument("--beat-sync", action="store_true", help="Enable AI musical downbeat synchronization")
    parser.add_argument("--smart-crop", action="store_true", help="Enable AI subject/face tracking for 9:16 crop")
    parser.add_argument("--voiceover", type=str, default=None, help="Narrative script to synthesize via Qwen3-TTS")
    parser.add_argument("--voiceover-file", type=str, default=None, help="Text file containing voiceover script")
    parser.add_argument("--voiceover-speed", type=float, default=0.92, help="Voiceover speech tempo multiplier")
    parser.add_argument("--black-bars", action="store_true", help="Add cinematic top/bottom letterbox bars")
    parser.add_argument("--silence-trim", action="store_true", help="Automatically trim leading/trailing dead air")
    parser.add_argument("--scene-split", action="store_true", help="Automatically split multi-scene shots on cuts")
    parser.add_argument(
        "--platform-export", nargs="+", default=None,
        help="Export additional platform deliverables (e.g. youtube tiktok instagram_reels linkedin)",
    )
    parser.add_argument(
        "--enhance-photos", "--photos", dest="enhance_photos", action="store_true",
        help="Run automated Lightroom-style batch photo upgrade + social carousel generator",
    )
    parser.add_argument(
        "--carousel-style", choices=["gallery_matte", "ambient_blur", "full_bleed", "polaroid"],
        default="gallery_matte", help="Carousel framing layout style (default: gallery_matte)",
    )
    parser.add_argument(
        "--carousel-aspect", choices=["4:5", "1:1", "9:16", "16:9"], default="4:5",
        help="Carousel slide aspect ratio (default: 4:5 portrait)",
    )
    parser.add_argument("--carousel-limit", type=int, default=10, help="Maximum slides in the social carousel")
    parser.add_argument("--extract-stills", action="store_true", help="Extract hero stills from video clips")
    parser.add_argument("--categorize", action="store_true", help="Auto-classify photos by scene & apply matched grades")
    parser.add_argument("--smart-cull", action="store_true", help="Perceptual dHash burst de-dup and quality culling")

    parser.add_argument("--plan", action="store_true", help="Compile and report the story plan without rendering")
    parser.add_argument("--catalog", action="store_true", help="Analyze and rank footage without rendering")
    parser.add_argument("--catalog-limit", type=int, default=20, help="Maximum ranked footage rows printed by --catalog")
    parser.add_argument("--report-dir", type=str, default=None, help="Directory for story-plan and catalog JSON reports")
    parser.add_argument("--cavalry", action="store_true", help="Enable Cavalry motion graphics pipeline")
    parser.add_argument(
        "--cavalry-cues", nargs="?", const="", default=None, metavar="JSON_PATH",
        help="Export cavalry_cues.json and Cavalry JS bridge scripts without rendering",
    )
    parser.add_argument("--cavalry-cards", type=str, default=None, metavar="DIR", help="Directory of Cavalry alpha cards")
    parser.add_argument("--cavalry-trigger", action="store_true", help="POST cavalry_cues.json to Cavalry WebServer")
    parser.add_argument("--cavalry-url", type=str, default=None, help="Override Cavalry WebServer bridge URL")
    parser.add_argument("--cavalry-wait", type=float, default=None, metavar="SECONDS", help="Wait for Cavalry card export")
    parser.add_argument("--openreel", action="store_true", help="Stage rough-cut bundle and push to OpenReel Desktop MCP")
    parser.add_argument("--openreel-stage-only", action="store_true", help="Stage *_openreel/ bundle without pushing")
    parser.add_argument("--openreel-project", type=str, default=None, help="Override OpenReel target project name")
    parser.add_argument("--openreel-endpoint", type=str, default=None, help="Override ~/.openreel/mcp-endpoint.json path")
    parser.add_argument("--sync-openreel", action="store_true", help="Pull edited trims from OpenReel into .synced.yaml")
    parser.add_argument("--sync-openreel-in-place", action="store_true", help="Update recipe YAML in place (.bak backup)")
    parser.add_argument("--preview", action="store_true", help="Render fast half-resolution preview sidecar")
    parser.add_argument("--preview-voiceover", action="store_true", help="Include TTS generation in preview mode")
    parser.add_argument("--cache-dir", type=str, default=None, help="Persistent cache directory override")
    parser.add_argument("--no-segment-cache", action="store_true", help="Disable segment cache reuse")
    parser.add_argument("--cache-status", action="store_true", help="Show cache disk usage breakdown and exit")
    parser.add_argument(
        "--prune-cache", nargs="?", type=float, const=4.0, default=None, metavar="MAX_GB",
        help="Evict old cached segments via LRU down to MAX_GB and exit",
    )
    parser.add_argument(
        "--clean-partials", type=str, nargs="?", const=".", default=None, metavar="DIR",
        help="Sweep orphaned .partial staging files/directories in DIR and exit",
    )

    parser.add_argument("--list-presets", action="store_true", help="List all available presets and exit")
    parser.add_argument("--list-luts", action="store_true", help="List available 3D LUTs and exit")
    parser.add_argument("--list-templates", action="store_true", help="List reusable starter YAML templates and exit")
    parser.add_argument("--list-music", nargs="?", const="", default=None, help="List open-source music tracks")
    parser.add_argument("--list-sfx", nargs="?", const="", default=None, help="List open-source SFX items")
    parser.add_argument("--list-concepts", action="store_true", help="List narrative storytelling concepts")
    parser.add_argument("--concept", type=str, default=None, help="Inspect one storytelling concept by ID")
    parser.add_argument("--download-audio", action="store_true", help="Build/verify open-source audio library")
    parser.add_argument("--audit-audio", type=str, default=None, metavar="MEDIA_PATH", help="Run audio QC audit")
    parser.add_argument("--studio-check", action="store_true", help="Verify hardware, TTS, Cavalry, and OpenReel readiness")
    parser.add_argument("--json", action="store_true", help="Emit JSON output where supported")
    parser.add_argument("--info", action="store_true", help="Display system hardware acceleration details and exit")
    parser.add_argument("--version", action="store_true", help="Show Videofy version and exit")
    return parser


def _dispatch_subcommand(argv: Sequence[str]) -> int:
    cmd = argv[0]
    rest = list(argv[1:])

    if cmd in {"ui", "studio"}:
        sp = argparse.ArgumentParser(
            prog=f"videofy {cmd}",
            description="Launch the local Videofy Studio UI (Visual Storyboard, OpenReel Bridge & Render Console)",
        )
        sp.add_argument("--project", "-c", type=str, default=None, help="Initial YAML recipe to open in the studio")
        sp.add_argument("--host", type=str, default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
        sp.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
        sp.add_argument("--app", dest="app_mode", action="store_true", help="Open in a borderless Chrome/Edge app window")
        sp.add_argument("--no-open", action="store_true", help="Start the server without opening a browser window")
        ns = sp.parse_args(rest)
        try:
            from ..ui.server import serve_studio
        except ImportError as exc:
            print(
                f"❌ Videofy Studio UI requires optional web dependencies ({exc}).\n"
                '   Install them with: python -m pip install -e ".[ui]"',
                file=sys.stderr,
            )
            return 1
        return serve_studio(
            host=ns.host,
            port=ns.port,
            open_browser=not ns.no_open,
            app_mode=bool(ns.app_mode),
            initial_project=ns.project,
        )

    if cmd == "version":
        print(f"videofy {__version__}")
        return 0

    if cmd == "info":
        print_system_info()
        return 0

    if cmd == "config":
        sp = argparse.ArgumentParser(prog="videofy config", description="Show resolved Videofy configuration")
        sp.add_argument("--json", action="store_true", help="Emit configuration as JSON")
        sp.add_argument("--init", nargs="?", const="videofy.toml", default=None, metavar="PATH", help="Write starter videofy.toml")
        sp.add_argument("--handle", type=str, default="", help="Default creator handle for --init")
        sp.add_argument("--force", action="store_true", help="Overwrite existing config file")
        ns = sp.parse_args(rest)
        if ns.init:
            created = init_workspace_config(ns.init, handle=ns.handle, overwrite=ns.force)
            print(f"Created Videofy config: {created}")
            return 0
        cfg_dict = get_config().as_dict()
        if ns.json:
            print(json.dumps(cfg_dict, indent=2))
        else:
            print("\n⚙️  Active Videofy Configuration:")
            print("=" * 70)
            for key, val in cfg_dict.items():
                print(f"  • {key:<22} : {val if val not in (None, '') else '(unset)'}")
            print("=" * 70 + "\n")
        return 0

    if cmd == "doctor":
        sp = argparse.ArgumentParser(prog="videofy doctor", description="Verify studio toolchain and companion apps")
        sp.add_argument("--cavalry-url", type=str, default=None)
        sp.add_argument("--openreel-endpoint", type=str, default=None)
        sp.add_argument("--json", action="store_true")
        ns = sp.parse_args(rest)
        return _run_studio_check_cmd(
            cavalry_url=ns.cavalry_url,
            openreel_endpoint=ns.openreel_endpoint,
            as_json=ns.json,
        )

    if cmd == "list":
        sp = argparse.ArgumentParser(prog="videofy list", description="Inspect built-in presets, LUTs, audio, and templates")
        sp.add_argument("kind", choices=["presets", "luts", "music", "sfx", "concepts", "templates"])
        sp.add_argument("--category", type=str, default=None, help="Filter music or sfx by category")
        sp.add_argument("--id", dest="concept_id", type=str, default=None, help="Inspect a single concept ID")
        ns = sp.parse_args(rest)
        if ns.kind == "presets":
            print_presets()
        elif ns.kind == "luts":
            print_luts()
        elif ns.kind == "music":
            print_music(category=ns.category)
        elif ns.kind == "sfx":
            print_sfx(category=ns.category)
        elif ns.kind == "concepts":
            print_concepts(concept_id=ns.concept_id)
        elif ns.kind == "templates":
            print_templates()
        return 0

    if cmd == "cache":
        sp = argparse.ArgumentParser(prog="videofy cache", description="Manage .videofy_cache")
        sp.add_argument("action", choices=["status", "prune", "clean-partials"])
        sp.add_argument("--cache-dir", type=str, default=None)
        sp.add_argument("--max-gb", type=float, default=4.0)
        sp.add_argument("--dir", dest="target_dir", type=str, default=".")
        ns = sp.parse_args(rest)
        target_cache = Path(ns.cache_dir).resolve() if ns.cache_dir else get_config().cache_dir
        if ns.action == "status":
            return _run_flat_cli(["--cache-status", "--cache-dir", str(target_cache)])
        if ns.action == "prune":
            return _run_flat_cli(["--prune-cache", str(ns.max_gb), "--cache-dir", str(target_cache)])
        return _run_flat_cli(["--clean-partials", ns.target_dir])

    if cmd == "audit-audio":
        sp = argparse.ArgumentParser(prog="videofy audit-audio", description="Audit audio loudness, peak, EQ, and cuts")
        sp.add_argument("media_path", type=str)
        sp.add_argument("--qc", type=str, default=None)
        ns = sp.parse_args(rest)
        return _run_audit_audio_cmd(ns.media_path, ns.qc)

    if cmd == "init":
        sp = argparse.ArgumentParser(
            prog="videofy init",
            description="Scaffold a valid recipe_version: 2 project YAML or workspace videofy.toml",
        )
        sp.add_argument("--name", type=str, default=None, help="Human-readable project name")
        sp.add_argument("-f", "--footage", type=str, default="raw_footage/my_trip", help="Footage directory path")
        sp.add_argument("-o", "--output", type=str, required=True, help="Output recipe YAML path (or videofy.toml with --config)")
        sp.add_argument("--video-output", type=str, default=None, help="Target rendered MP4 output path inside the recipe")
        sp.add_argument("-p", "--preset", choices=list(PRESETS.keys()), default="cinematic_landscape")
        sp.add_argument("--aspect", choices=["16:9", "9:16", "1:1", "4:5"], default=None)
        sp.add_argument("--grade", type=str, default="clean_landscape")
        sp.add_argument("--title", type=str, default=None)
        sp.add_argument("--subtitle", type=str, default="A Personal Visual Story")
        sp.add_argument("--handle", type=str, default=None)
        sp.add_argument("--music", type=str, default=None)
        sp.add_argument("--sfx", type=str, default=None)
        sp.add_argument("--duration", type=int, default=60)
        sp.add_argument("--config", dest="is_config", action="store_true", help="Write a videofy.toml instead of a recipe")
        sp.add_argument("--force", action="store_true", help="Overwrite existing target file")
        ns = sp.parse_args(rest)
        if ns.is_config:
            created = init_workspace_config(ns.output, handle=ns.handle or "", overwrite=ns.force)
            print(f"✅ Created workspace config: {created}")
            return 0
        proj_name = ns.name or Path(ns.output).stem.replace("_", " ").title()
        recipe = scaffold_project_recipe(
            name=proj_name,
            footage_dir=ns.footage,
            output_file=ns.video_output,
            preset=ns.preset,
            aspect=ns.aspect,
            grade=ns.grade,
            title=ns.title,
            subtitle=ns.subtitle,
            handle=ns.handle,
            music=ns.music,
            sfx=ns.sfx,
            target_duration=ns.duration,
        )
        created = write_project_recipe(ns.output, recipe, overwrite=ns.force)
        print(f"✅ Created recipe_version 2 project: {created}")
        return 0

    if cmd == "validate":
        sp = argparse.ArgumentParser(prog="videofy validate", description="Validate one or more project recipes")
        sp.add_argument("recipes", nargs="+", help="Project recipe YAML/JSON path(s) or glob(s)")
        ns = sp.parse_args(rest)
        return _run_flat_cli(["--project", *ns.recipes, "--validate"])

    if cmd == "plan":
        sp = argparse.ArgumentParser(prog="videofy plan", description="Inspect story beats and timing")
        sp.add_argument("recipes", nargs="+")
        ns, extra = sp.parse_known_args(rest)
        return _run_flat_cli(["--project", *ns.recipes, "--plan", *extra])

    if cmd == "talk-plan":
        from ..core.talking_head import _slugify, propose_talking_head_edit_plan
        from ..integrations.hyperframes import export_hyperframes_cues

        sp = argparse.ArgumentParser(
            prog="videofy talk-plan",
            description="Transcribe A-roll with Whisper, cut silence/retakes, and generate a 9:16 edit_plan.yaml",
        )
        sp.add_argument("source", help="Topic footage directory (e.g. raw_footage/talking_head/my_topic) or A-roll video")
        sp.add_argument("-o", "--output", type=str, default=None, help="Output recipe YAML (default: projects/talking_head/<slug>.yaml)")
        sp.add_argument("--a-roll", type=str, default=None, help="Explicit A-roll video filename inside the footage folder")
        sp.add_argument("--title", type=str, default=None, help="Reel title")
        sp.add_argument("--subtitle", type=str, default=None, help="Reel subtitle / context tag")
        sp.add_argument("--music", type=str, default="lofi_midnight_study.mp3", help="Subtle background music track")
        sp.add_argument("--grade", type=str, default="talking_head_studio", help="Color grade preset (default: talking_head_studio)")
        sp.add_argument("--handle", type=str, default=None, help="Creator social handle")
        sp.add_argument("--duration", type=int, default=60, help="Target duration in seconds (45-90s)")
        sp.add_argument("--pause-threshold", type=float, default=0.45, help="Pause gap (seconds) to trigger jump-cut split")
        sp.add_argument("--punch-zoom", type=float, default=1.24, help="Alternating jump-cut punch-in zoom factor")
        sp.add_argument("--no-punch-in", action="store_true", help="Disable alternating punch-in zoom")
        sp.add_argument("--no-retake-detection", action="store_true", help="Keep repeated takes instead of auto-dropping")
        sp.add_argument("--no-whisper", action="store_true", help="Skip Whisper ASR and scaffold a starter plan immediately")
        sp.add_argument("--whisper-model", type=str, default="base", help="faster-whisper model size (tiny/base/small/medium)")
        sp.add_argument("--export-hyperframes", action="store_true", help="Also write hyperframes_cues.json immediately")
        ns = sp.parse_args(rest)

        src_path = Path(ns.source).resolve()
        slug = _slugify(ns.title or (src_path.stem if src_path.is_file() else src_path.name))
        out_yaml = Path(ns.output) if ns.output else (get_config().projects_dir / "talking_head" / f"{slug}.yaml")
        recipe = propose_talking_head_edit_plan(
            src_path,
            output_recipe_path=out_yaml,
            a_roll=ns.a_roll,
            title=ns.title,
            subtitle=ns.subtitle,
            music=ns.music,
            handle=ns.handle,
            grade=ns.grade,
            target_duration=ns.duration,
            pause_threshold_s=ns.pause_threshold,
            retake_detection=not ns.no_retake_detection,
            auto_punch_in=not ns.no_punch_in,
            punch_zoom=ns.punch_zoom,
            use_whisper=not ns.no_whisper,
            whisper_model=ns.whisper_model,
            cache_dir=get_config().cache_dir,
        )
        written = recipe.get("_written_path", str(out_yaml))
        ac = recipe.get("auto_cut", {})
        print(f"\n✅ Generated 9:16 Talking-Head Edit Plan: {written}")
        print(
            f"   • A-Roll        : {recipe['a_roll']} "
            f"({ac.get('raw_duration_s', 0):.1f}s raw -> {ac.get('edited_duration_s', 0):.1f}s cleaned)"
        )
        print(
            f"   • Kept Segments : {len(recipe.get('segments', []))} | "
            f"Dropped Retakes/Fillers: {ac.get('removed_takes_count', 0)}"
        )
        print(
            f"   • B-Roll/Slides : {len(recipe.get('b_roll_inserts', []))} | "
            f"Callouts: {len(recipe.get('callouts', []))}"
        )
        if ns.export_hyperframes:
            recipe["_project_dir"] = str(Path(written).parent)
            exp = export_hyperframes_cues(recipe, timeline_duration=ac.get("edited_duration_s"))
            print(f"   • Hyperframes   : {exp['cues_file']} ({exp['cue_count']} cue(s))")
        print(f"   👉 Review for 60s, then preview: python render_template.py --project \"{written}\" --preview\n")
        return 0

    if cmd == "catalog":
        sp = argparse.ArgumentParser(prog="videofy catalog", description="Score footage and export storyboard sheet")
        sp.add_argument("target", help="Recipe YAML file OR raw footage directory")
        ns, extra = sp.parse_known_args(rest)
        target_p = Path(ns.target)
        if target_p.suffix.lower() in {".yaml", ".yml", ".json"}:
            return _run_flat_cli(["--project", ns.target, "--catalog", *extra])
        return _run_flat_cli(["--footage", ns.target, "--catalog", *extra])

    if cmd == "render":
        sp = argparse.ArgumentParser(prog="videofy render", description="Render one or more project recipes")
        sp.add_argument("recipes", nargs="+")
        ns, extra = sp.parse_known_args(rest)
        return _run_flat_cli(["--project", *ns.recipes, *extra])

    if cmd == "sync":
        sp = argparse.ArgumentParser(prog="videofy sync", description="Sync edits from OpenReel Desktop back into YAML")
        sp.add_argument("recipe")
        sp.add_argument("--in-place", action="store_true")
        sp.add_argument("--openreel-endpoint", type=str, default=None)
        ns = sp.parse_args(rest)
        flag = "--sync-openreel-in-place" if ns.in_place else "--sync-openreel"
        forwarded = ["--project", ns.recipe, flag]
        if ns.openreel_endpoint:
            forwarded.extend(["--openreel-endpoint", ns.openreel_endpoint])
        return _run_flat_cli(forwarded)

    if cmd == "photos":
        sp = argparse.ArgumentParser(prog="videofy photos", description="Enhance photos & generate social carousels")
        sp.add_argument("footage_dir")
        ns, extra = sp.parse_known_args(rest)
        return _run_flat_cli(["--footage", ns.footage_dir, "--enhance-photos", *extra])

    return 2


def _run_flat_cli(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    app_cfg = get_config()

    if args.version:
        print(f"videofy {__version__}")
        return 0

    if args.init_config is not None:
        created = init_workspace_config(
            args.init_config,
            handle=args.handle or "",
            overwrite=bool(args.force),
        )
        print(f"✅ Created workspace config: {created}")
        return 0

    if args.init_project:
        footage_arg = args.footage or "raw_footage/my_trip"
        proj_name = args.title or Path(args.init_project).stem.replace("_", " ").title()
        recipe = scaffold_project_recipe(
            name=proj_name,
            footage_dir=footage_arg,
            output_file=args.output,
            preset=args.preset or "cinematic_landscape",
            aspect=args.aspect,
            grade=args.grade or "clean_landscape",
            title=args.title,
            subtitle=args.subtitle or "A Personal Visual Story",
            handle=args.handle,
            music=args.music,
            sfx=args.sfx,
            target_duration=int(args.duration or 60),
        )
        created = write_project_recipe(args.init_project, recipe, overwrite=bool(args.force))
        print(f"✅ Created recipe_version 2 project: {created}")
        return 0

    if args.studio_check:
        return _run_studio_check_cmd(
            cavalry_url=getattr(args, "cavalry_url", None),
            openreel_endpoint=getattr(args, "openreel_endpoint", None),
            as_json=bool(getattr(args, "json", False)),
        )

    if args.info:
        print_system_info()
        return 0

    if args.cache_status:
        target_cache = Path(args.cache_dir).resolve() if args.cache_dir else app_cfg.cache_dir
        info = inspect_cache(target_cache)
        gb = info["total_bytes"] / (1024 ** 3)
        print(f"\n📦 Videofy Cache Status: {info['root']}")
        print("=" * 70)
        print(f"  • Total Files : {info['total_files']} ({gb:.2f} GB, {info['partial_files']} partial)")
        for bname, binfo in info["buckets"].items():
            bgb = binfo["bytes"] / (1024 ** 2)
            print(f"  • {bname:<11} : {binfo['files']} files ({bgb:.1f} MB)")
        print("=" * 70 + "\n")
        return 0

    if args.prune_cache is not None:
        target_cache = Path(args.cache_dir).resolve() if args.cache_dir else app_cfg.cache_dir
        res = prune_cache(target_cache, max_gb=args.prune_cache, remove_partials=True)
        print(
            f"\n🧹 Pruned cache '{target_cache}': removed {res['removed_files']} file(s) "
            f"({res['freed_bytes'] / (1024 ** 2):.1f} MB freed), "
            f"{res['remaining_files']} file(s) remaining ({res['remaining_bytes'] / (1024 ** 3):.2f} GB).\n"
        )
        return 0

    if args.clean_partials is not None:
        target_dir = Path(args.clean_partials).resolve()
        res = sweep_stale_partials(target_dir, max_age_hours=0.0)
        print(
            f"\n🧹 Swept orphaned partials in '{target_dir}': "
            f"{res['removed_files']} file(s), {res['removed_dirs']} dir(s) "
            f"({res['freed_bytes'] / (1024 ** 2):.1f} MB freed).\n"
        )
        return 0

    if args.list_presets:
        print_presets()
        return 0

    if args.list_templates:
        print_templates()
        return 0

    if args.list_concepts:
        print_concepts()
        return 0

    if args.concept is not None:
        print_concepts(concept_id=args.concept)
        return 0

    if args.list_luts:
        print_luts()
        return 0

    if args.list_music is not None:
        print_music(category=args.list_music if args.list_music else None)
        return 0

    if args.list_sfx is not None:
        print_sfx(category=args.list_sfx if args.list_sfx else None)
        return 0

    if args.download_audio:
        builder = WORKSPACE_ROOT / "scripts" / "audio" / "download_audio_library.py"
        if not builder.is_file():
            builder = WORKSPACE_ROOT / "download_audio_library.py"
        if not builder.is_file():
            print(f"❌ Audio library builder not found at {builder}", file=sys.stderr)
            return 1
        print("\n🚀 Executing Automated Open-Source Audio Library Builder...")
        subprocess.run([sys.executable, str(builder)], check=True)  # nosec B603
        return 0

    if getattr(args, "audit_audio", None):
        return _run_audit_audio_cmd(args.audit_audio, args.qc)

    # 1. Project Recipe Execution Mode
    if args.projects:
        failures = 0
        for proj_pattern in args.projects:
            matched = expand_project_paths(proj_pattern)
            if not matched:
                print(f"❌ No project recipes matched '{proj_pattern}'", file=sys.stderr)
                failures += 1
                continue
            for proj_path in matched:
                try:
                    cfg = load_project_file(proj_path)
                    if getattr(args, "cavalry", False) and not cfg.get("cavalry"):
                        cfg["cavalry"] = True
                    is_valid = validate_project(cfg)
                    if not is_valid:
                        failures += 1
                    elif getattr(args, "sync_openreel", False) or getattr(args, "sync_openreel_in_place", False):
                        from ..integrations.openreel import sync_openreel_to_project

                        synced = sync_openreel_to_project(
                            proj_path,
                            endpoint_file=getattr(args, "openreel_endpoint", None) or app_cfg.openreel_endpoint,
                            in_place=bool(getattr(args, "sync_openreel_in_place", False)),
                        )
                        print(
                            f"🔄 OpenReel Sync    : {synced['synced_clips']} clip(s) -> "
                            f"{synced['synced_shots']} shot(s) saved to {synced['project_yaml']}"
                        )
                        if synced.get("backup_yaml"):
                            print(f"   Backup saved    : {synced['backup_yaml']}")
                    elif args.plan or args.catalog or getattr(args, "cavalry_cues", None) is not None:
                        inspect_project_workflow(cfg, args)
                    elif not args.dry_run:
                        render_project(cfg, args)
                except Exception as exc:
                    print(f"❌ Failed processing project '{proj_path}': {exc}", file=sys.stderr)
                    traceback.print_exc()
                    failures += 1
        return 1 if failures else 0

    # 2. Ad-hoc CLI Flags Execution Mode
    explicit_preset = args.preset
    args.preset = args.preset or "insta_catchy_reel"
    if args.plan:
        parser.error("--plan requires --project recipe mode")
    if not args.footage:
        parser.error("Must supply either a subcommand (e.g. `videofy init`), --project <recipe.yaml>, or --footage <dir>.")

    footage_path = Path(args.footage).resolve()
    if not footage_path.is_dir():
        print(f"❌ Error: Footage folder '{footage_path}' does not exist.", file=sys.stderr)
        return 1

    if args.catalog:
        adhoc_cfg = {
            "aspect": args.aspect or ("16:9" if args.preset == "cinematic_landscape" else "9:16"),
            "clip_duration": args.clip_duration or 5.0,
            "title": args.title or "",
        }
        cache_dir = Path(args.cache_dir).resolve() if args.cache_dir else app_cfg.cache_dir
        rep_dir = Path(args.report_dir).resolve() if args.report_dir else None
        _run_catalog_report(
            footage_dir=footage_path,
            cfg=adhoc_cfg,
            cache_dir=cache_dir,
            limit=args.catalog_limit,
            qc_arg=args.qc,
            report_dir=rep_dir,
            stem=footage_path.name,
            default_sheet_dir=cache_dir / "catalogs",
        )
        return 0

    if args.enhance_photos and not explicit_preset:
        return _run_photo_enhancer_cmd(args, footage_path)

    if not args.output:
        stem = footage_path.name.lower().replace(" ", "_")
        args.output = str(app_cfg.output_dir / f"{stem}_{args.preset}.mp4")

    output_path = Path(args.output).resolve()
    qc_path = Path(args.qc).resolve() if args.qc else None
    is_preview = bool(getattr(args, "preview", False))
    if is_preview:
        output_path = preview_output_path(output_path)
        qc_path = None

    kwargs = {
        "footage_dir": footage_path,
        "output_file": output_path,
        "qc_file": qc_path,
        "preview": is_preview,
        "preview_voiceover": bool(getattr(args, "preview_voiceover", False)),
        "cache_dir": Path(getattr(args, "cache_dir", None) or app_cfg.cache_dir),
        "use_segment_cache": not bool(getattr(args, "no_segment_cache", False)),
        "accel": args.accel if args.accel != "auto" else app_cfg.default_accel,
    }
    if getattr(args, "finishing_package", None):
        kwargs["finishing_package_dir"] = Path(args.finishing_package).resolve()
    if args.title is not None:
        kwargs["title"] = args.title
    if args.subtitle is not None:
        kwargs["subtitle"] = args.subtitle
    if args.outro_title is not None:
        kwargs["outro_title"] = args.outro_title
    if args.outro_subtitle is not None:
        kwargs["outro_subtitle"] = args.outro_subtitle
    if args.handle is not None:
        kwargs["handle"] = args.handle
    elif app_cfg.default_handle:
        kwargs["handle"] = app_cfg.default_handle
    if args.duration is not None:
        kwargs["max_duration"] = args.duration
    if args.clip_duration is not None:
        kwargs["video_clip_duration"] = args.clip_duration
    if args.card_duration is not None and args.preset == "insta_catchy_reel":
        kwargs["photo_card_duration"] = args.card_duration
    if args.lut is not None:
        kwargs["lut_name"] = None if args.lut.lower() == "none" else args.lut
    if args.grade is not None:
        kwargs["grade_preset"] = args.grade
    if args.music is not None:
        kwargs["music_track"] = args.music
    if args.sfx is not None:
        kwargs["sfx_track"] = args.sfx
    if args.beat_sync:
        kwargs["beat_sync"] = True
    if args.smart_crop:
        kwargs["smart_crop"] = True
    if args.black_bars:
        kwargs["black_bars"] = True
    if args.silence_trim:
        kwargs["silence_trim"] = True
    if args.scene_split:
        kwargs["scene_split"] = True
    if args.aspect is not None:
        kwargs["aspect"] = args.aspect
    if getattr(args, "cavalry", False):
        kwargs["cavalry"] = True
    if getattr(args, "cavalry_cards", None):
        kwargs["cavalry_cards_dir"] = args.cavalry_cards

    voiceover_text = args.voiceover
    if args.voiceover_file:
        p_vf = Path(args.voiceover_file).resolve()
        if not p_vf.is_file():
            print(f"❌ Error: Voiceover file '{p_vf}' does not exist.", file=sys.stderr)
            return 1
        voiceover_text = p_vf.read_text(encoding="utf-8").strip()
    if voiceover_text:
        kwargs["voiceover_text"] = voiceover_text
        kwargs["voiceover_speed"] = args.voiceover_speed

    print("\n" + "=" * 70)
    print(f"🚀 Launching Videofy Engine: [{args.preset}]")
    print(f"📂 Footage Directory : {footage_path}")
    print(f"🎯 Output Deliverable: {output_path}")
    print(f"⚡ Acceleration Mode : {kwargs['accel'].upper()}")
    if args.beat_sync:
        print("🎵 AI Beat Sync     : ENABLED")
    if args.smart_crop:
        print("🎯 AI Smart Crop    : ENABLED")
    if voiceover_text:
        print(f"🎙️ Cloned Voiceover : ENABLED ({len(voiceover_text)} chars, speed={args.voiceover_speed:.2f}x)")
    if qc_path:
        print(f"🔍 Visual QC Sheet   : {qc_path}")
    print("=" * 70 + "\n")

    render_fn = PRESETS[args.preset]
    try:
        run_render_transaction(render_fn, kwargs, output_path)
        if args.platform_export:
            from ..core.platform_export import run_platform_exports

            exports = run_platform_exports(
                output_path,
                args.platform_export,
                base_dir=output_path.parent,
                accel=kwargs["accel"],
                preview=is_preview,
                smart_crop=bool(args.smart_crop),
            )
            for exp in exports:
                print(f"📱 Platform Export   : [{exp['platform']}] -> {exp['output_file']} ({exp['resolution']})")
        print("\n" + "🎉" * 3 + f" Render Completed Successfully! Output: {output_path}\n")
        return 0
    except Exception as exc:
        print(f"\n❌ Pipeline failed: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for both ``videofy`` console script and ``render_template.py``."""
    _configure_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in SUBCOMMANDS:
        return _dispatch_subcommand(raw_argv)
    return _run_flat_cli(raw_argv)
