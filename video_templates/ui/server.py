"""FastAPI backend and local desktop launcher for Videofy Studio UI."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess  # nosec B404
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..app.runner import (
    PRESET_DESCRIPTIONS,
    load_project_file,
    resolve_project_path,
)
from ..app.scaffold import scaffold_project_recipe, write_project_recipe
from ..config import VideofyConfig, get_config
from ..core.audio import list_audio_items
from ..core.conformer import SPEED_RAMP_PRESETS, resolve_shot_speed
from ..core.grading import PRESET_GRADES
from ..core.platform_export import PLATFORM_PROFILES
from ..core.project_validation import (
    EDITORIAL_CONTENT_PILLARS,
    MUSIC_LICENSE_TYPES,
    VIEWER_VALUE_TYPES,
    validate_recipe,
)
from ..core.render_cache import inspect_cache
from ..core.story_planner import build_story_plan, narration_metrics
from ..integrations.studio import run_studio_check
from ..presets import PRESETS
from .jobs import JobManager
from .media import get_or_create_thumbnail, list_footage_directory, list_project_deliverables
from .openreel_bridge import (
    apply_openreel_sync,
    compute_openreel_sync_diff,
    inspect_openreel_state,
    launch_openreel_desktop,
    push_staged_to_openreel,
)
from .security import SessionSecurity


STATIC_DIR = Path(__file__).resolve().parent / "static"

TRANSITION_CHOICES = [
    "none",
    "dissolve",
    "dip_black",
    "whip_left",
    "whip_right",
    "whip_up",
    "whip_down",
    "fade",
    "wipeleft",
    "wiperight",
    "circleopen",
]


def _clean_recipe_dict(cfg: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in cfg.items() if not str(k).startswith("_")}


def _list_luts(luts_dir: Path) -> list[str]:
    if not luts_dir.is_dir():
        return []
    paths = list(luts_dir.rglob("*.cube")) + list(luts_dir.rglob("*.CUBE"))
    unique = sorted({str(p.resolve()).casefold(): p.name for p in paths}.values(), key=str.casefold)
    return unique


def _list_voice_samples(voice_dir: Path) -> list[dict[str, Any]]:
    if not voice_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(voice_dir.glob("*"), key=lambda x: x.name.casefold()):
        if (
            p.is_file()
            and p.suffix.lower() in {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
            and not p.name.lower().endswith(".wav.wav")
        ):
            out.append({"id": p.stem, "name": p.name, "path": str(p.resolve())})
    return out


def _compute_shot_metrics(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Compute per-shot visual duration, spoken word count, estimated speech time, and held-frame risk."""
    vox_speed = 0.93
    vox_cfg = cfg.get("voiceover")
    if isinstance(vox_cfg, dict) and vox_cfg.get("speed"):
        try:
            vox_speed = float(vox_cfg["speed"])
        except (TypeError, ValueError):
            vox_speed = 0.93
    elif cfg.get("voiceover_speed"):
        try:
            vox_speed = float(cfg["voiceover_speed"])
        except (TypeError, ValueError):
            vox_speed = 0.93

    default_dur = float(cfg.get("clip_duration") or 5.0)
    rows: list[dict[str, Any]] = []
    for idx, shot in enumerate(cfg.get("shots") or []):
        if not isinstance(shot, dict):
            rows.append({"index": idx, "visual_seconds": default_dur, "word_count": 0, "speech_seconds": 0.0, "held_frame_risk": False})
            continue
        vox = str(shot.get("voiceover") or "")
        metrics = narration_metrics(vox, speed=vox_speed) if vox.strip() else {"word_count": 0, "speech_seconds": 0.0}
        if isinstance(shot.get("clips"), list) and shot["clips"]:
            visual_s = 0.0
            for sub in shot["clips"]:
                if not isinstance(sub, dict):
                    continue
                _, _, spd = resolve_shot_speed(sub)
                if sub.get("duration") is not None:
                    visual_s += float(sub["duration"])
                elif sub.get("start") is not None and sub.get("end") is not None:
                    visual_s += max(0.2, (float(sub["end"]) - float(sub["start"])) / max(0.2, spd))
                else:
                    visual_s += 3.0
        else:
            _, _, spd = resolve_shot_speed(shot)
            if shot.get("duration") is not None:
                visual_s = float(shot["duration"])
            elif shot.get("start") is not None and shot.get("end") is not None:
                visual_s = max(0.2, (float(shot["end"]) - float(shot["start"])) / max(0.2, spd))
            else:
                visual_s = default_dur
        visual_s = round(visual_s, 2)
        speech_s = float(metrics["speech_seconds"])
        rows.append(
            {
                "index": idx,
                "visual_seconds": visual_s,
                "word_count": int(metrics["word_count"]),
                "speech_seconds": speech_s,
                "held_frame_risk": speech_s > 0.0 and (speech_s + 1.0) > visual_s,
            }
        )
    return rows


def _evaluate_recipe_dict(cfg: dict[str, Any], project_path: Path | None) -> dict[str, Any]:
    eval_cfg = dict(cfg)
    if project_path is not None:
        eval_cfg["_project_dir"] = project_path.parent
        eval_cfg["_project_path"] = project_path

    report = validate_recipe(eval_cfg, PRESETS.keys(), resolve_project_path)
    try:
        plan = build_story_plan(eval_cfg).as_dict()
    except Exception as exc:
        plan = {"error": str(exc), "beats": [], "warnings": [], "recommendations": []}

    return {
        "validation": {
            "valid": report.valid,
            "errors": [{"code": i.code, "message": i.message, "field": i.field} for i in report.errors],
            "warnings": [{"code": i.code, "message": i.message, "field": i.field} for i in report.warnings],
        },
        "story_plan": plan,
        "shot_metrics": _compute_shot_metrics(eval_cfg),
    }


def _collect_project_media_roots(cfg: dict[str, Any]) -> tuple[list[Path], list[Path]]:
    base_dir = Path(cfg["_project_dir"]) if cfg.get("_project_dir") else None
    dirs: list[Path] = []
    files: list[Path] = []
    fdir = resolve_project_path(cfg.get("footage_dir") or cfg.get("footage"), base_dir)
    if fdir and fdir.is_dir():
        dirs.append(fdir)
    deliverables = list_project_deliverables(cfg)
    for meta in deliverables.values():
        if isinstance(meta, dict) and meta.get("path"):
            p = Path(meta["path"])
            files.append(p)
            if p.parent.is_dir():
                dirs.append(p.parent)
    return dirs, files


def _discover_projects(projects_dir: Path, extra_paths: set[Path]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}

    def _add(p: Path, group_name: str) -> None:
        try:
            raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        data = raw if isinstance(raw, dict) else {}
        shots = data.get("shots") or []
        try:
            rel = p.relative_to(projects_dir).as_posix()
        except ValueError:
            rel = p.name
        groups.setdefault(group_name, []).append(
            {
                "path": str(p.resolve()),
                "rel_path": rel,
                "name": str(data.get("name") or p.stem),
                "preset": str(data.get("preset") or "cinematic_landscape"),
                "aspect": str(data.get("aspect") or "16:9"),
                "shot_count": len(shots) if isinstance(shots, list) else 0,
                "recipe_version": data.get("recipe_version", 1),
                "group": group_name,
            }
        )

    seen: set[Path] = set()
    if projects_dir.is_dir():
        for yaml_file in sorted(projects_dir.rglob("*.yaml"), key=lambda x: x.as_posix().casefold()):
            if yaml_file.name.endswith(".bak.yaml") or yaml_file.name.endswith(".synced.yaml"):
                continue
            rel_parts = yaml_file.relative_to(projects_dir).parts
            if len(rel_parts) == 1:
                grp = "Showcase & Baselines"
            elif rel_parts[0] == "templates":
                grp = "Templates"
            elif rel_parts[0] == "trips" and len(rel_parts) >= 3:
                grp = f"Trips / {rel_parts[1]}"
            else:
                grp = rel_parts[0].title()
            seen.add(yaml_file.resolve())
            _add(yaml_file, grp)

    for extra in sorted(extra_paths):
        if extra.is_file() and extra not in seen:
            _add(extra, "Opened Project")

    ordered_keys = sorted(
        groups.keys(),
        key=lambda k: (
            0 if k == "Opened Project" else 1 if k.startswith("Trips / ") else 2 if k == "Showcase & Baselines" else 3 if k == "Templates" else 4,
            k.casefold(),
        ),
    )
    return [{"group": k, "projects": groups[k]} for k in ordered_keys]


def create_app(
    *,
    initial_project: Path | str | None = None,
    config: VideofyConfig | None = None,
    session_token: str | None = None,
    allow_remote_host: bool = False,
) -> FastAPI:
    """Create the FastAPI application instance for Videofy Studio UI."""
    app_cfg = config or get_config()
    extra_recipes: list[Path] = []
    initial_proj_resolved: Path | None = None
    if initial_project:
        initial_proj_resolved = Path(initial_project).expanduser().resolve()
        extra_recipes.append(initial_proj_resolved)

    security = SessionSecurity(
        app_cfg,
        token=session_token,
        extra_recipe_paths=extra_recipes,
        allow_remote_host=allow_remote_host,
    )
    job_manager = JobManager(cwd=app_cfg.workspace_root)
    backed_up_in_session: set[Path] = set()
    active_media_dirs: set[Path] = set()
    active_media_files: set[Path] = set()

    app = FastAPI(title="Videofy Studio UI", version=__version__)
    app.state.security = security
    app.state.config = app_cfg
    app.state.job_manager = job_manager

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> HTMLResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.is_file():
            raise HTTPException(status_code=500, detail="Videofy Studio UI static assets missing.")
        html = index_file.read_text(encoding="utf-8")
        boot = {
            "token": security.token,
            "version": __version__,
            "initial_project": str(initial_proj_resolved) if initial_proj_resolved else None,
        }
        boot_json = json.dumps(boot).replace("</", "<\\/")
        html = html.replace("__VIDEOFY_BOOT__", boot_json)
        return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})

    @app.get("/api/meta")
    def api_meta() -> dict[str, Any]:
        music_items = list_audio_items(kind="music")
        sfx_items = list_audio_items(kind="sfx")
        # Resolve exact file paths for inline audio auditioning
        from ..core.audio import resolve_audio

        for item in music_items:
            resolved = resolve_audio(item.get("id") or item.get("filename"), is_sfx=False)
            item["path"] = str(resolved) if resolved else None
        for item in sfx_items:
            resolved = resolve_audio(item.get("id") or item.get("filename"), is_sfx=True)
            item["path"] = str(resolved) if resolved else None

        return {
            "version": __version__,
            "config": app_cfg.as_dict(),
            "presets": [
                {"id": name, "description": PRESET_DESCRIPTIONS.get(name, "")}
                for name in PRESETS.keys()
            ],
            "grades": sorted(PRESET_GRADES.keys()),
            "luts": _list_luts(app_cfg.luts_dir),
            "speed_ramps": sorted(SPEED_RAMP_PRESETS.keys()),
            "transitions": TRANSITION_CHOICES,
            "platforms": sorted(PLATFORM_PROFILES.keys()),
            "content_pillars": sorted(EDITORIAL_CONTENT_PILLARS),
            "viewer_value_types": sorted(VIEWER_VALUE_TYPES),
            "music_license_types": sorted(MUSIC_LICENSE_TYPES),
            "music": music_items,
            "sfx": sfx_items,
            "voice_samples": _list_voice_samples(app_cfg.voice_dir),
            "initial_project": str(initial_proj_resolved) if initial_proj_resolved else None,
        }

    @app.get("/api/doctor")
    def api_doctor() -> dict[str, Any]:
        report = run_studio_check(
            workspace_root=app_cfg.workspace_root,
            cavalry_url=app_cfg.cavalry_url,
            openreel_endpoint=app_cfg.openreel_endpoint,
        )
        cache_info = inspect_cache(app_cfg.cache_dir)
        return {"studio": report, "cache": cache_info}

    @app.get("/api/projects")
    def api_list_projects() -> dict[str, Any]:
        return {
            "projects_dir": str(app_cfg.projects_dir),
            "groups": _discover_projects(app_cfg.projects_dir, security.extra_recipe_paths),
        }

    @app.get("/api/projects/load")
    def api_load_project(path: str = Query(...)) -> dict[str, Any]:
        proj_path = security.resolve_recipe_path(path, must_exist=True)
        raw_yaml = proj_path.read_text(encoding="utf-8")
        cfg = load_project_file(proj_path)
        dirs, files = _collect_project_media_roots(cfg)
        active_media_dirs.update(dirs)
        active_media_files.update(files)

        eval_info = _evaluate_recipe_dict(cfg, proj_path)
        footage_resolved = resolve_project_path(cfg.get("footage_dir") or cfg.get("footage"), proj_path.parent)
        return {
            "path": str(proj_path),
            "raw_yaml": raw_yaml,
            "recipe": _clean_recipe_dict(cfg),
            "footage_dir_resolved": str(footage_resolved) if footage_resolved else None,
            "deliverables": list_project_deliverables(cfg),
            **eval_info,
        }

    @app.post("/api/projects/create")
    async def api_create_project(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        body = await request.json()
        name = str(body.get("name") or "").strip()
        footage_dir = str(body.get("footage_dir") or "").strip()
        target_rel = str(body.get("output_yaml") or "").strip()
        if not name or not footage_dir or not target_rel:
            raise HTTPException(status_code=400, detail="name, footage_dir, and output_yaml are required.")

        target_path = security.resolve_recipe_path(target_rel, must_exist=False)
        recipe = scaffold_project_recipe(
            name=name,
            footage_dir=footage_dir,
            output_file=body.get("output_file") or None,
            preset=str(body.get("preset") or "cinematic_landscape"),
            aspect=body.get("aspect") or None,
            grade=str(body.get("grade") or "clean_landscape"),
            title=body.get("title") or name,
            subtitle=str(body.get("subtitle") or "A Personal Visual Story"),
            handle=body.get("handle") if body.get("handle") is not None else app_cfg.default_handle,
            music=body.get("music") or None,
            sfx=body.get("sfx") or None,
            target_duration=int(body.get("target_duration") or 60),
        )
        try:
            written = write_project_recipe(target_path, recipe, overwrite=bool(body.get("overwrite", False)))
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        security.register_recipe_path(written)
        cfg = load_project_file(written)
        dirs, files = _collect_project_media_roots(cfg)
        active_media_dirs.update(dirs)
        active_media_files.update(files)
        return {
            "path": str(written),
            "raw_yaml": written.read_text(encoding="utf-8"),
            "recipe": _clean_recipe_dict(cfg),
            "deliverables": list_project_deliverables(cfg),
            **_evaluate_recipe_dict(cfg, written),
        }

    @app.post("/api/projects/validate")
    async def api_validate_project(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        body = await request.json()
        proj_path = (
            security.resolve_recipe_path(body["path"], must_exist=False)
            if body.get("path")
            else None
        )
        if isinstance(body.get("raw_yaml"), str):
            try:
                parsed = yaml.safe_load(body["raw_yaml"])
            except yaml.YAMLError as exc:
                return {
                    "recipe": None,
                    "raw_yaml": body["raw_yaml"],
                    "validation": {
                        "valid": False,
                        "errors": [{"code": "yaml_syntax_error", "message": str(exc), "field": "yaml"}],
                        "warnings": [],
                    },
                    "story_plan": {"beats": [], "warnings": [], "recommendations": []},
                    "shot_metrics": [],
                }
            if not isinstance(parsed, dict):
                raise HTTPException(status_code=400, detail="YAML root must be a mapping/dictionary.")
            recipe = _clean_recipe_dict(parsed)
            raw_yaml = body["raw_yaml"]
        elif isinstance(body.get("recipe"), dict):
            recipe = _clean_recipe_dict(body["recipe"])
            raw_yaml = yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True)
        else:
            raise HTTPException(status_code=400, detail="Provide either 'recipe' dict or 'raw_yaml' string.")

        return {
            "recipe": recipe,
            "raw_yaml": raw_yaml,
            **_evaluate_recipe_dict(recipe, proj_path),
        }

    @app.post("/api/projects/save")
    async def api_save_project(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        body = await request.json()
        proj_path = security.resolve_recipe_path(body.get("path", ""), must_exist=False)

        if isinstance(body.get("raw_yaml"), str):
            try:
                parsed = yaml.safe_load(body["raw_yaml"])
            except yaml.YAMLError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {exc}") from exc
            if not isinstance(parsed, dict):
                raise HTTPException(status_code=400, detail="YAML root must be a mapping/dictionary.")
            recipe = _clean_recipe_dict(parsed)
            yaml_text = body["raw_yaml"]
        elif isinstance(body.get("recipe"), dict):
            recipe = _clean_recipe_dict(body["recipe"])
            yaml_text = yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True)
        else:
            raise HTTPException(status_code=400, detail="Provide 'recipe' or 'raw_yaml' to save.")

        backup_path: str | None = None
        if proj_path.is_file() and proj_path not in backed_up_in_session:
            bak = proj_path.with_name(f"{proj_path.stem}.bak{proj_path.suffix}")
            shutil.copy2(proj_path, bak)
            backed_up_in_session.add(proj_path)
            backup_path = str(bak)

        proj_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_yaml = proj_path.with_name(f".{proj_path.name}.tmp")
        try:
            tmp_yaml.write_text(yaml_text, encoding="utf-8", newline="\n")
            os.replace(tmp_yaml, proj_path)
        finally:
            tmp_yaml.unlink(missing_ok=True)

        cfg = load_project_file(proj_path)
        dirs, files = _collect_project_media_roots(cfg)
        active_media_dirs.update(dirs)
        active_media_files.update(files)
        return {
            "saved": True,
            "path": str(proj_path),
            "backup_yaml": backup_path,
            "raw_yaml": yaml_text,
            "recipe": _clean_recipe_dict(cfg),
            "deliverables": list_project_deliverables(cfg),
            **_evaluate_recipe_dict(cfg, proj_path),
        }

    @app.get("/api/footage/list")
    def api_footage_list(
        project: str | None = Query(default=None),
        footage_dir: str | None = Query(default=None),
    ) -> dict[str, Any]:
        resolved_dir: Path | None = None
        if project:
            proj_path = security.resolve_recipe_path(project, must_exist=True)
            cfg = load_project_file(proj_path)
            resolved_dir = resolve_project_path(cfg.get("footage_dir") or cfg.get("footage"), proj_path.parent)
        elif footage_dir:
            cand = Path(footage_dir).expanduser().resolve()
            if cand.is_dir():
                resolved_dir = cand
        if resolved_dir is None:
            raise HTTPException(status_code=400, detail="Valid project or footage_dir is required.")
        if resolved_dir.is_dir():
            active_media_dirs.add(resolved_dir)
        return list_footage_directory(resolved_dir, cache_dir=app_cfg.cache_dir)

    @app.get("/api/media/thumb")
    def api_media_thumb(
        path: str = Query(...),
        t: float = Query(default=0.5, ge=0.0),
    ) -> FileResponse:
        media_file = security.resolve_media_path(
            path,
            allowed_dirs=active_media_dirs,
            allowed_files=active_media_files,
        )
        try:
            thumb = get_or_create_thumbnail(media_file, timestamp=t, cache_dir=app_cfg.cache_dir)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Thumbnail generation failed: {exc}") from exc
        return FileResponse(str(thumb), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/api/media/stream")
    def api_media_stream(path: str = Query(...)) -> FileResponse:
        media_file = security.resolve_media_path(
            path,
            allowed_dirs=active_media_dirs,
            allowed_files=active_media_files,
        )
        return FileResponse(str(media_file))

    @app.get("/api/jobs")
    def api_list_jobs() -> dict[str, Any]:
        return {"jobs": job_manager.list_jobs()}

    @app.post("/api/jobs")
    async def api_enqueue_job(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        body = await request.json()
        action = str(body.get("action") or "").strip().lower()
        proj_raw = body.get("project")
        proj_path = security.resolve_recipe_path(proj_raw, must_exist=True) if proj_raw else None

        action_map: dict[str, tuple[str, list[str]]] = {}
        if proj_path is not None:
            p_str = str(proj_path)
            action_map = {
                "preview": (f"Fast Preview (540p) — {proj_path.stem}", ["--project", p_str, "--preview"]),
                "preview_voiceover": (
                    f"Preview + Voiceover — {proj_path.stem}",
                    ["--project", p_str, "--preview", "--preview-voiceover"],
                ),
                "render": (f"Final Master (1080p) — {proj_path.stem}", ["--project", p_str]),
                "catalog": (
                    f"Catalog & Mood Scan — {proj_path.stem}",
                    ["--project", p_str, "--catalog", "--catalog-limit", str(int(body.get("limit") or 24))],
                ),
                "openreel": (f"Stage & Push OpenReel — {proj_path.stem}", ["--project", p_str, "--openreel"]),
                "openreel_stage": (
                    f"Stage 1080p OpenReel Bundle — {proj_path.stem}",
                    ["--project", p_str, "--openreel-stage-only"],
                ),
                "sync_openreel": (f"Sync OpenReel -> YAML — {proj_path.stem}", ["--project", p_str, "--sync-openreel"]),
                "cavalry_cues": (f"Export Cavalry Cues — {proj_path.stem}", ["--project", p_str, "--plan", "--cavalry-cues"]),
            }

        if action not in action_map:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported job action '{action}'. Valid actions: {sorted(action_map.keys())}",
            )
        label, cli_args = action_map[action]
        job = job_manager.enqueue(
            kind=action,
            label=label,
            cli_args=cli_args,
            project_path=str(proj_path) if proj_path else None,
        )
        return {"job": job.as_dict(include_logs=True)}

    @app.get("/api/jobs/{job_id}")
    def api_get_job(job_id: str) -> dict[str, Any]:
        job = job_manager.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
        return {"job": job.as_dict(include_logs=True)}

    @app.get("/api/jobs/{job_id}/stream")
    async def api_stream_job(job_id: str) -> StreamingResponse:
        if job_manager.get_job(job_id) is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

        async def _event_gen():
            async for item in job_manager.stream_events(job_id):
                ev = item["event"]
                data = json.dumps(item["data"])
                yield f"event: {ev}\ndata: {data}\n\n"

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/jobs/{job_id}/cancel")
    def api_cancel_job(job_id: str, request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        job = job_manager.cancel(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
        return {"job": job.as_dict(include_logs=False)}

    # ── First-Class OpenReel Desktop Integration ─────────────────────────────

    @app.get("/api/openreel/status")
    def api_openreel_status(project: str | None = Query(default=None)) -> dict[str, Any]:
        proj_path = security.resolve_recipe_path(project, must_exist=True) if project else None
        return inspect_openreel_state(proj_path, endpoint_file=app_cfg.openreel_endpoint)

    @app.post("/api/openreel/launch")
    def api_openreel_launch(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        try:
            return launch_openreel_desktop()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/openreel/push-staged")
    async def api_openreel_push_staged(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        body = await request.json()
        proj_path = security.resolve_recipe_path(body.get("project", ""), must_exist=True)
        try:
            res = push_staged_to_openreel(
                proj_path,
                project_name=body.get("project_name") or None,
                endpoint_file=app_cfg.openreel_endpoint,
            )
            return {"pushed": True, "result": res}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/openreel/sync-preview")
    async def api_openreel_sync_preview(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        body = await request.json()
        proj_path = security.resolve_recipe_path(body.get("project", ""), must_exist=True)
        try:
            return compute_openreel_sync_diff(proj_path, endpoint_file=app_cfg.openreel_endpoint)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/openreel/sync-apply")
    async def api_openreel_sync_apply(request: Request) -> dict[str, Any]:
        security.verify_mutation_request(request)
        body = await request.json()
        proj_path = security.resolve_recipe_path(body.get("project", ""), must_exist=True)
        mode = str(body.get("mode") or "storyboard")
        try:
            applied = apply_openreel_sync(proj_path, mode=mode, endpoint_file=app_cfg.openreel_endpoint)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        eval_info = _evaluate_recipe_dict(applied["recipe"], proj_path)
        return {**applied, **eval_info}

    @app.exception_handler(Exception)
    async def _unhandled_exc(_request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, HTTPException):
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return JSONResponse(status_code=500, content={"detail": str(exc)})

    return app


def _launch_desktop_app_window(url: str) -> bool:
    """Open URL in a borderless Chrome/Edge app window if available, else return False."""
    candidates: list[str] = []
    if platform.system() == "Windows":
        for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(env_key)
            if not base:
                continue
            candidates.extend(
                [
                    str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
                    str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"),
                ]
            )
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                candidates.append(found)

    for exe in candidates:
        if Path(exe).is_file():
            try:
                subprocess.Popen([exe, f"--app={url}"])
                return True
            except Exception:
                continue
    return False


def serve_studio(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    app_mode: bool = False,
    initial_project: Path | str | None = None,
) -> int:
    """Start the local Videofy Studio UI web server."""
    import ipaddress
    import uvicorn

    allow_remote = host not in {"127.0.0.1", "localhost", "::1"}
    if allow_remote:
        print(f"⚠️  Warning: binding Videofy Studio UI to non-loopback host '{host}'.")

    app = create_app(initial_project=initial_project, allow_remote_host=allow_remote)
    try:
        display_host = "127.0.0.1" if ipaddress.ip_address(host).is_unspecified else host
    except ValueError:
        display_host = host
    url = f"http://{display_host}:{port}"

    if open_browser:
        def _open_when_ready() -> None:
            time.sleep(0.8)
            if app_mode and _launch_desktop_app_window(url):
                return
            webbrowser.open(url)

        threading.Thread(target=_open_when_ready, daemon=True).start()

    print(f"\n🎬 Videofy Studio UI v{__version__} listening at {url}")
    print("   Press Ctrl+C to stop.\n")
    uvicorn.run(app, host=host, port=int(port), log_level="warning")
    return 0
