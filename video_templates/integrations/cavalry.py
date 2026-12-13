"""Cavalry GUI Dynamic Rendering & WebServer bridge integration for Videofy.

Workflow (Option B):
  1. Export ``cavalry_cues.json`` (locations, dates, shot durations, beat times)
     alongside ready-to-drop Cavalry JavaScript scripts:
       - ``cavalry_dynamic_pre_render.js`` (Render Queue Pre-Render for Dynamic Rendering)
       - ``cavalry_webserver_bridge.js`` (Cavalry ``api.WebServer`` localhost listener)
  2. Keep Cavalry desktop open and run Dynamic Rendering (or POST cues via
     ``render_template.py --cavalry-trigger`` to the local WebServer bridge) so
     Cavalry exports transparent title cards (ProRes 4444 ``.mov``, ``.png``,
     ``.webm``, or PNG sequences) into the project's ``cavalry_cards`` folder.
  3. ``render_template.py`` / ``cinematic_landscape`` discovers those exported cards
     and composites them cleanly over the graded timeline with alpha blending.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..core.audio import resolve_audio
from ..core.beat_sync import detect_beats
from ..core.conformer import resolve_shot_speed

SCHEMA_VERSION = 1
DEFAULT_BRIDGE_URL = "http://127.0.0.1:8787"
CAVALRY_CARD_EXTENSIONS = (".mov", ".png", ".webm", ".mp4", ".apng")
REPLACE_OVERLAY_MODES = frozenset({"auto", "all", "none"})

_ELEVATION_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\s*(?:FT|M|METERS?)\b", re.IGNORECASE)
_DATE_TOKEN_RE = re.compile(
    r"(?:\bDAY\s*\d+\b|\b\d{1,2}:\d{2}\s*(?:AM|PM)?\b|"
    r"\b(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\s+\d{1,2}(?:,\s*\d{4})?\b|"
    r"\b\d{4}-\d{2}-\d{2}\b|\bEPILOGUE\b|\bPROLOGUE\b|\bDAWN\b|\bSUNSET\b|\bMIDNIGHT\b)",
    re.IGNORECASE,
)


def parse_location_date(
    text: str | None,
    *,
    explicit_location: str | None = None,
    explicit_date: str | None = None,
    explicit_elevation: str | None = None,
) -> dict[str, str]:
    """Split place/caption strings such as ``'UBUD // DAY 1 // 6:30 AM'`` into structured fields."""

    raw = str(text or "").strip()
    parts = [part.strip() for part in re.split(r"\s*//\s*", raw) if part.strip()] if raw else []

    location = str(explicit_location or "").strip()
    date_label = str(explicit_date or "").strip()
    elevation = str(explicit_elevation or "").strip()
    extra_parts: list[str] = []

    for idx, part in enumerate(parts):
        elev_match = _ELEVATION_RE.search(part)
        if elev_match and not elevation:
            elevation = elev_match.group(0).strip()
            remainder = _ELEVATION_RE.sub("", part).strip(" -|/")
            if remainder and not location and idx == 0:
                location = remainder
            elif remainder:
                extra_parts.append(remainder)
            continue

        if _DATE_TOKEN_RE.search(part) and not date_label and (idx > 0 or len(parts) > 1):
            date_label = part
            continue

        if idx == 0 and not location:
            location = part
        elif not date_label and len(parts) == 2 and idx == 1:
            date_label = part
        else:
            extra_parts.append(part)

    if not location and raw:
        location = raw

    return {
        "location": location,
        "date": date_label,
        "elevation": elevation,
        "subtitle": " // ".join(extra_parts),
    }


def _resolve_rel_path(value: str | Path | None, base_dir: Path | None) -> Path | None:
    if not value:
        return None
    candidate = Path(str(value))
    if candidate.is_absolute():
        return candidate
    if base_dir is not None:
        return (base_dir / candidate).resolve()
    return candidate.resolve()


def normalize_cavalry_config(
    raw: Any,
    *,
    base_dir: Path | None = None,
    output_file: Path | None = None,
    footage_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Normalize recipe ``cavalry`` settings with project-relative directory defaults."""

    if raw is None or raw is False:
        return None
    if raw is True:
        cfg: dict[str, Any] = {}
    elif isinstance(raw, Mapping):
        if raw.get("enabled") is False:
            return None
        cfg = dict(raw)
    else:
        raise ValueError("cavalry configuration must be a boolean or mapping")

    anchor_dir = (
        output_file.parent
        if output_file is not None
        else (footage_dir if footage_dir is not None else (base_dir or Path.cwd()))
    )

    cues_file = (
        _resolve_rel_path(cfg.get("cues_file"), base_dir)
        if cfg.get("cues_file")
        else (anchor_dir / "cavalry_cues.json").resolve()
    )
    cards_dir = (
        _resolve_rel_path(cfg.get("cards_dir"), base_dir)
        if cfg.get("cards_dir")
        else (anchor_dir / "cavalry_cards").resolve()
    )
    scripts_dir = (
        _resolve_rel_path(cfg.get("scripts_dir"), base_dir)
        if cfg.get("scripts_dir")
        else (anchor_dir / "cavalry_scripts").resolve()
    )

    replace_mode = str(cfg.get("replace_overlays", "auto")).strip().lower()
    if replace_mode not in REPLACE_OVERLAY_MODES:
        raise ValueError(
            f"cavalry.replace_overlays must be one of {sorted(REPLACE_OVERLAY_MODES)}, got '{replace_mode}'"
        )

    fade_duration = float(cfg.get("fade_duration", 0.25))
    if fade_duration < 0.0:
        raise ValueError("cavalry.fade_duration must be >= 0")

    wait_seconds = float(cfg.get("wait_seconds", 0.0))
    if wait_seconds < 0.0:
        raise ValueError("cavalry.wait_seconds must be >= 0")

    bridge_url = str(cfg.get("bridge_url") or DEFAULT_BRIDGE_URL).strip()
    parsed = urllib.parse.urlparse(bridge_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"cavalry.bridge_url must be an http/https URL, got '{bridge_url}'")

    return {
        "enabled": True,
        "cues_file": cues_file,
        "cards_dir": cards_dir,
        "scripts_dir": scripts_dir,
        "bridge_url": bridge_url.rstrip("/"),
        "render_queue_item": str(cfg["render_queue_item"]).strip() if cfg.get("render_queue_item") else None,
        "replace_overlays": replace_mode,
        "detect_beats": bool(cfg.get("detect_beats", True)),
        "fade_duration": fade_duration,
        "wait_seconds": wait_seconds,
        "poll_interval": max(0.1, float(cfg.get("poll_interval", 0.5))),
        "project_date": str(cfg.get("date") or "").strip(),
        "animate_intro": bool(cfg.get("animate_intro", True)),
        "animate_outro": bool(cfg.get("animate_outro", True)),
        "animate_shots": bool(cfg.get("animate_shots", False)),
        "intro_style": str(cfg.get("intro_style") or "cinematic_title").strip(),
        "outro_style": str(cfg.get("outro_style") or "creator_endcard").strip(),
        "outro_cta": str(cfg.get("outro_cta") or "").strip(),
    }


def _target_resolution(aspect: str) -> str:
    aspect_clean = str(aspect or "16:9").strip()
    if aspect_clean == "9:16":
        return "1080x1920"
    if aspect_clean == "1:1":
        return "1080x1080"
    if aspect_clean == "4:5":
        return "1080x1350"
    return "1920x1080"


def extract_project_beat_times(
    cfg: Mapping[str, Any],
    *,
    max_duration: float | None = None,
) -> dict[str, Any]:
    """Detect musical beat timestamps in seconds for the recipe's music track."""

    track = cfg.get("music") or cfg.get("music_track")
    resolved = resolve_audio(str(track)) if track else None
    if not resolved:
        return {"beats": [], "tempo_estimate_bpm": None, "engine": "none", "track": None}
    try:
        dur = float(max_duration) if max_duration else None
        info = detect_beats(resolved, duration=dur)
        return {
            "beats": [round(float(b), 3) for b in info.get("beats", [])],
            "tempo_estimate_bpm": info.get("tempo_estimate_bpm"),
            "engine": info.get("engine", "unknown"),
            "track": str(resolved),
        }
    except Exception as exc:
        return {"beats": [], "tempo_estimate_bpm": None, "engine": f"error:{exc}", "track": str(resolved)}


def _estimate_shots_without_editorial(cfg: Mapping[str, Any]) -> list[dict[str, Any]]:
    shots = cfg.get("shots") or cfg.get("timeline") or []
    rows: list[dict[str, Any]] = []
    cursor = 0.0
    default_dur = float(cfg.get("clip_duration", 5.0))
    for idx, shot in enumerate(shots):
        if isinstance(shot, Mapping):
            caption = str(shot.get("place") or shot.get("caption") or f"Scene {idx + 1:02d}")
            raw_start = shot.get("start")
            is_auto = (
                shot.get("auto_window") is True
                or (isinstance(raw_start, str) and raw_start.strip().casefold() == "auto")
                or ("start" not in shot and "end" not in shot)
            )
            try:
                _, _, speed = resolve_shot_speed(shot)
            except ValueError:
                speed = 1.0
            if isinstance(shot.get("clips"), list) and shot.get("clips"):
                dur = sum(float(c.get("duration", 3.0)) if isinstance(c, Mapping) else 3.0 for c in shot["clips"])
            elif is_auto:
                dur = float(shot.get("duration", default_dur))
            else:
                st = float(raw_start if raw_start is not None else 0.0)
                en = float(shot.get("end", st + float(shot.get("duration", default_dur)) * speed))
                dur = max(0.1, (en - st) / speed)
            trans_dur = float(shot.get("transition_duration", 0.6)) if (shot.get("transition") and idx > 0) else 0.0
            cursor = max(0.0, cursor - min(trans_dur, dur * 0.45))
        else:
            caption = str(shot[3]) if isinstance(shot, (list, tuple)) and len(shot) > 3 else f"Scene {idx + 1:02d}"
            dur = default_dur
        rows.append({
            "index": idx,
            "role": "shot",
            "start_seconds": round(cursor, 3),
            "duration_seconds": round(dur, 3),
            "caption": caption,
        })
        cursor += dur
    return rows


def _make_cue_record(
    *,
    dynamic_index: int,
    cue_id: str,
    role: str,
    shot_index: int | None,
    story_role: str,
    title: str,
    subtitle: str,
    location: str,
    date_label: str,
    elevation: str,
    caption: str,
    start_seconds: float,
    duration_seconds: float,
    fps: float,
    all_beats: list[float],
    transition: str | None = None,
    speed_ramp: Any = None,
    camera_motion: str | None = None,
    explicit_card: str | None = None,
    animate: bool = False,
    handle: str = "",
    cta: str = "",
    motion_style: str = "",
    aspect: str = "16:9",
) -> dict[str, Any]:
    start_r = round(max(0.0, float(start_seconds)), 3)
    dur_r = round(max(0.1, float(duration_seconds)), 3)
    end_r = round(start_r + dur_r, 3)
    local_beats = [b for b in all_beats if start_r - 0.02 <= b <= end_r + 0.02]
    rel_beats = [round(max(0.0, b - start_r), 3) for b in local_beats]
    return {
        "dynamic_index": dynamic_index,
        "id": cue_id,
        "role": role,
        "shot_index": shot_index,
        "story_role": story_role,
        "title": title,
        "subtitle": subtitle,
        "location": location,
        "date": date_label,
        "elevation": elevation,
        "caption": caption,
        "handle": handle,
        "cta": cta,
        "animate": bool(animate),
        "motion_style": motion_style,
        "aspect": aspect,
        "start_seconds": start_r,
        "end_seconds": end_r,
        "duration_seconds": dur_r,
        "start_frame": int(round(start_r * fps)),
        "end_frame": int(round(end_r * fps)),
        "duration_frames": max(1, int(round(dur_r * fps))),
        "beat_times": local_beats,
        "relative_beat_times": rel_beats,
        "beat_frames": [int(round(b * fps)) for b in local_beats],
        "transition": transition,
        "speed_ramp": speed_ramp,
        "camera_motion": camera_motion,
        "expected_file": f"card_{dynamic_index:02d}_{cue_id}.mov",
        "cavalry_card": explicit_card,
    }


def build_cavalry_cues(
    cfg: Mapping[str, Any],
    *,
    story_plan: Any | None = None,
    beat_times: Iterable[float] | None = None,
    tempo_bpm: float | None = None,
    fps: float = 24.0,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Compile a Videofy recipe and StoryPlan into a Cavalry Dynamic Rendering JSON payload."""

    from ..core.story_planner import build_story_plan

    project_dir = base_dir or (Path(cfg["_project_dir"]) if cfg.get("_project_dir") else None)
    output_file = _resolve_rel_path(cfg.get("output_file") or cfg.get("output"), project_dir)
    footage_dir = _resolve_rel_path(cfg.get("footage_dir") or cfg.get("footage"), project_dir)
    cav_cfg = normalize_cavalry_config(
        cfg.get("cavalry") if cfg.get("cavalry") is not None else True,
        base_dir=project_dir,
        output_file=output_file,
        footage_dir=footage_dir,
    )
    assert cav_cfg is not None

    plan = story_plan
    if plan is None and isinstance(cfg.get("editorial"), Mapping):
        plan = build_story_plan(cfg)

    if plan is not None:
        beat_rows = [
            {
                "index": beat.index,
                "role": beat.role,
                "start_seconds": beat.start_seconds,
                "duration_seconds": beat.duration_seconds,
                "caption": beat.caption,
            }
            for beat in plan.beats
        ]
        total_dur = float(plan.projected_duration_seconds)
    else:
        beat_rows = _estimate_shots_without_editorial(cfg)
        total_dur = max((row["start_seconds"] + row["duration_seconds"] for row in beat_rows), default=0.0)

    max_dur = cfg.get("max_duration") or cfg.get("duration")
    if max_dur and float(max_dur) > 0:
        total_dur = min(total_dur, float(max_dur)) if total_dur > 0 else float(max_dur)

    if beat_times is not None:
        clean_beats = sorted(round(float(b), 3) for b in beat_times if 0.0 <= float(b) <= max(total_dur, 0.0) + 1.0)
    elif cav_cfg["detect_beats"]:
        detected = extract_project_beat_times(cfg, max_duration=total_dur or None)
        clean_beats = detected["beats"]
        if tempo_bpm is None:
            tempo_bpm = detected.get("tempo_estimate_bpm")
    else:
        clean_beats = []

    aspect = str(cfg.get("aspect", "16:9"))
    resolution = _target_resolution(aspect)
    project_date = str(cfg.get("date") or cav_cfg.get("project_date") or "").strip()
    title = str(cfg.get("title") or "").strip()
    subtitle = str(cfg.get("subtitle") or "").strip()
    handle = str(cfg.get("handle") or "").strip()
    outro_title = str(cfg.get("outro_title") or "").strip()
    outro_subtitle = str(cfg.get("outro_subtitle") or "").strip()
    default_cta = "FOLLOW FOR MORE REELS" if aspect == "9:16" else "SUBSCRIBE  •  MORE EPISODES"
    outro_cta = str(cfg.get("outro_cta") or cav_cfg.get("outro_cta") or default_cta).strip()
    shots = list(cfg.get("shots") or cfg.get("timeline") or [])

    cues: list[dict[str, Any]] = []
    dyn_idx = 0

    if title or subtitle:
        intro_parsed = parse_location_date(
            title,
            explicit_location=str(cfg.get("location") or "") or None,
            explicit_date=project_date or None,
        )
        intro_sub_parsed = parse_location_date(subtitle, explicit_date=project_date or None)
        intro_dur = min(4.2, max(1.5, total_dur - 1.0)) if total_dur > 1.5 else max(1.0, total_dur)
        cues.append(
            _make_cue_record(
                dynamic_index=dyn_idx,
                cue_id="intro",
                role="intro",
                shot_index=None,
                story_role="hook",
                title=title,
                subtitle=subtitle,
                location=intro_parsed["location"] or title,
                date_label=intro_parsed["date"] or intro_sub_parsed["date"] or project_date,
                elevation=intro_parsed["elevation"] or intro_sub_parsed["elevation"],
                caption=title,
                start_seconds=0.4,
                duration_seconds=intro_dur,
                fps=fps,
                all_beats=clean_beats,
                explicit_card=str(cav_cfg.get("intro_card") or "") or None,
                animate=bool(cav_cfg.get("animate_intro", True)),
                handle=handle,
                cta="",
                motion_style=str(cav_cfg.get("intro_style") or "cinematic_title"),
                aspect=aspect,
            )
        )
        dyn_idx += 1

    for row in beat_rows:
        s_idx = int(row["index"])
        shot = shots[s_idx] if s_idx < len(shots) and isinstance(shots[s_idx], Mapping) else {}
        raw_place = str(shot.get("place") or row.get("caption") or "").strip()
        raw_cap = str(shot.get("caption") or row.get("caption") or "").strip()
        parsed = parse_location_date(
            raw_place or raw_cap,
            explicit_location=shot.get("location"),
            explicit_date=shot.get("date"),
            explicit_elevation=shot.get("elevation"),
        )
        shot_explicit_card = shot.get("cavalry_card") or shot.get("title_card")
        cues.append(
            _make_cue_record(
                dynamic_index=dyn_idx,
                cue_id=f"shot_{s_idx + 1:02d}",
                role="shot",
                shot_index=s_idx,
                story_role=str(row.get("role", "development")),
                title=parsed["location"],
                subtitle=str(shot.get("subtitle") or parsed["subtitle"] or ""),
                location=parsed["location"],
                date_label=parsed["date"] or project_date,
                elevation=parsed["elevation"],
                caption=raw_cap or raw_place,
                start_seconds=float(row["start_seconds"]),
                duration_seconds=float(row["duration_seconds"]),
                fps=fps,
                all_beats=clean_beats,
                transition=shot.get("transition"),
                speed_ramp=shot.get("speed_ramp"),
                camera_motion=shot.get("camera_motion"),
                explicit_card=str(shot_explicit_card) if shot_explicit_card else None,
                animate=bool(cav_cfg.get("animate_shots", False)),
                handle=handle,
                aspect=aspect,
            )
        )
        dyn_idx += 1

    if outro_title or outro_subtitle or handle:
        eff_outro_title = outro_title or title or str(cfg.get("name") or "THANKS FOR WATCHING")
        eff_outro_sub = outro_subtitle or (f"Follow the journey • {handle}" if handle else "")
        outro_start = max(0.0, total_dur - 4.5)
        outro_end = max(outro_start + 1.0, total_dur - 0.3)
        cues.append(
            _make_cue_record(
                dynamic_index=dyn_idx,
                cue_id="outro",
                role="outro",
                shot_index=None,
                story_role="payoff",
                title=eff_outro_title,
                subtitle=eff_outro_sub,
                location=eff_outro_title,
                date_label=project_date,
                elevation="",
                caption=eff_outro_title,
                start_seconds=outro_start,
                duration_seconds=outro_end - outro_start,
                fps=fps,
                all_beats=clean_beats,
                explicit_card=str(cav_cfg.get("outro_card") or "") or None,
                animate=bool(cav_cfg.get("animate_outro", True)),
                handle=handle,
                cta=outro_cta,
                motion_style=str(cav_cfg.get("outro_style") or "creator_endcard"),
                aspect=aspect,
            )
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "generator": "videofy",
        "project": {
            "name": str(cfg.get("name", "Unnamed project")),
            "preset": str(cfg.get("preset", "cinematic_landscape")),
            "aspect": aspect,
            "resolution": resolution,
            "fps": round(float(fps), 3),
            "duration_seconds": round(total_dur, 3),
            "title": title,
            "subtitle": subtitle,
            "outro_title": outro_title,
            "outro_subtitle": outro_subtitle,
            "handle": str(cfg.get("handle", "")),
            "grade": str(cfg.get("grade") or cfg.get("grade_preset") or "clean_landscape"),
            "date": project_date,
            "cues_file": str(cav_cfg["cues_file"]),
            "cards_dir": str(cav_cfg["cards_dir"]),
        },
        "beat_times": clean_beats,
        "beat_frames": [int(round(b * fps)) for b in clean_beats],
        "tempo_bpm": tempo_bpm,
        "dynamic_rendering": {
            "count": len(cues),
            "range_spec": f"0,{max(0, len(cues) - 1)}",
        },
        "cues": cues,
    }


def render_dynamic_pre_render_js(cues_path: Path, cards_dir: Path) -> str:
    """Generate a Cavalry Pre-Render Script driving Dynamic Rendering from ``cavalry_cues.json``."""

    cues_posix = cues_path.resolve().as_posix()
    cards_posix = cards_dir.resolve().as_posix()
    return f'''// Videofy -> Cavalry Dynamic Rendering Pre-Render Script
// Attach under: Render Manager -> Render Queue Item -> Scripts -> Pre-Render
// Set Dynamic Render Range to "0,<N-1>" (see dynamic_rendering.range_spec in cavalry_cues.json).

var CUES_FILE = "{cues_posix}";
var CARDS_DIR = "{cards_posix}";

// Map these layer names in your Cavalry (.cv) scene to drive text & metadata cleanly:
var LAYER_BINDINGS = {{
    location: "LocationText",
    date: "DateText",
    subtitle: "SubtitleText",
    caption: "CaptionText"
}};

function applyTextIfPresent(layerName, attrName, value) {{
    if (!layerName || value === undefined || value === null) return;
    try {{
        var attrs = {{}};
        attrs[attrName] = String(value);
        api.set(layerName, attrs);
    }} catch (err) {{
        console.log("[Videofy] Skipped binding '" + layerName + "': " + err);
    }}
}}

(function runDynamicCuePreRender() {{
    var idx = 0;
    try {{
        idx = Number(api.getDynamicIndex());
    }} catch (err) {{
        idx = 0;
    }}

    var raw = api.readFromFile(CUES_FILE);
    if (!raw) {{
        console.warn("[Videofy] Empty or missing cues JSON: " + CUES_FILE);
        return;
    }}
    var payload = JSON.parse(raw);
    var cues = payload.cues || [];
    if (idx < 0 || idx >= cues.length) {{
        console.warn("[Videofy] Dynamic index " + idx + " out of range (0.." + (cues.length - 1) + ")");
        return;
    }}

    var cue = cues[idx];
    applyTextIfPresent(LAYER_BINDINGS.location, "text", cue.location || cue.title || "");
    applyTextIfPresent(LAYER_BINDINGS.date, "text", cue.date || cue.elevation || "");
    applyTextIfPresent(LAYER_BINDINGS.subtitle, "text", cue.subtitle || "");
    applyTextIfPresent(LAYER_BINDINGS.caption, "text", cue.caption || "");

    console.log(
        "[Videofy] Prepared Dynamic Cue #" + idx +
        " (" + cue.id + ", t=" + cue.start_seconds + "s, dur=" + cue.duration_seconds +
        "s) -> expected output: " + CARDS_DIR + "/" + cue.expected_file
    );
}})();
'''


def render_webserver_bridge_js(
    cues_path: Path,
    cards_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
) -> str:
    """Generate a Cavalry ``api.WebServer`` UI script to render transparent cue cards."""

    cues_posix = cues_path.resolve().as_posix()
    cards_posix = cards_dir.resolve().as_posix()
    return f'''// Videofy -> Cavalry WebServer Bridge UI Script
// Install into Cavalry Scripts folder (e.g. %APPDATA%/Cavalry/Scripts/Videofy/Videofy Bridge.js)
// and open via Window -> Scripts -> Videofy -> Videofy Bridge.
// Listens on http://{host}:{port}/post for JSON commands from render_template.py --cavalry-trigger.

var BRIDGE_HOST = "{host}";
var BRIDGE_PORT = {int(port)};
var DEFAULT_CUES_FILE = "{cues_posix}";
var DEFAULT_CARDS_DIR = "{cards_posix}";

var LAYER_BINDINGS = {{
    location: "LocationText",
    date: "DateText",
    subtitle: "SubtitleText",
    caption: "CaptionText"
}};

var server = new api.WebServer();

ui.setTitle("Videofy Cavalry Bridge");
var statusLabel = new ui.Label("Starting listener on http://" + BRIDGE_HOST + ":" + BRIDGE_PORT + "/post ...");
var infoLabel = new ui.Label("Cues: " + DEFAULT_CUES_FILE);
var toggleButton = new ui.Button("Stop Server");
var renderNowButton = new ui.Button("Render Default Cues Now");

function _stripMediaExt(pathStr) {{
    return String(pathStr).replace(/\\.(png|mov|mp4|webm|apng)$/i, "");
}}

function applyText(layerName, value) {{
    if (!layerName || value === undefined || value === null) return false;
    try {{
        api.set(layerName, {{ "text": String(value) }});
        return true;
    }} catch (err) {{
        return false;
    }}
}}

function _hasCustomTemplateLayers() {{
    var bound = false;
    try {{
        var layers = api.getCompLayers(false) || [];
        for (var i = 0; i < layers.length; i++) {{
            var name = "";
            try {{
                name = api.getNiceName(layers[i]);
            }} catch (e) {{
                name = "";
            }}
            if (name === LAYER_BINDINGS.location || name === LAYER_BINDINGS.caption || name === LAYER_BINDINGS.subtitle) {{
                bound = true;
                break;
            }}
        }}
    }} catch (err) {{
        bound = false;
    }}
    return bound;
}}

function _deleteTempLayers(layerIds) {{
    for (var i = layerIds.length - 1; i >= 0; i--) {{
        try {{
            api.deleteLayer(layerIds[i]);
        }} catch (err) {{
            // Ignore already removed helper nodes
        }}
    }}
}}

function _clearCompLayers(compId) {{
    try {{
        api.setActiveComp(compId);
        var layers = api.getCompLayers(false) || [];
        _deleteTempLayers(layers);
    }} catch (err) {{
        // Ignore cleanup failures
    }}
}}

function _kf(layerId, frame, attrs) {{
    try {{
        api.keyframe(layerId, frame, attrs);
    }} catch (err) {{
        // Fallback silently if attribute path differs across node types
    }}
}}

function _ease(layerId, attrName, frame, easingName) {{
    try {{
        api.magicEasing(layerId, attrName, frame, easingName);
    }} catch (err) {{
        // Ignore if single-frame or unsupported easing
    }}
}}

function _setFadeKeys(layerId, totalFrames, inStart, inEnd, outStart, peakOpacity) {{
    var peak = (peakOpacity === undefined) ? 100 : peakOpacity;
    _kf(layerId, Math.max(0, inStart), {{ "opacity": 0 }});
    _kf(layerId, Math.max(inStart + 1, inEnd), {{ "opacity": peak }});
    _ease(layerId, "opacity", Math.max(0, inStart), "SlowOut");
    if (outStart < totalFrames - 1) {{
        _kf(layerId, outStart, {{ "opacity": peak }});
        _kf(layerId, totalFrames - 1, {{ "opacity": 0 }});
        _ease(layerId, "opacity", outStart, "SlowIn");
    }}
}}

function _renderAnimatedIntro(cue, seqStem, cardsDir, compId, compW, compH, fps, projectHandle) {{
    var created = [];
    var dur = Math.max(1.5, Math.min(4.8, Number(cue.duration_seconds || 3.8)));
    var totalFrames = Math.max(36, Math.round(dur * fps));
    var isVertical = compH > compW;
    var exitStart = Math.max(24, totalFrames - 12);

    var headlineText = String(cue.title || cue.location || cue.caption || "NEW EPISODE").toUpperCase();
    var subText = String(cue.subtitle || cue.date || "");
    var handleText = String(cue.handle || projectHandle || "").toUpperCase();
    var kickerText = handleText ? (handleText + (cue.date ? ("  •  " + String(cue.date).toUpperCase()) : "")) : String(cue.date || "TRAVEL DIARY").toUpperCase();

    var plateW = isVertical ? Math.round(compW * 0.84) : Math.min(1260, Math.max(820, headlineText.length * 44 + 260));
    var plateH = isVertical ? 340 : 280;
    var titleSize = isVertical ? (headlineText.length > 18 ? 44 : 54) : (headlineText.length > 22 ? 56 : 70);
    var subSize = isVertical ? 23 : 27;

    _clearCompLayers(compId);
    try {{
        api.set(compId, {{
            "resolution": [compW, compH],
            "backgroundColor": "#00000000",
            "fps": fps,
            "endFrame": totalFrames,
            "playbackEnd": totalFrames
        }});
    }} catch (err) {{
        // Ignore if comp properties locked
    }}

    // 1. Sleek frosted dark backdrop pill/plate
    var plateId = api.primitive("rectangle", "VideofyIntroPlate");
    created.push(plateId);
    api.set(plateId, {{
        "generator.dimensions": [plateW, plateH],
        "generator.cornerRadius": 22,
        "position": [0, 0],
        "material.materialColor": "#0A0D14",
        "material.materialColor.a": 200
    }});
    _kf(plateId, 0, {{ "scale.x": 0.78, "scale.y": 0.90 }});
    _kf(plateId, 14, {{ "scale.x": 1.0, "scale.y": 1.0 }});
    _ease(plateId, "scale.x", 0, "SlowOut");
    _ease(plateId, "scale.y", 0, "SlowOut");
    _kf(plateId, exitStart, {{ "scale.x": 1.0, "scale.y": 1.0 }});
    _kf(plateId, totalFrames - 1, {{ "scale.x": 0.88, "scale.y": 0.94 }});
    _ease(plateId, "scale.x", exitStart, "SlowIn");
    _setFadeKeys(plateId, totalFrames, 0, 10, exitStart, 100);

    // 2. Animated gold trim frame sweeping around perimeter
    var frameId = api.primitive("rectangle", "VideofyIntroTrim");
    created.push(frameId);
    api.setFill(frameId, false);
    api.setStroke(frameId, true);
    api.set(frameId, {{
        "generator.dimensions": [plateW - 14, plateH - 14],
        "generator.cornerRadius": 18,
        "position": [0, 0],
        "stroke.strokeColor": "#F4C25B",
        "stroke.width": 3,
        "stroke.trim": true
    }});
    _kf(frameId, 0, {{ "stroke.trimEnd": 0 }});
    _kf(frameId, 24, {{ "stroke.trimEnd": 100 }});
    _ease(frameId, "stroke.trimEnd", 0, "SlowInSlowOut");
    _kf(frameId, exitStart, {{ "stroke.trim": 0 }});
    _setFadeKeys(frameId, totalFrames, 2, 10, exitStart, 95);

    // 3. Expanding gold divider rule
    var ruleW = isVertical ? 140 : 180;
    var ruleY = subText ? (isVertical ? 54 : 52) : 44;
    var ruleId = api.primitive("rectangle", "VideofyIntroRule");
    created.push(ruleId);
    api.set(ruleId, {{
        "generator.dimensions": [ruleW, 4],
        "generator.cornerRadius": 2,
        "position": [0, ruleY],
        "material.materialColor": "#F4C25B"
    }});
    _kf(ruleId, 3, {{ "scale.x": 0.0 }});
    _kf(ruleId, 16, {{ "scale.x": 1.0 }});
    _ease(ruleId, "scale.x", 3, "SlowOut");
    _kf(ruleId, exitStart, {{ "scale.x": 1.0 }});
    _kf(ruleId, totalFrames - 1, {{ "scale.x": 0.0 }});
    _setFadeKeys(ruleId, totalFrames, 3, 10, exitStart, 100);

    // 4. Flanking diamond compass markers
    var diamondOffset = Math.round(plateW * 0.43);
    for (var side = -1; side <= 1; side += 2) {{
        var diaId = api.primitive("polygon", side < 0 ? "VideofyIntroDiamondL" : "VideofyIntroDiamondR");
        created.push(diaId);
        api.set(diaId, {{
            "generator.sides": 4,
            "generator.radius": [9, 9],
            "position.y": ruleY,
            "material.materialColor": "#F4C25B"
        }});
        _kf(diaId, 5, {{ "position.x": side * 40, "rotation": 0 }});
        _kf(diaId, 20, {{ "position.x": side * diamondOffset, "rotation": 45 * side }});
        _ease(diaId, "position.x", 5, "SlowOut");
        _kf(diaId, exitStart, {{ "position.x": side * diamondOffset }});
        _kf(diaId, totalFrames - 1, {{ "position.x": side * 60 }});
        _setFadeKeys(diaId, totalFrames, 5, 13, exitStart, 90);
    }}

    // 5. Creator handle / episode kicker
    var kickerLayer = api.create("textShape", "VideofyIntroKicker");
    created.push(kickerLayer);
    api.set(kickerLayer, {{
        "text": kickerText,
        "fontSize": isVertical ? 17 : 18,
        "font.style": "Bold",
        "horizontalAlignment": 1,
        "verticalAlignment": 1,
        "autoWidth": true,
        "autoHeight": true,
        "position.x": 0,
        "material.materialColor": "#F4C25B"
    }});
    var kickerY = ruleY + 34;
    _kf(kickerLayer, 5, {{ "position.y": kickerY - 14 }});
    _kf(kickerLayer, 17, {{ "position.y": kickerY }});
    _ease(kickerLayer, "position.y", 5, "SlowOut");
    _setFadeKeys(kickerLayer, totalFrames, 5, 14, exitStart, 100);

    // 6. Main kinetic headline
    var titleLayer = api.create("textShape", "VideofyIntroTitle");
    created.push(titleLayer);
    api.set(titleLayer, {{
        "text": headlineText,
        "fontSize": titleSize,
        "font.style": "Bold",
        "horizontalAlignment": 1,
        "verticalAlignment": 1,
        "autoWidth": true,
        "autoHeight": true,
        "position.x": 0,
        "material.materialColor": "#FFFFFF"
    }});
    var titleY = subText ? -4 : -14;
    _kf(titleLayer, 6, {{ "position.y": titleY - 32 }});
    _kf(titleLayer, 19, {{ "position.y": titleY }});
    _ease(titleLayer, "position.y", 6, "SlowOut");
    _kf(titleLayer, exitStart, {{ "position.y": titleY + 3 }});
    _kf(titleLayer, totalFrames - 1, {{ "position.y": titleY - 22 }});
    _setFadeKeys(titleLayer, totalFrames, 6, 15, exitStart, 100);

    // 7. Staggered subtitle reveal
    if (subText) {{
        var subLayer = api.create("textShape", "VideofyIntroSub");
        created.push(subLayer);
        api.set(subLayer, {{
            "text": subText,
            "fontSize": subSize,
            "horizontalAlignment": 1,
            "verticalAlignment": 1,
            "autoWidth": true,
            "autoHeight": true,
            "position.x": 0,
            "material.materialColor": "#E5E7EB"
        }});
        var subY = -66;
        _kf(subLayer, 10, {{ "position.y": subY - 24 }});
        _kf(subLayer, 23, {{ "position.y": subY }});
        _ease(subLayer, "position.y", 10, "SlowOut");
        _kf(subLayer, exitStart, {{ "position.y": subY + 2 }});
        _kf(subLayer, totalFrames - 1, {{ "position.y": subY - 18 }});
        _setFadeKeys(subLayer, totalFrames, 10, 19, exitStart, 100);
    }}

    for (var f = 0; f < totalFrames; f++) {{
        api.setFrame(f);
        var fPad = String(f).padStart(4, "0");
        api.renderPNGFrame(cardsDir + "/" + seqStem + "_" + fPad, 100);
    }}
    _deleteTempLayers(created);
    return {{ frameCount: totalFrames, firstFile: seqStem + "_0000.png", pattern: cardsDir + "/" + seqStem + "_%04d.png" }};
}}

function _renderAnimatedOutro(cue, seqStem, cardsDir, compId, compW, compH, fps, projectHandle) {{
    var created = [];
    var dur = Math.max(2.0, Math.min(5.0, Number(cue.duration_seconds || 4.2)));
    var totalFrames = Math.max(48, Math.round(dur * fps));
    var isVertical = compH > compW;
    var exitStart = Math.max(30, totalFrames - 12);

    var headlineText = String(cue.title || "THANKS FOR WATCHING").toUpperCase();
    var handleText = String(cue.handle || projectHandle || "").toUpperCase();
    var ctaText = String(cue.cta || (isVertical ? "FOLLOW FOR MORE REELS" : "SUBSCRIBE  •  MORE EPISODES")).toUpperCase();
    var subText = String(cue.subtitle || "");

    var cardW = isVertical ? Math.round(compW * 0.86) : 1080;
    var cardH = isVertical ? 430 : 350;
    var haloR = isVertical ? 260 : 285;

    _clearCompLayers(compId);
    try {{
        api.set(compId, {{
            "resolution": [compW, compH],
            "backgroundColor": "#00000000",
            "fps": fps,
            "endFrame": totalFrames,
            "playbackEnd": totalFrames
        }});
    }} catch (err) {{
        // Ignore if comp properties locked
    }}

    // 1. Animated rotating halo ring around creator end-card
    var haloId = api.primitive("ellipse", "VideofyOutroHalo");
    created.push(haloId);
    api.setFill(haloId, false);
    api.setStroke(haloId, true);
    api.set(haloId, {{
        "generator.radius": [haloR, haloR],
        "position": [0, 0],
        "stroke.strokeColor": "#F4C25B",
        "stroke.width": 3,
        "stroke.trim": true
    }});
    _kf(haloId, 0, {{ "stroke.trimEnd": 0, "rotation": -25 }});
    _kf(haloId, 26, {{ "stroke.trimEnd": 85 }});
    _kf(haloId, totalFrames - 1, {{ "rotation": 40 }});
    _ease(haloId, "stroke.trimEnd", 0, "SlowInSlowOut");
    _setFadeKeys(haloId, totalFrames, 0, 12, exitStart, 45);

    // 2. Dark frosted creator end-card plate
    var cardId = api.primitive("rectangle", "VideofyOutroPlate");
    created.push(cardId);
    api.set(cardId, {{
        "generator.dimensions": [cardW, cardH],
        "generator.cornerRadius": 26,
        "position": [0, 0],
        "material.materialColor": "#0A0D14",
        "material.materialColor.a": 212
    }});
    _kf(cardId, 0, {{ "scale.x": 0.86, "scale.y": 0.86 }});
    _kf(cardId, 15, {{ "scale.x": 1.0, "scale.y": 1.0 }});
    _ease(cardId, "scale.x", 0, "SlowOut");
    _ease(cardId, "scale.y", 0, "SlowOut");
    _kf(cardId, exitStart, {{ "scale.x": 1.0, "scale.y": 1.0 }});
    _kf(cardId, totalFrames - 1, {{ "scale.x": 0.90, "scale.y": 0.90 }});
    _setFadeKeys(cardId, totalFrames, 0, 10, exitStart, 100);

    // 3. Sweeping gold hairline border
    var borderId = api.primitive("rectangle", "VideofyOutroBorder");
    created.push(borderId);
    api.setFill(borderId, false);
    api.setStroke(borderId, true);
    api.set(borderId, {{
        "generator.dimensions": [cardW - 16, cardH - 16],
        "generator.cornerRadius": 20,
        "position": [0, 0],
        "stroke.strokeColor": "#F4C25B",
        "stroke.width": 2.5,
        "stroke.trim": true
    }});
    _kf(borderId, 2, {{ "stroke.trimEnd": 0 }});
    _kf(borderId, 24, {{ "stroke.trimEnd": 100 }});
    _ease(borderId, "stroke.trimEnd", 2, "SlowInSlowOut");
    _setFadeKeys(borderId, totalFrames, 2, 10, exitStart, 95);

    // 4. Micro kicker ("END OF EPISODE // NEXT ADVENTURE")
    var kickerId = api.create("textShape", "VideofyOutroKicker");
    created.push(kickerId);
    api.set(kickerId, {{
        "text": "THANKS FOR WATCHING",
        "fontSize": isVertical ? 17 : 18,
        "font.style": "Bold",
        "horizontalAlignment": 1,
        "verticalAlignment": 1,
        "autoWidth": true,
        "autoHeight": true,
        "position": [0, isVertical ? 128 : 104],
        "material.materialColor": "#F4C25B"
    }});
    _setFadeKeys(kickerId, totalFrames, 5, 14, exitStart, 100);

    // 5. End-card headline
    var titleSize = isVertical ? (headlineText.length > 18 ? 42 : 50) : (headlineText.length > 22 ? 48 : 58);
    var headY = isVertical ? 66 : 48;
    var headId = api.create("textShape", "VideofyOutroTitle");
    created.push(headId);
    api.set(headId, {{
        "text": headlineText,
        "fontSize": titleSize,
        "font.style": "Bold",
        "horizontalAlignment": 1,
        "verticalAlignment": 1,
        "autoWidth": true,
        "autoHeight": true,
        "position.x": 0,
        "material.materialColor": "#FFFFFF"
    }});
    _kf(headId, 7, {{ "position.y": headY - 26 }});
    _kf(headId, 20, {{ "position.y": headY }});
    _ease(headId, "position.y", 7, "SlowOut");
    _setFadeKeys(headId, totalFrames, 7, 16, exitStart, 100);

    // 6. Creator Follow / Subscribe Pill (overshoot pop!)
    var pillLabel = handleText || "FOLLOW THE JOURNEY";
    var pillW = Math.max(360, Math.min(cardW - 120, pillLabel.length * 22 + 120));
    var pillY = isVertical ? -22 : -26;
    var pillId = api.primitive("rectangle", "VideofyOutroPill");
    created.push(pillId);
    api.set(pillId, {{
        "generator.dimensions": [pillW, 60],
        "generator.cornerRadius": 30,
        "position": [0, pillY],
        "material.materialColor": "#F4C25B"
    }});
    _kf(pillId, 12, {{ "scale.x": 0.4, "scale.y": 0.4 }});
    _kf(pillId, 22, {{ "scale.x": 1.06, "scale.y": 1.06 }});
    _kf(pillId, 28, {{ "scale.x": 1.0, "scale.y": 1.0 }});
    _ease(pillId, "scale.x", 12, "SlowOut");
    _ease(pillId, "scale.y", 12, "SlowOut");
    _setFadeKeys(pillId, totalFrames, 12, 18, exitStart, 100);

    var pillTextId = api.create("textShape", "VideofyOutroPillText");
    created.push(pillTextId);
    api.set(pillTextId, {{
        "text": pillLabel,
        "fontSize": isVertical ? 24 : 25,
        "font.style": "Bold",
        "horizontalAlignment": 1,
        "verticalAlignment": 1,
        "autoWidth": true,
        "autoHeight": true,
        "position": [0, pillY],
        "material.materialColor": "#0A0D14"
    }});
    _kf(pillTextId, 12, {{ "scale.x": 0.4, "scale.y": 0.4 }});
    _kf(pillTextId, 22, {{ "scale.x": 1.06, "scale.y": 1.06 }});
    _kf(pillTextId, 28, {{ "scale.x": 1.0, "scale.y": 1.0 }});
    _ease(pillTextId, "scale.x", 12, "SlowOut");
    _ease(pillTextId, "scale.y", 12, "SlowOut");
    _setFadeKeys(pillTextId, totalFrames, 12, 18, exitStart, 100);

    // 7. Sub-CTA line
    var ctaY = isVertical ? -104 : -96;
    var ctaLayer = api.create("textShape", "VideofyOutroCTA");
    created.push(ctaLayer);
    api.set(ctaLayer, {{
        "text": ctaText,
        "fontSize": isVertical ? 19 : 20,
        "font.style": "Bold",
        "horizontalAlignment": 1,
        "verticalAlignment": 1,
        "autoWidth": true,
        "autoHeight": true,
        "position": [0, ctaY],
        "material.materialColor": "#E5E7EB"
    }});
    _setFadeKeys(ctaLayer, totalFrames, 18, 28, exitStart, 95);

    if (subText && subText.toUpperCase() !== pillLabel && !subText.toUpperCase().includes(handleText)) {{
        var subLayer = api.create("textShape", "VideofyOutroSub");
        created.push(subLayer);
        api.set(subLayer, {{
            "text": subText,
            "fontSize": 18,
            "horizontalAlignment": 1,
            "verticalAlignment": 1,
            "autoWidth": true,
            "autoHeight": true,
            "position": [0, ctaY - 34],
            "material.materialColor": "#9CA3AF"
        }});
        _setFadeKeys(subLayer, totalFrames, 20, 30, exitStart, 85);
    }}

    for (var f = 0; f < totalFrames; f++) {{
        api.setFrame(f);
        var fPad = String(f).padStart(4, "0");
        api.renderPNGFrame(cardsDir + "/" + seqStem + "_" + fPad, 100);
    }}
    _deleteTempLayers(created);
    return {{ frameCount: totalFrames, firstFile: seqStem + "_0000.png", pattern: cardsDir + "/" + seqStem + "_%04d.png" }};
}}

function _renderAutoCuePng(cue, outNoExt, compId, compW, compH) {{
    var created = [];
    var role = String(cue.role || "shot_overlay");
    var isTitleCard = (role === "intro" || role === "outro");

    _clearCompLayers(compId);
    try {{
        api.set(compId, {{
            "resolution": [compW, compH],
            "backgroundColor": "#00000000"
        }});
    }} catch (err) {{
        // Ignore if backgroundColor already transparent
    }}

    if (isTitleCard) {{
        var headlineText = String(cue.title || cue.location || cue.caption || "");
        var subText = String(cue.subtitle || cue.date || "");

        var bandId = api.primitive("rectangle", "VideofyCardBand");
        created.push(bandId);
        api.set(bandId, {{
            "generator.dimensions": [Math.round(compW * 0.72), 230],
            "generator.cornerRadius": 18,
            "position": [0, 0],
            "material.materialColor": "#0B0E14",
            "material.materialColor.a": 190
        }});

        var ruleId = api.primitive("rectangle", "VideofyCardRule");
        created.push(ruleId);
        api.set(ruleId, {{
            "generator.dimensions": [140, 4],
            "position": [0, 48],
            "material.materialColor": "#F4C25B"
        }});

        var titleLayer = api.create("textShape", "VideofyTitle");
        created.push(titleLayer);
        api.set(titleLayer, {{
            "text": headlineText.toUpperCase(),
            "fontSize": role === "intro" ? 74 : 62,
            "font.style": "Bold",
            "horizontalAlignment": 1,
            "verticalAlignment": 1,
            "autoWidth": true,
            "autoHeight": true,
            "position": [0, subText ? 8 : 0],
            "material.materialColor": "#FFFFFF"
        }});

        if (subText) {{
            var subLayer = api.create("textShape", "VideofySubtitle");
            created.push(subLayer);
            api.set(subLayer, {{
                "text": subText,
                "fontSize": 28,
                "horizontalAlignment": 1,
                "verticalAlignment": 1,
                "autoWidth": true,
                "autoHeight": true,
                "position": [0, -56],
                "material.materialColor": "#E5E7EB"
            }});
        }}
    }} else {{
        var loc = String(cue.location || cue.caption || "").toUpperCase();
        var metaParts = [];
        if (cue.date) metaParts.push(String(cue.date).toUpperCase());
        if (cue.elevation) metaParts.push(String(cue.elevation).toUpperCase());
        var metaLine = metaParts.join("  //  ");

        var estWidth = Math.max(380, Math.min(820, Math.max(loc.length, metaLine.length) * 20 + 96));
        var boxHeight = metaLine ? 88 : 58;
        var marginX = Math.round(compW * 0.5 - estWidth * 0.5 - 64);
        var marginY = -Math.round(compH * 0.5 - 154);

        var pillId = api.primitive("rectangle", "VideofyLowerThirdPill");
        created.push(pillId);
        api.set(pillId, {{
            "generator.dimensions": [estWidth, boxHeight],
            "generator.cornerRadius": 12,
            "position": [marginX, marginY],
            "material.materialColor": "#0B0E14",
            "material.materialColor.a": 195
        }});

        var accentId = api.primitive("rectangle", "VideofyLowerThirdAccent");
        created.push(accentId);
        api.set(accentId, {{
            "generator.dimensions": [6, boxHeight - 18],
            "generator.cornerRadius": 3,
            "position": [marginX - Math.round(estWidth * 0.5) + 18, marginY],
            "material.materialColor": "#F4C25B"
        }});

        var locLayer = api.create("textShape", "VideofyLocationText");
        created.push(locLayer);
        api.set(locLayer, {{
            "text": loc,
            "fontSize": 26,
            "font.style": "Bold",
            "horizontalAlignment": 0,
            "verticalAlignment": 1,
            "autoWidth": true,
            "autoHeight": true,
            "position": [marginX - Math.round(estWidth * 0.5) + 38, marginY + (metaLine ? 14 : 0)],
            "material.materialColor": "#FFFFFF"
        }});

        if (metaLine) {{
            var metaLayer = api.create("textShape", "VideofyMetaText");
            created.push(metaLayer);
            api.set(metaLayer, {{
                "text": metaLine,
                "fontSize": 17,
                "horizontalAlignment": 0,
                "verticalAlignment": 1,
                "autoWidth": true,
                "autoHeight": true,
                "position": [marginX - Math.round(estWidth * 0.5) + 38, marginY - 18],
                "material.materialColor": "#F4C25B"
            }});
        }}
    }}

    api.renderPNGFrame(outNoExt, 100);
    _deleteTempLayers(created);
}}

function _getOrCreateRenderComp(compW, compH) {{
    var targetName = "__VideofyBridgeRender";
    var comps = [];
    try {{
        comps = api.getComps() || [];
    }} catch (err) {{
        comps = [];
    }}
    for (var i = 0; i < comps.length; i++) {{
        try {{
            if (api.getNiceName(comps[i]) === targetName) {{
                api.setActiveComp(comps[i]);
                return comps[i];
            }}
        }} catch (err) {{
            // Skip unreadable comp
        }}
    }}
    var newComp = api.createComp(targetName);
    api.setActiveComp(newComp);
    api.set(newComp, {{
        "resolution": [compW, compH],
        "backgroundColor": "#00000000"
    }});
    return newComp;
}}

function renderCuesPayload(msg) {{
    var cues = msg.cues;
    var cuesFile = msg.cues_file || DEFAULT_CUES_FILE;
    var loadedPayload = null;
    if (!cues && cuesFile) {{
        loadedPayload = JSON.parse(api.readFromFile(cuesFile) || "{{}}");
        cues = loadedPayload.cues || [];
    }} else if (cuesFile) {{
        try {{
            loadedPayload = JSON.parse(api.readFromFile(cuesFile) || "{{}}");
        }} catch (err) {{
            loadedPayload = null;
        }}
    }}
    if (!cues) {{
        cues = [];
    }}

    var cardsDir = String(msg.cards_dir || DEFAULT_CARDS_DIR);
    try {{
        api.makeFolder(cardsDir, false);
    }} catch (err) {{
        // Ignore if folder already exists
    }}

    var rqiId = msg.render_queue_item || "";
    console.log("[Videofy Bridge] Processing " + cues.length + " cue(s); output=" + cardsDir);

    if (rqiId) {{
        // Dynamic Rendering mode: kick the Render Queue Item cleanly (Pre-Render handles each Dynamic Index)
        api.render(rqiId);
        statusLabel.setText("Rendered RQI " + rqiId + " for " + cues.length + " cues.");
        return;
    }}

    var projInfo = (msg.project || (loadedPayload && loadedPayload.project) || {{}});
    var resParts = String(projInfo.resolution || "1920x1080").split("x");
    var canvasW = resParts.length === 2 ? Number(resParts[0]) : 1920;
    var canvasH = resParts.length === 2 ? Number(resParts[1]) : 1080;
    var compFps = Number(projInfo.fps || 24);
    var defaultHandle = String(projInfo.handle || "");

    var prevComp = null;
    try {{
        prevComp = api.getActiveComp();
    }} catch (err) {{
        prevComp = null;
    }}

    var useCustomTemplate = _hasCustomTemplateLayers();
    var renderComp = useCustomTemplate ? prevComp : _getOrCreateRenderComp(canvasW, canvasH);
    var manifestCards = [];

    for (var i = 0; i < cues.length; i++) {{
        var cue = cues[i];
        var role = String(cue.role || "shot_overlay");
        var seqStem = "card_" + String(i).padStart(2, "0") + "_" + (cue.id || "cue");
        var outFile = String(cue.expected_file || (seqStem + ".png"));
        var outPath = cardsDir + "/" + outFile;
        var outNoExt = _stripMediaExt(outPath);
        var renderedFile = _stripMediaExt(outFile) + ".png";

        if (useCustomTemplate) {{
            applyText(LAYER_BINDINGS.location, cue.location || cue.title || "");
            applyText(LAYER_BINDINGS.date, cue.date || cue.elevation || "");
            applyText(LAYER_BINDINGS.subtitle, cue.subtitle || "");
            applyText(LAYER_BINDINGS.caption, cue.caption || "");
            api.renderPNGFrame(outNoExt, 100);
            manifestCards.push({{
                id: cue.id || ("cue_" + i),
                file: renderedFile,
                role: role,
                layer: (role === "intro" || role === "outro") ? "foreground" : "overlay",
                start_seconds: Number(cue.start_seconds || 0),
                duration_seconds: Number(cue.duration_seconds || 3.0),
                opacity: 1.0,
                fade_in: 0.25,
                fade_out: 0.25
            }});
        }} else if (role === "intro" && cue.animate !== false) {{
            var introSeq = _renderAnimatedIntro(cue, seqStem, cardsDir, renderComp, canvasW, canvasH, compFps, defaultHandle);
            manifestCards.push({{
                id: cue.id || "intro",
                file: introSeq.firstFile,
                is_sequence: true,
                sequence_pattern: introSeq.pattern,
                start_number: 0,
                role: "intro",
                layer: "foreground",
                start_seconds: Number(cue.start_seconds || 0),
                duration_seconds: Number(cue.duration_seconds || 4.0),
                opacity: 1.0,
                fade_in: 0.0,
                fade_out: 0.0
            }});
        }} else if (role === "outro" && cue.animate !== false) {{
            var outroSeq = _renderAnimatedOutro(cue, seqStem, cardsDir, renderComp, canvasW, canvasH, compFps, defaultHandle);
            manifestCards.push({{
                id: cue.id || "outro",
                file: outroSeq.firstFile,
                is_sequence: true,
                sequence_pattern: outroSeq.pattern,
                start_number: 0,
                role: "outro",
                layer: "foreground",
                start_seconds: Number(cue.start_seconds || 0),
                duration_seconds: Number(cue.duration_seconds || 4.2),
                opacity: 1.0,
                fade_in: 0.0,
                fade_out: 0.0
            }});
        }} else {{
            _renderAutoCuePng(cue, outNoExt, renderComp, canvasW, canvasH);
            manifestCards.push({{
                id: cue.id || ("cue_" + i),
                file: renderedFile,
                role: role,
                layer: "overlay",
                start_seconds: Number(cue.start_seconds || 0),
                duration_seconds: Number(cue.duration_seconds || 3.0),
                opacity: 1.0,
                fade_in: 0.25,
                fade_out: 0.25
            }});
        }}
    }}

    if (prevComp && renderComp !== prevComp) {{
        try {{
            api.setActiveComp(prevComp);
        }} catch (err) {{
            // Keep active comp if previous cannot be restored
        }}
    }}

    var manifestPath = cardsDir + "/cavalry_manifest.json";
    var manifest = {{
        schema_version: 1,
        status: "done",
        generated_by: "cavalry_webserver_bridge",
        updated_at: Date.now(),
        cards: manifestCards
    }};
    api.writeToFile(manifestPath, JSON.stringify(manifest, null, 2), true);
    statusLabel.setText("Exported " + manifestCards.length + " cue(s) -> " + cardsDir);
    console.log("[Videofy Bridge] Exported " + manifestCards.length + " cue(s) + cavalry_manifest.json");
}}

function handleVideofyPost(rawBody) {{
    var msg = JSON.parse(rawBody || "{{}}");
    renderCuesPayload(msg);
}}

function VideofyCallbacks() {{
    this.onPost = function () {{
        try {{
            var newest = server.getNewestPost();
            if (newest && newest.result) {{
                handleVideofyPost(newest.result);
            }}
        }} catch (err) {{
            statusLabel.setText("Bridge error: " + err);
            console.error("[Videofy Bridge] Failed handling /post: " + err);
        }}
    }};
}}

toggleButton.onClick = function () {{
    if (!server.isRunning()) {{
        server.listen(BRIDGE_HOST, BRIDGE_PORT);
        toggleButton.setText("Stop Server");
        statusLabel.setText("Listening on http://" + BRIDGE_HOST + ":" + BRIDGE_PORT + "/post");
    }} else {{
        server.stop();
        toggleButton.setText("Start Server");
        statusLabel.setText("Stopped.");
    }}
}};

renderNowButton.onClick = function () {{
    try {{
        renderCuesPayload({{ cues_file: DEFAULT_CUES_FILE, cards_dir: DEFAULT_CARDS_DIR }});
    }} catch (err) {{
        statusLabel.setText("Render error: " + err);
        console.error("[Videofy Bridge] Manual render failed: " + err);
    }}
}};

server.addCallbackObject(new VideofyCallbacks());
server.setHighFrequency();
server.listen(BRIDGE_HOST, BRIDGE_PORT);
statusLabel.setText("Listening on http://" + BRIDGE_HOST + ":" + BRIDGE_PORT + "/post");
console.log("[Videofy Bridge] Listening on http://" + BRIDGE_HOST + ":" + BRIDGE_PORT + "/post");

ui.add(statusLabel);
ui.add(infoLabel);
ui.add(toggleButton);
ui.add(renderNowButton);
ui.show();
'''


def export_cavalry_cues(
    cfg: Mapping[str, Any],
    output_path: Path | None = None,
    *,
    story_plan: Any | None = None,
    beat_times: Iterable[float] | None = None,
    fps: float = 24.0,
    cards_dir: Path | None = None,
    scripts_dir: Path | None = None,
    write_scripts: bool = True,
) -> dict[str, Any]:
    """Write ``cavalry_cues.json`` and companion Cavalry JS scripts cleanly to disk."""

    project_dir = Path(cfg["_project_dir"]) if cfg.get("_project_dir") else None
    out_file = _resolve_rel_path(cfg.get("output_file") or cfg.get("output"), project_dir)
    footage_dir = _resolve_rel_path(cfg.get("footage_dir") or cfg.get("footage"), project_dir)
    cav_cfg = normalize_cavalry_config(
        cfg.get("cavalry") if cfg.get("cavalry") is not None else True,
        base_dir=project_dir,
        output_file=out_file,
        footage_dir=footage_dir,
    )
    assert cav_cfg is not None

    target_cues = Path(output_path).resolve() if output_path is not None else cav_cfg["cues_file"]
    target_cards = Path(cards_dir).resolve() if cards_dir is not None else cav_cfg["cards_dir"]
    target_scripts = Path(scripts_dir).resolve() if scripts_dir is not None else cav_cfg["scripts_dir"]

    payload = build_cavalry_cues(
        cfg,
        story_plan=story_plan,
        beat_times=beat_times,
        fps=fps,
        base_dir=project_dir,
    )
    payload["project"]["cues_file"] = str(target_cues)
    payload["project"]["cards_dir"] = str(target_cards)

    target_cues.parent.mkdir(parents=True, exist_ok=True)
    target_cards.mkdir(parents=True, exist_ok=True)
    target_cues.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    generated_scripts: list[Path] = []
    if write_scripts:
        parsed_url = urllib.parse.urlparse(cav_cfg["bridge_url"])
        bridge_host = parsed_url.hostname or "127.0.0.1"
        bridge_port = parsed_url.port or (443 if parsed_url.scheme == "https" else 8787)

        target_scripts.mkdir(parents=True, exist_ok=True)
        pre_js = target_scripts / "cavalry_dynamic_pre_render.js"
        srv_js = target_scripts / "cavalry_webserver_bridge.js"
        pre_js.write_text(render_dynamic_pre_render_js(target_cues, target_cards), encoding="utf-8")
        srv_js.write_text(
            render_webserver_bridge_js(target_cues, target_cards, host=bridge_host, port=bridge_port),
            encoding="utf-8",
        )
        generated_scripts.extend([pre_js, srv_js])

    return {
        "cues_file": target_cues,
        "cards_dir": target_cards,
        "scripts": generated_scripts,
        "payload": payload,
    }


def trigger_cavalry_webserver(
    payload_or_path: Mapping[str, Any] | Path | str,
    *,
    bridge_url: str = DEFAULT_BRIDGE_URL,
    render_queue_item: str | None = None,
    wait_seconds: float = 0.0,
    poll_interval: float = 0.5,
    cards_dir: Path | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Send ``cavalry_cues.json`` to Cavalry's ``api.WebServer`` HTTP ``/post`` endpoint."""

    parsed = urllib.parse.urlparse(str(bridge_url).strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Unsupported Cavalry WebServer URL: {bridge_url}")

    cues_file_str: str | None = None
    if isinstance(payload_or_path, (Path, str)):
        cues_path = Path(payload_or_path).resolve()
        cues_file_str = str(cues_path)
        payload = json.loads(cues_path.read_text(encoding="utf-8"))
    else:
        payload = dict(payload_or_path)
        cues_file_str = payload.get("project", {}).get("cues_file")

    resolved_cards_dir = cards_dir
    if resolved_cards_dir is None and payload.get("project", {}).get("cards_dir"):
        resolved_cards_dir = Path(payload["project"]["cards_dir"])

    body_dict = {
        "action": "render_cues",
        "cues_file": cues_file_str,
        "cards_dir": str(resolved_cards_dir) if resolved_cards_dir else None,
        "render_queue_item": render_queue_item,
        "project": payload.get("project", {}),
        "beat_times": payload.get("beat_times", []),
        "cues": payload.get("cues", []),
    }
    encoded = json.dumps(body_dict, ensure_ascii=False).encode("utf-8")
    endpoint = f"{bridge_url.rstrip('/')}/post"
    req = urllib.request.Request(
        endpoint,
        data=encoded,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )

    trigger_started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - scheme validated above
            status = int(getattr(resp, "status", 200))
            response_text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        raise ConnectionError(
            f"Could not reach Cavalry WebServer bridge at {endpoint}. "
            "Ensure Cavalry desktop is open with cavalry_webserver_bridge.js running."
        ) from exc

    discovered: list[dict[str, Any]] = []
    if wait_seconds > 0.0 and resolved_cards_dir is not None:
        expected_total = len(payload.get("cues", []))
        had_manifest_before = (resolved_cards_dir / "cavalry_manifest.json").is_file()
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            manifest_done = False
            manifest_file = resolved_cards_dir / "cavalry_manifest.json"
            if manifest_file.is_file():
                try:
                    mstat = manifest_file.stat()
                    if not had_manifest_before or mstat.st_mtime >= (trigger_started - 0.5):
                        mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
                        manifest_done = str(mdata.get("status", "")).lower() in {"done", "completed", "ready"}
                except Exception:
                    manifest_done = False
            discovered = discover_cavalry_cards(resolved_cards_dir, cues_data=payload)
            if manifest_done or (not had_manifest_before and expected_total > 0 and len(discovered) >= expected_total):
                break
            time.sleep(max(0.1, poll_interval))
    elif resolved_cards_dir is not None and resolved_cards_dir.is_dir():
        discovered = discover_cavalry_cards(resolved_cards_dir, cues_data=payload)

    return {
        "endpoint": endpoint,
        "status": status,
        "response": response_text,
        "cards_found": len(discovered),
        "cards": discovered,
    }


def _detect_png_sequence(cards_dir: Path, stem: str) -> tuple[Path, str] | None:
    """Detect zero-padded PNG sequence matching ``<stem>_0000.png`` or ``<stem>.0001.png``."""

    seq_re = re.compile(rf"^{re.escape(stem)}[._-]?\d+\.png$", re.IGNORECASE)
    matches = sorted(
        path
        for path in cards_dir.glob(f"{stem}*")
        if path.is_file() and path.suffix.lower() == ".png" and seq_re.match(path.name)
    )
    if len(matches) < 2:
        return None
    first = matches[0]
    match = re.match(r"^(.*?)(\d+)\.png$", first.name, re.IGNORECASE)
    if not match:
        return None
    prefix, digits = match.group(1), match.group(2)
    pattern = cards_dir / f"{prefix}%0{len(digits)}d.png"
    return first, str(pattern)


def _match_cue_asset(cards_dir: Path, cue: Mapping[str, Any]) -> dict[str, Any] | None:
    explicit = cue.get("cavalry_card")
    if explicit:
        explicit_path = Path(str(explicit))
        cand = explicit_path if explicit_path.is_absolute() else (cards_dir / explicit_path)
        if cand.is_file():
            return {"path": cand.resolve(), "is_sequence": False, "sequence_pattern": None}

    dyn_idx = int(cue.get("dynamic_index", 0))
    cue_id = str(cue.get("id") or f"cue_{dyn_idx:02d}")
    expected = cue.get("expected_file")
    stem_candidates: list[str] = []
    if expected:
        stem_candidates.append(Path(str(expected)).stem)
    stem_candidates.extend([
        f"card_{dyn_idx:02d}_{cue_id}",
        f"{dyn_idx:02d}_{cue_id}",
        cue_id,
        f"card_{dyn_idx:02d}",
        f"dynamic_{dyn_idx:04d}",
        f"dynamic_{dyn_idx}",
    ])

    seen_stems: set[str] = set()
    for stem in stem_candidates:
        if not stem or stem in seen_stems:
            continue
        seen_stems.add(stem)
        seq = _detect_png_sequence(cards_dir, stem)
        if seq is not None:
            first_file, pattern = seq
            return {"path": first_file.resolve(), "is_sequence": True, "sequence_pattern": pattern}
        for ext in CAVALRY_CARD_EXTENSIONS:
            exact = cards_dir / f"{stem}{ext}"
            if exact.is_file():
                return {"path": exact.resolve(), "is_sequence": False, "sequence_pattern": None}
            prefixed = sorted(
                p for p in cards_dir.glob(f"{stem}*{ext}")
                if p.is_file()
            )
            if prefixed:
                return {"path": prefixed[0].resolve(), "is_sequence": False, "sequence_pattern": None}
    return None


def discover_cavalry_cards(
    cards_dir: Path | str | None,
    *,
    cues_data: Mapping[str, Any] | None = None,
    cues_path: Path | str | None = None,
    total_duration: float | None = None,
    fade_duration: float = 0.25,
) -> list[dict[str, Any]]:
    """Discover rendered Cavalry title cards in ``cards_dir`` and map them to timeline windows."""

    if cards_dir is None:
        return []
    cards_root = Path(cards_dir).resolve()
    if not cards_root.is_dir():
        return []

    resolved_cues = dict(cues_data) if isinstance(cues_data, Mapping) else None
    if resolved_cues is None and cues_path is not None and Path(cues_path).is_file():
        resolved_cues = json.loads(Path(cues_path).read_text(encoding="utf-8"))
    if resolved_cues is None:
        sibling_cues = cards_root.parent / "cavalry_cues.json"
        if sibling_cues.is_file():
            resolved_cues = json.loads(sibling_cues.read_text(encoding="utf-8"))

    manifest_entries: list[dict[str, Any]] = []
    manifest_file = cards_root / "cavalry_manifest.json"
    if manifest_file.is_file():
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
        if isinstance(data, list):
            manifest_entries = [dict(item) for item in data if isinstance(item, Mapping)]
        elif isinstance(data, Mapping) and isinstance(data.get("cards"), list):
            manifest_entries = [dict(item) for item in data["cards"] if isinstance(item, Mapping)]

    results: list[dict[str, Any]] = []
    used_paths: set[str] = set()

    if manifest_entries:
        cues_by_id = {
            str(c.get("id")): c for c in (resolved_cues or {}).get("cues", []) if isinstance(c, Mapping)
        }
        for idx, entry in enumerate(manifest_entries):
            file_val = entry.get("file") or entry.get("path")
            if not file_val:
                continue
            cand = Path(str(file_val))
            full_path = cand if cand.is_absolute() else (cards_root / cand)
            if not full_path.is_file() and not entry.get("sequence_pattern"):
                continue
            ref_cue = cues_by_id.get(str(entry.get("id") or ""), {})
            start = float(entry.get("start", ref_cue.get("start_seconds", 0.0)))
            dur = float(entry.get("duration", ref_cue.get("duration_seconds", 3.0)))
            end = float(entry.get("end", start + dur))
            if total_duration is not None:
                end = min(float(total_duration), end)
            if end <= start + 0.05:
                continue
            resolved_path = full_path.resolve()
            used_paths.add(str(resolved_path))
            is_seq = bool(entry.get("is_sequence", False) or entry.get("sequence_pattern"))
            default_fade = 0.0 if is_seq else fade_duration
            start_num = entry.get("start_number")
            if start_num is None and is_seq:
                m_num = re.search(r"(\d+)\.png$", resolved_path.name, re.IGNORECASE)
                start_num = int(m_num.group(1)) if m_num else 0
            results.append({
                "dynamic_index": int(entry.get("dynamic_index", ref_cue.get("dynamic_index", idx))),
                "id": str(entry.get("id") or ref_cue.get("id") or f"card_{idx:02d}"),
                "role": str(entry.get("role") or ref_cue.get("role") or "shot"),
                "shot_index": entry.get("shot_index", ref_cue.get("shot_index")),
                "path": resolved_path,
                "is_sequence": is_seq,
                "sequence_pattern": entry.get("sequence_pattern"),
                "start_number": int(start_num) if start_num is not None else 0,
                "is_image": resolved_path.suffix.lower() in {".png", ".webp"} and not is_seq,
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(end - start, 3),
                "fade_in": float(entry.get("fade_in", default_fade)),
                "fade_out": float(entry.get("fade_out", default_fade)),
                "x": str(entry.get("x", "(W-w)/2")),
                "y": str(entry.get("y", "(H-h)/2")),
            })

    for cue in (resolved_cues or {}).get("cues", []):
        if not isinstance(cue, Mapping):
            continue
        cue_id = str(cue.get("id") or "")
        if any(item["id"] == cue_id for item in results if cue_id):
            continue
        matched = _match_cue_asset(cards_root, cue)
        if not matched or str(matched["path"]) in used_paths:
            continue
        start = float(cue.get("start_seconds", 0.0))
        dur = float(cue.get("duration_seconds", 3.0))
        end = float(cue.get("end_seconds", start + dur))
        if total_duration is not None:
            end = min(float(total_duration), end)
        if end <= start + 0.05:
            continue
        used_paths.add(str(matched["path"]))
        results.append({
            "dynamic_index": int(cue.get("dynamic_index", len(results))),
            "id": cue_id or f"card_{len(results):02d}",
            "role": str(cue.get("role") or "shot"),
            "shot_index": cue.get("shot_index"),
            "path": matched["path"],
            "is_sequence": matched["is_sequence"],
            "sequence_pattern": matched["sequence_pattern"],
            "is_image": matched["path"].suffix.lower() == ".png" and not matched["is_sequence"],
            "start": round(start, 3),
            "end": round(end, 3),
            "duration": round(end - start, 3),
            "fade_in": fade_duration,
            "fade_out": fade_duration,
            "x": "(W-w)/2",
            "y": "(H-h)/2",
        })

    results.sort(key=lambda item: (item["start"], item["dynamic_index"]))
    return results


def build_cavalry_overlay_filter(
    cards: Iterable[Mapping[str, Any]],
    *,
    base_label: str = "[vbase]",
    target_res: str = "1920x1080",
    fps: float = 24.0,
    first_card_input_idx: int = 2,
) -> tuple[list[str], str, str]:
    """Build FFmpeg inputs and filter chain to alpha-composite Cavalry title cards onto ``base_label``."""

    card_list = [dict(card) for card in cards]
    if not card_list:
        return [], "", base_label

    width, height = target_res.split("x")
    inputs: list[str] = []
    chains: list[str] = []
    cur_label = base_label

    for idx, card in enumerate(card_list):
        input_idx = first_card_input_idx + idx
        dur = max(0.1, float(card["duration"]))
        start = max(0.0, float(card["start"]))
        end = max(start + 0.05, float(card["end"]))

        if card.get("is_sequence") and card.get("sequence_pattern"):
            start_num = int(card.get("start_number", 0))
            inputs.extend(["-start_number", str(start_num), "-framerate", f"{fps:g}", "-i", str(card["sequence_pattern"])])
            prep_steps = [
                f"[{input_idx}:v]fps={fps:g}",
                "format=rgba",
                f"scale=w='min({width},iw)':h='min({height},ih)':force_original_aspect_ratio=decrease",
            ]
        elif card.get("is_image"):
            # Decode each static RGBA card once and expand frames in-graph so many concurrent
            # cards do not stall FFmpeg's image2 -loop demuxer / framesync queue.
            n_frames = max(2, int(round(dur * fps)))
            inputs.extend(["-i", str(card["path"])])
            prep_steps = [
                f"[{input_idx}:v]format=rgba",
                f"scale=w='min({width},iw)':h='min({height},ih)':force_original_aspect_ratio=decrease",
                f"loop=loop={n_frames - 1}:size=1:start=0",
                f"setpts=N/({fps:g}*TB)",
            ]
        else:
            inputs.extend(["-i", str(card["path"])])
            prep_steps = [
                f"[{input_idx}:v]fps={fps:g}",
                "format=rgba",
                f"scale=w='min({width},iw)':h='min({height},ih)':force_original_aspect_ratio=decrease",
            ]
        fade_in = max(0.0, min(float(card.get("fade_in", 0.25)), dur * 0.4))
        fade_out = max(0.0, min(float(card.get("fade_out", 0.25)), dur * 0.4))
        if fade_in > 0.01:
            prep_steps.append(f"fade=t=in:st=0:d={fade_in:.3f}:alpha=1")
        if fade_out > 0.01:
            fade_out_st = max(0.0, dur - fade_out)
            prep_steps.append(f"fade=t=out:st={fade_out_st:.3f}:d={fade_out:.3f}:alpha=1")
        prep_steps.append(f"setpts=PTS-STARTPTS+{start:.3f}/TB[cav_c{idx}]")

        out_label = f"[cav_v{idx}]"
        x_expr = str(card.get("x", "(W-w)/2"))
        y_expr = str(card.get("y", "(H-h)/2"))
        chains.append(",".join(prep_steps))
        chains.append(
            f"{cur_label}[cav_c{idx}]overlay=x='{x_expr}':y='{y_expr}':"
            f"enable='between(t,{start:.3f},{end:.3f})':eof_action=pass{out_label}"
        )
        cur_label = out_label

    return inputs, ";".join(chains), cur_label
