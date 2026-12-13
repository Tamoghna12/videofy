"""Core application orchestration for declarative recipes, inspection, and atomic rendering."""

from __future__ import annotations

import glob
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

import yaml

from ..config import REPO_ROOT, get_config
from ..core.render_cache import sweep_stale_partials
from ..presets import PRESETS


WORKSPACE_ROOT = REPO_ROOT

PRESET_DESCRIPTIONS = {
    "insta_catchy_reel": (
        "9:16 Portrait Reel - Live video + Polaroid photo snaps with shutter flashes, "
        "gold progress bar, dynamic lower-thirds, upbeat music, and optional AI beat-sync."
    ),
    "cinematic_landscape": (
        "16:9 Widescreen - Film-look color grading (Kodak 2383), cinematic title cards, "
        "gentle Ken Burns push-in, and orchestral soundtrack."
    ),
    "cinematic_portrait_reel": (
        "9:16 Portrait Reel - Cinematic black frames on top & bottom, kinetic word-highlighted "
        "spoken subtitles, smooth fades, and film tone curves."
    ),
    "talking_head_reel": (
        "9:16 Talking-Head Reel - Whisper jump-cut silence & retake removal, 115% punch-ins, "
        "B-roll/slide overlays, Hyperframes motion graphics, safe-zone kinetic captions, and -14 LUFS voice mastering."
    ),
    "photo_trendy_reel": (
        "9:16 Portrait Reel - Fast beat-synced cuts across still photos, camera shutter flashes, "
        "Ken Burns drift, film curves, and gold progress bar."
    ),
    "lifestyle_vlog": (
        "9:16 Portrait - Warm culinary tone curve, relaxed pacing, subtle captions, "
        "and chill lo-fi/piano vibes."
    ),
    "fast_cuts_short": (
        "9:16 Portrait - 15-20s rapid-fire TikTok/Shorts micro-reel, beat drops, "
        "fast cuts, and punchy typography."
    ),
}


def load_project_file(project_path: Path | str) -> dict[str, Any]:
    """Parse a YAML or JSON project recipe file."""
    p = Path(project_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Project recipe file not found: {p}")

    with open(p, "r", encoding="utf-8") as f:
        if p.suffix.lower() == ".json":
            data = json.load(f)
        else:
            data = yaml.safe_load(f)

    if not isinstance(data, dict):
        raise ValueError(f"Invalid recipe format in {p}: expected dictionary/mapping")

    data["_project_dir"] = p.parent
    data["_project_path"] = p
    return data


def resolve_project_path(path_val: str | Path | None, base_dir: Path | None = None) -> Path | None:
    """Resolve paths relative to ``base_dir``, active workspace root, or repository root."""
    if not path_val:
        return None
    p = Path(path_val).expanduser()
    if p.is_absolute():
        return p
    if base_dir and (base_dir / p).exists():
        return (base_dir / p).resolve()
    ws_root = get_config().workspace_root
    if (ws_root / p).exists():
        return (ws_root / p).resolve()
    if (WORKSPACE_ROOT / p).exists():
        return (WORKSPACE_ROOT / p).resolve()
    return (ws_root / p).resolve()


def expand_project_paths(pattern: str | Path) -> list[Path]:
    """Expand a relative or absolute project path or glob cross-platform."""
    expanded = str(Path(pattern).expanduser())
    if glob.has_magic(expanded):
        base_pattern = expanded if Path(expanded).is_absolute() else str(Path.cwd() / expanded)
        return [Path(match) for match in sorted(glob.glob(base_pattern))]
    return [Path(expanded)]


def validate_project(cfg: dict[str, Any]) -> bool:
    """Validate a recipe and print an operator-friendly preflight report."""
    print(f"\n📋 Validating Project Recipe: {cfg.get('name', cfg.get('_project_path', 'Unnamed'))}")
    print("=" * 70)
    preset = cfg.get("preset", "cinematic_landscape")
    print(f"  • Preset           : {preset}")
    footage_dir = resolve_project_path(cfg.get("footage_dir") or cfg.get("footage"), cfg.get("_project_dir"))
    print(f"  • Footage Directory: {footage_dir} {'✅' if footage_dir and footage_dir.exists() else '❌ (Not Found)'}")
    output_file = resolve_project_path(cfg.get("output_file") or cfg.get("output"), cfg.get("_project_dir"))
    print(f"  • Deliverable Path : {output_file}")

    from ..core.project_validation import validate_recipe

    report = validate_recipe(cfg, PRESETS.keys(), resolve_project_path)
    for issue in report.errors:
        location = f" [{issue.field}]" if issue.field else ""
        print(f"  ❌ {issue.code}{location}: {issue.message}")
    for issue in report.warnings:
        location = f" [{issue.field}]" if issue.field else ""
        print(f"  ⚠️ {issue.code}{location}: {issue.message}")

    print("=" * 70)
    state = "PASSED" if report.valid else f"FAILED ({len(report.errors)} error(s))"
    print(f"Validation {state}\n")
    return report.valid


def verify_render_result(result: Any, output_file: Path | str) -> Any:
    """Enforce the post-render contract shared by every preset."""
    output_path = Path(output_file)
    if not output_path.is_file() or output_path.stat().st_size <= 0:
        raise RuntimeError(f"Renderer did not produce a non-empty output: {output_path}")
    if isinstance(result, dict):
        qc_validation = result.get("qc_validation")
        if isinstance(qc_validation, dict) and not qc_validation.get("valid", False):
            raise RuntimeError(
                f"Rendered deliverable failed QC: {qc_validation.get('reason', 'unknown reason')}"
            )
    return result


def _safe_replace(src: Path, dst: Path, retries: int = 20, delay: float = 0.25) -> None:
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay)


def _safe_unlink(path: Path, retries: int = 10, delay: float = 0.2) -> None:
    for attempt in range(retries):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == retries - 1:
                break
            time.sleep(delay)


def run_render_transaction(render_fn, kwargs: dict[str, Any], output_file: Path | str):
    """Render to a same-filesystem staging file and publish atomically after QC."""
    final_output = Path(output_file)
    final_output.parent.mkdir(parents=True, exist_ok=True)
    sweep_stale_partials(final_output.parent, max_age_hours=6.0)
    suffix = final_output.suffix or ".mp4"
    staging_output = final_output.with_name(
        f".{final_output.stem}.{uuid.uuid4().hex}.partial{suffix}"
    )
    render_kwargs = dict(kwargs)
    render_kwargs["output_file"] = staging_output
    possible_workspaces = [
        final_output.parent / f"_tmp_{staging_output.stem}",
        final_output.parent / f"_tmp_photo_reel_{staging_output.stem}",
    ]
    try:
        result = verify_render_result(render_fn(**render_kwargs), staging_output)
        _safe_replace(staging_output, final_output)
        if isinstance(result, dict):
            result["output_file"] = str(final_output)
        return result
    finally:
        _safe_unlink(staging_output)
        for workspace in possible_workspaces:
            shutil.rmtree(workspace, ignore_errors=True)


def preview_output_path(output_file: Path) -> Path:
    """Return a non-destructive preview path beside the final deliverable."""
    suffix = output_file.suffix or ".mp4"
    return output_file.with_name(f"{output_file.stem}.preview{suffix}")


def _run_catalog_report(
    *,
    footage_dir: Path,
    cfg: dict[str, Any],
    cache_dir: Path,
    limit: int,
    qc_arg: str | None,
    report_dir: Path | None,
    stem: str,
    default_sheet_dir: Path,
) -> None:
    from ..core.footage_catalog import (
        catalog_footage,
        export_catalog_sheet,
        format_catalog,
        write_catalog,
    )

    def _on_progress(done: int, total: int, path: Path) -> None:
        print(f"  [Catalog {done}/{total}] {path.name}", flush=True)

    items = catalog_footage(
        footage_dir,
        cfg=cfg,
        cache_dir=cache_dir,
        progress_callback=_on_progress,
    )
    print("\n" + format_catalog(items, limit=limit, root=footage_dir) + "\n")

    if qc_arg:
        sheet_target = Path(qc_arg).resolve()
    elif report_dir:
        sheet_target = report_dir / f"{stem}.catalog-sheet.png"
    else:
        sheet_target = default_sheet_dir / f"catalog_{stem}.png"

    sheet = export_catalog_sheet(items, sheet_target, limit=limit, root=footage_dir)
    if sheet:
        print(f"Catalog contact sheet: {sheet}")
    if report_dir:
        target = report_dir / f"{stem}.footage-catalog.json"
        write_catalog(items, target)
        print(f"Footage catalog JSON: {target}")


def inspect_project_workflow(cfg: dict[str, Any], args) -> None:
    """Run story and/or footage analysis without starting a render."""
    app_cfg = get_config()
    report_dir = Path(args.report_dir).resolve() if getattr(args, "report_dir", None) else None
    project_path = Path(cfg.get("_project_path", "project.yaml"))
    cavalry_cues_arg = getattr(args, "cavalry_cues", None)
    wants_cavalry_export = (
        cavalry_cues_arg is not None
        or bool(cfg.get("cavalry"))
        or bool(getattr(args, "cavalry_trigger", False))
    )
    exported_cavalry = None

    if getattr(args, "plan", False):
        from ..core.story_planner import (
            build_story_plan,
            format_story_plan,
            write_cavalry_cues,
            write_story_plan,
        )

        plan = build_story_plan(cfg)
        print("\n" + format_story_plan(plan) + "\n")
        if report_dir:
            target = report_dir / f"{project_path.stem}.story-plan.json"
            write_story_plan(plan, target)
            print(f"Story plan JSON: {target}")
        if wants_cavalry_export:
            explicit_cues = (
                Path(cavalry_cues_arg).resolve()
                if isinstance(cavalry_cues_arg, str) and cavalry_cues_arg.strip()
                else (
                    report_dir / f"{project_path.stem}.cavalry_cues.json"
                    if (report_dir and not cfg.get("cavalry"))
                    else None
                )
            )
            exported_cavalry = write_cavalry_cues(
                cfg,
                explicit_cues,
                story_plan=plan,
                cards_dir=Path(args.cavalry_cards).resolve() if getattr(args, "cavalry_cards", None) else None,
            )
            print(f"Cavalry cues JSON : {exported_cavalry['cues_file']}")
            print(f"Cavalry cards dir : {exported_cavalry['cards_dir']}")
            for script_p in exported_cavalry.get("scripts", []):
                print(f"Cavalry JS bridge : {script_p}")
    elif wants_cavalry_export:
        from ..core.story_planner import write_cavalry_cues

        explicit_cues = (
            Path(cavalry_cues_arg).resolve()
            if isinstance(cavalry_cues_arg, str) and cavalry_cues_arg.strip()
            else None
        )
        exported_cavalry = write_cavalry_cues(
            cfg,
            explicit_cues,
            cards_dir=Path(args.cavalry_cards).resolve() if getattr(args, "cavalry_cards", None) else None,
        )
        print(f"Cavalry cues JSON : {exported_cavalry['cues_file']}")
        print(f"Cavalry cards dir : {exported_cavalry['cards_dir']}")
        for script_p in exported_cavalry.get("scripts", []):
            print(f"Cavalry JS bridge : {script_p}")

    if exported_cavalry and getattr(args, "cavalry_trigger", False):
        from ..integrations.cavalry import (
            normalize_cavalry_config,
            trigger_cavalry_webserver,
        )

        cav_cfg = normalize_cavalry_config(
            cfg.get("cavalry") if cfg.get("cavalry") is not None else True,
            base_dir=Path(cfg["_project_dir"]) if cfg.get("_project_dir") else None,
            output_file=resolve_project_path(cfg.get("output_file") or cfg.get("output"), cfg.get("_project_dir")),
            footage_dir=resolve_project_path(cfg.get("footage_dir") or cfg.get("footage"), cfg.get("_project_dir")),
        )
        assert cav_cfg is not None
        bridge_url = getattr(args, "cavalry_url", None) or cav_cfg.get("bridge_url") or app_cfg.cavalry_url
        wait_s = (
            float(args.cavalry_wait)
            if getattr(args, "cavalry_wait", None) is not None
            else float(cav_cfg.get("wait_seconds", 0.0))
        )
        res = trigger_cavalry_webserver(
            exported_cavalry["payload"],
            bridge_url=bridge_url,
            render_queue_item=cav_cfg.get("render_queue_item"),
            wait_seconds=wait_s,
            cards_dir=exported_cavalry["cards_dir"],
        )
        print(f"Cavalry WebServer : POST {res['endpoint']} -> HTTP {res['status']} ({res['cards_found']} card(s) ready)")

    if getattr(args, "catalog", False):
        footage_dir = resolve_project_path(
            cfg.get("footage_dir") or cfg.get("footage"),
            cfg.get("_project_dir"),
        )
        cache_dir = Path(args.cache_dir).resolve() if getattr(args, "cache_dir", None) else app_cfg.cache_dir
        raw_out = cfg.get("output_file") or cfg.get("output")
        default_dir = (
            resolve_project_path(raw_out, cfg.get("_project_dir")).parent
            if raw_out
            else cache_dir / "catalogs"
        )
        _run_catalog_report(
            footage_dir=footage_dir,
            cfg=cfg,
            cache_dir=cache_dir,
            limit=getattr(args, "catalog_limit", 20),
            qc_arg=getattr(args, "qc", None),
            report_dir=report_dir,
            stem=project_path.stem,
            default_sheet_dir=default_dir,
        )


def render_project(cfg: dict[str, Any], args):
    """Execute video template render for a loaded declarative recipe."""
    app_cfg = get_config()
    preset_name = cfg.get("preset", "cinematic_landscape")
    if getattr(args, "preset", None):
        preset_name = args.preset

    footage_dir = resolve_project_path(cfg.get("footage_dir") or cfg.get("footage"), cfg.get("_project_dir"))
    output_file = resolve_project_path(cfg.get("output_file") or cfg.get("output"), cfg.get("_project_dir"))
    qc_file = resolve_project_path(cfg.get("qc_file") or cfg.get("qc_sheet") or cfg.get("qc"), cfg.get("_project_dir"))
    is_preview = bool(getattr(args, "preview", False))
    if is_preview:
        configured_preview = cfg.get("preview_output_file")
        output_file = (
            resolve_project_path(configured_preview, cfg.get("_project_dir"))
            if configured_preview
            else preview_output_path(output_file)
        )
        qc_file = None

    vox = cfg.get("voiceover")
    vox_text = None
    vox_speed = 0.92
    if isinstance(vox, dict):
        vox_text = vox.get("text")
        vox_speed = float(vox.get("speed", 0.92))
    elif isinstance(vox, str):
        vox_text = vox

    if getattr(args, "voiceover", None):
        vox_text = args.voiceover
    arg_vox_speed = getattr(args, "voiceover_speed", 0.92)
    if arg_vox_speed != 0.92:
        vox_speed = arg_vox_speed

    concept_key = cfg.get("concept")
    if concept_key:
        try:
            from ..core.storytelling import get_concept

            c_data = get_concept(concept_key)
            if c_data:
                print(f"🧠 Applying Narrative Framework: [{c_data['name']}]")
                cfg.setdefault("grade", c_data["recommended_grade"])
                cfg.setdefault("aspect", c_data["aspect_preference"])
                cfg.setdefault("black_bars", c_data["black_bars"])
                if not cfg.get("music") and not cfg.get("music_track") and c_data.get("recommended_music"):
                    cfg["music"] = c_data["recommended_music"][0]
                if not cfg.get("sfx") and not cfg.get("sfx_track") and c_data.get("recommended_sfx"):
                    cfg["sfx"] = c_data["recommended_sfx"][0]
                if vox_speed == 0.92 and c_data.get("voice_speed"):
                    vox_speed = c_data["voice_speed"]
        except Exception:
            pass

    arg_accel = getattr(args, "accel", "auto")
    default_handle = app_cfg.default_handle
    kwargs: dict[str, Any] = {
        "footage_dir": footage_dir,
        "output_file": output_file,
        "reference_audio": (
            cfg.get("voice_sample")
            or cfg.get("voice_profile")
            or cfg.get("reference_audio")
            or app_cfg.default_voice_sample
        ),
        "qc_file": qc_file,
        "title": cfg.get("title", "CINEMATIC JOURNEY"),
        "subtitle": cfg.get("subtitle", ""),
        "outro_title": cfg.get("outro_title", ""),
        "outro_subtitle": cfg.get("outro_subtitle", ""),
        "handle": cfg.get("handle", default_handle),
        "lut_name": cfg.get("lut") or cfg.get("lut_name"),
        "grade_preset": cfg.get("grade") or cfg.get("grade_preset", "clean_landscape"),
        "music_track": cfg.get("music") or cfg.get("music_track"),
        "sfx_track": cfg.get("sfx") or cfg.get("sfx_track"),
        "max_duration": cfg.get("max_duration") or cfg.get("duration", 120.0),
        "video_clip_duration": cfg.get("clip_duration", 5.0),
        "photo_duration": cfg.get("photo_duration", 1.2),
        "photos": cfg.get("photos"),
        "black_bars": cfg.get("black_bars", False),
        "smart_crop": cfg.get("smart_crop", False),
        "beat_sync": cfg.get("beat_sync", False),
        "silence_trim": cfg.get("silence_trim", False),
        "scene_split": cfg.get("scene_split", False),
        "shots": cfg.get("shots") or cfg.get("timeline"),
        "voiceover_text": vox_text,
        "voiceover_speed": vox_speed,
        "tts_backend": cfg.get("tts_backend", "auto"),
        "custom_pronunciations": cfg.get("pronunciations") or cfg.get("custom_pronunciations"),
        "aspect": cfg.get("aspect", "16:9"),
        "accel": arg_accel if arg_accel != "auto" else cfg.get("accel", app_cfg.default_accel),
        "preview": is_preview,
        "preview_voiceover": bool(getattr(args, "preview_voiceover", False)),
        "cache_dir": Path(getattr(args, "cache_dir", None) or cfg.get("cache_dir") or app_cfg.cache_dir),
        "use_segment_cache": not bool(getattr(args, "no_segment_cache", False)),
        "finishing_package_dir": (
            Path(args.finishing_package).resolve()
            if getattr(args, "finishing_package", None)
            else resolve_project_path(
                (cfg.get("drift") or {}).get("package_dir") if isinstance(cfg.get("drift"), dict) else None,
                cfg.get("_project_dir"),
            )
        ),
        "project_name": cfg.get("name"),
        "native_audio": cfg.get("native_audio"),
        "music_volume": cfg.get("music_volume"),
        "music_segments": cfg.get("music_segments"),
        "music_speed": cfg.get("music_speed"),
        "music_mood": cfg.get("music_mood"),
        "sfx_volume": cfg.get("sfx_volume"),
        "sfx_floor_ratio": cfg.get("sfx_floor_ratio"),
        "music_lowshelf_db": cfg.get("music_lowshelf_db"),
        "sfx_highpass_hz": cfg.get("sfx_highpass_hz"),
        "sfx_cues": cfg.get("sfx_cues", True),
        "cue_volume": cfg.get("cue_volume"),
        "audio_qc": cfg.get("audio_qc", True),
        "audio_qc_file": str(output_file.with_name(f"audio_qc_{output_file.stem}.png")) if output_file else None,
        "overlay_style": cfg.get("overlay_style"),
        "progress_hud": cfg.get("progress_hud"),
        "adaptive_color": cfg.get("adaptive_color", True),
        "vignette": cfg.get("vignette", 0.0),
        "film_grain": cfg.get("film_grain", 0.0),
        "border_style": cfg.get("border_style", "matte"),
        "camera_motion": cfg.get("camera_motion", "auto"),
        "optical_flow": cfg.get("optical_flow", True),
        "motion_blur": cfg.get("motion_blur", True),
        "_project_dir": cfg.get("_project_dir"),
        "cavalry": cfg.get("cavalry"),
        "cavalry_cards_dir": getattr(args, "cavalry_cards", None),
        "cavalry_cues_file": args.cavalry_cues if getattr(args, "cavalry_cues", None) else None,
    }

    if preset_name == "talking_head_reel":
        kwargs["aspect"] = cfg.get("aspect", "9:16")
        kwargs["a_roll"] = cfg.get("a_roll")
        kwargs["segments"] = cfg.get("segments")
        kwargs["b_roll_inserts"] = cfg.get("b_roll_inserts")
        kwargs["callouts"] = cfg.get("callouts")
        kwargs["hyperframes"] = cfg.get("hyperframes")
        kwargs["captions"] = cfg.get("captions", True)
        kwargs["voice_patches"] = cfg.get("voice_patches")
        kwargs["auto_cut"] = cfg.get("auto_cut")
        if cfg.get("fps") is not None:
            kwargs["fps"] = cfg.get("fps")

    for field in ["title", "subtitle", "outro_title", "outro_subtitle", "handle", "grade", "lut", "music", "sfx"]:
        val = getattr(args, field, None)
        if val is not None:
            if field == "grade":
                kwargs["grade_preset"] = val
            elif field == "lut":
                kwargs["lut_name"] = None if val.lower() == "none" else val
            elif field == "music":
                kwargs["music_track"] = val
            elif field == "sfx":
                kwargs["sfx_track"] = val
            else:
                kwargs[field] = val

    if getattr(args, "duration", None) is not None:
        kwargs["max_duration"] = args.duration
    if getattr(args, "black_bars", False):
        kwargs["black_bars"] = True
    if getattr(args, "smart_crop", False):
        kwargs["smart_crop"] = True
    if getattr(args, "beat_sync", False):
        kwargs["beat_sync"] = True
    if getattr(args, "silence_trim", False):
        kwargs["silence_trim"] = True
    if getattr(args, "scene_split", False):
        kwargs["scene_split"] = True

    platform_spec = (
        getattr(args, "platform_export", None)
        or cfg.get("platform_export")
        or cfg.get("platforms")
    )

    print("\n" + "=" * 75)
    print(f"🚀 Executing Declarative Recipe: [{cfg.get('name', output_file.name)}]")
    print(f"🎬 Preset Engine     : {preset_name}")
    print(f"📂 Footage Directory : {footage_dir}")
    print(f"🎯 Output Deliverable: {output_file}")
    print(f"⚡ Acceleration Mode : {kwargs['accel'].upper()}")
    print(f"🧪 Render Mode       : {'FAST PREVIEW' if is_preview else 'FINAL'}")
    print(f"♻️ Segment Cache     : {'ENABLED' if kwargs['use_segment_cache'] else 'DISABLED'}")
    if kwargs.get("shots"):
        print(f"✂️ Curated Sequence  : {len(kwargs['shots'])} planned shots")
    if vox_text:
        print(f"🎙️ Cloned Voiceover : ENABLED ({len(vox_text)} chars, speed={vox_speed:.2f}x)")
    if qc_file:
        print(f"🔍 Visual QC Sheet   : {qc_file}")
    print("=" * 75 + "\n")

    if getattr(args, "cavalry_trigger", False):
        from ..core.story_planner import write_cavalry_cues
        from ..integrations.cavalry import (
            normalize_cavalry_config,
            trigger_cavalry_webserver,
        )

        cav_cfg = normalize_cavalry_config(
            cfg.get("cavalry") if cfg.get("cavalry") is not None else True,
            base_dir=Path(cfg["_project_dir"]) if cfg.get("_project_dir") else None,
            output_file=output_file,
            footage_dir=footage_dir,
        )
        assert cav_cfg is not None
        explicit_cards = (
            Path(args.cavalry_cards).resolve()
            if getattr(args, "cavalry_cards", None)
            else cav_cfg["cards_dir"]
        )
        exported = write_cavalry_cues(cfg, cav_cfg["cues_file"], cards_dir=explicit_cards)
        bridge_url = getattr(args, "cavalry_url", None) or cav_cfg.get("bridge_url") or app_cfg.cavalry_url
        wait_s = (
            float(args.cavalry_wait)
            if getattr(args, "cavalry_wait", None) is not None
            else float(cav_cfg.get("wait_seconds", 0.0))
        )
        cav_res = trigger_cavalry_webserver(
            exported["payload"],
            bridge_url=bridge_url,
            render_queue_item=cav_cfg.get("render_queue_item"),
            wait_seconds=wait_s,
            cards_dir=explicit_cards,
        )
        print(
            f"🎨 Cavalry WebServer : POST {cav_res['endpoint']} -> "
            f"HTTP {cav_res['status']} ({cav_res['cards_found']} card(s) ready)"
        )

    if getattr(args, "openreel", False) or getattr(args, "openreel_stage_only", False) or cfg.get("openreel"):
        openreel_dir = output_file.parent / f"{output_file.stem}_openreel"
        kwargs["openreel_stage_dir"] = str(openreel_dir)
        if getattr(args, "openreel_project", None):
            kwargs["openreel_project_name"] = args.openreel_project

    render_fn = PRESETS[preset_name]
    res = run_render_transaction(render_fn, kwargs, output_file)
    wants_openreel_push = (
        getattr(args, "openreel", False)
        or (isinstance(cfg.get("openreel"), dict) and cfg["openreel"].get("enabled", True))
        or cfg.get("openreel") is True
    )
    if wants_openreel_push and not getattr(args, "openreel_stage_only", False):
        manifest_file = res.get("openreel_manifest") if isinstance(res, dict) else None
        if manifest_file and Path(manifest_file).is_file():
            from ..integrations.openreel import push_rough_cut_to_openreel

            or_res = push_rough_cut_to_openreel(
                Path(manifest_file),
                project_name=getattr(args, "openreel_project", None),
                endpoint_file=getattr(args, "openreel_endpoint", None) or app_cfg.openreel_endpoint,
            )
            if isinstance(res, dict):
                res["openreel"] = or_res
            print(
                f"🎞️  OpenReel MCP    : pushed '{or_res['project_name']}' -> "
                f"{or_res['video_clips']} video clip(s), {or_res['audio_tracks']} audio track(s), "
                f"{or_res['transitions']} transition(s), subtitles={or_res['subtitles_imported']}"
            )
        else:
            print("⚠️  OpenReel MCP    : rough-cut manifest was not produced by this preset.")

    if platform_spec:
        from ..core.platform_export import run_platform_exports

        exports = run_platform_exports(
            output_file,
            platform_spec,
            base_dir=app_cfg.workspace_root,
            accel=kwargs["accel"],
            preview=is_preview,
            smart_crop=bool(kwargs.get("smart_crop", False)),
        )
        if isinstance(res, dict):
            res["platform_exports"] = exports
        for exp in exports:
            print(f"📱 Platform Export   : [{exp['platform']}] -> {exp['output_file']} ({exp['resolution']})")

    photo_cfg = cfg.get("photo_enhancer") or cfg.get("photo_exports")
    if photo_cfg or getattr(args, "enhance_photos", False):
        from ..core.photo_enhancer import enhance_photo_collection

        pcfg = photo_cfg if isinstance(photo_cfg, dict) else {}
        photo_out_dir = Path(
            pcfg.get("output_dir") or (app_cfg.output_dir / "photos" / footage_dir.name)
        )
        if not photo_out_dir.is_absolute():
            photo_out_dir = (app_cfg.workspace_root / photo_out_dir).resolve()
        manifest = enhance_photo_collection(
            footage_dir=footage_dir,
            output_dir=photo_out_dir,
            grade=pcfg.get("grade") or cfg.get("grade", "warm_cinema"),
            lut_name=pcfg.get("lut", cfg.get("lut")),
            auto_tone=bool(pcfg.get("auto_tone", True)),
            auto_tone_strength=float(pcfg.get("auto_tone_strength", 1.0)),
            carousel=bool(pcfg.get("carousel", True)),
            carousel_aspect=str(pcfg.get("carousel_aspect") or getattr(args, "carousel_aspect", "4:5") or "4:5"),
            carousel_style=str(
                pcfg.get("carousel_style") or getattr(args, "carousel_style", "gallery_matte") or "gallery_matte"
            ),
            carousel_limit=int(pcfg.get("carousel_limit") or getattr(args, "carousel_limit", 10) or 10),
            title=pcfg.get("title") or cfg.get("title"),
            subtitle=pcfg.get("subtitle") or cfg.get("subtitle"),
            series_tag=pcfg.get("series_tag"),
            captions=pcfg.get("captions"),
            handle=pcfg.get("handle") or cfg.get("handle", default_handle),
            extract_video_stills=bool(pcfg.get("extract_video_stills") or getattr(args, "extract_stills", False)),
            smart_cull=bool(
                pcfg.get("smart_cull", getattr(args, "smart_cull", False) or getattr(args, "categorize", False))
            ),
            categorize=bool(pcfg.get("categorize", getattr(args, "categorize", False))),
        )
        if isinstance(res, dict):
            res["photo_enhancer"] = manifest
        print(
            f"📸 Photo Enhancer    : {manifest['total_photos_upgraded']} upgraded masters + "
            f"{len(manifest['carousel_slides'])} carousel slides -> {manifest['output_dir']}"
        )

    cache_stats = res.get("segment_cache") if isinstance(res, dict) else None
    if isinstance(cache_stats, dict) and cache_stats.get("enabled"):
        print(f"♻️ Segment reuse     : {cache_stats.get('hits', 0)} hit(s), {cache_stats.get('misses', 0)} regenerated")
    print(f"\n🎉 Successfully rendered deliverable: {output_file.name}")
    return res
