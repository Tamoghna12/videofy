"""Validation primitives for declarative Videofy project recipes.

The validator is intentionally side-effect free so it can be used by the CLI,
CI, editors, and future API integrations without starting FFmpeg.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

from ..integrations.cavalry import CAVALRY_CARD_EXTENSIONS, normalize_cavalry_config
from ..integrations.hyperframes import HYPERFRAMES_OVERLAY_EXTENSIONS, normalize_hyperframes_config
from .conformer import normalize_speed_ramp
from .layout_compositor import normalize_layout_config
from .overlays import normalize_progress_hud_config, normalize_shot_callouts
from .platform_export import normalize_platform_export_config
from .scene_split import normalize_scene_split_config
from .silence_trim import normalize_silence_trim_config


MEDIA_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm",
    ".jpg", ".jpeg", ".png", ".webp",
}

CURRENT_RECIPE_VERSION = 2
EDITORIAL_CONTENT_PILLARS = frozenset({
    "migration_identity",
    "reflective_local_travel",
    "hidden_history_perspective",
    "practical_solo_living",
    "personal_essay_commentary",
    "tech_ai_commentary",
    "productivity_systems",
    "explainer_education",
})
VIEWER_VALUE_TYPES = frozenset({
    "emotional_insight",
    "historical_fact",
    "practical_action",
    "travel_recommendation",
    "framework_insight",
})
MUSIC_LICENSE_TYPES = frozenset({
    "cc0",
    "cc_by",
    "licensed",
    "original",
    "platform_licensed",
    "public_domain_recording",
    "royalty_free",
})


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    field: Optional[str] = None


@dataclass
class ProjectValidationResult:
    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, field_name: Optional[str] = None) -> None:
        self.errors.append(ValidationIssue(code, message, field_name))

    def warn(self, code: str, message: str, field_name: Optional[str] = None) -> None:
        self.warnings.append(ValidationIssue(code, message, field_name))


def _as_positive_number(value, field_name: str, result: ProjectValidationResult):
    try:
        number = float(value)
    except (TypeError, ValueError):
        result.error("invalid_number", f"{field_name} must be numeric", field_name)
        return None
    if number <= 0:
        result.error("non_positive_number", f"{field_name} must be greater than zero", field_name)
        return None
    return number


def _required_text(
    container: Mapping,
    key: str,
    field_name: str,
    result: ProjectValidationResult,
    *,
    max_length: int = 500,
) -> Optional[str]:
    value = container.get(key)
    if not isinstance(value, str) or not value.strip():
        result.error("missing_editorial_field", f"{field_name} is required", field_name)
        return None
    text = value.strip()
    if len(text) > max_length:
        result.error(
            "editorial_field_too_long",
            f"{field_name} cannot exceed {max_length} characters",
            field_name,
        )
        return None
    return text


def _validate_editorial_contract(cfg: Mapping, result: ProjectValidationResult) -> None:
    """Validate the viewer-first fields required by recipe version 2."""

    editorial = cfg.get("editorial")
    if not isinstance(editorial, Mapping):
        result.error(
            "missing_editorial_contract",
            "recipe_version 2 requires an editorial mapping",
            "editorial",
        )
        return

    audience = editorial.get("audience")
    if not isinstance(audience, Mapping):
        result.error(
            "invalid_editorial_audience",
            "editorial.audience must be a mapping",
            "editorial.audience",
        )
    else:
        _required_text(audience, "primary", "editorial.audience.primary", result, max_length=240)
        awareness = audience.get("awareness", "cold")
        if awareness not in {"cold", "warm", "mixed"}:
            result.error(
                "invalid_audience_awareness",
                "editorial.audience.awareness must be cold, warm, or mixed",
                "editorial.audience.awareness",
            )

    pillar = _required_text(
        editorial,
        "content_pillar",
        "editorial.content_pillar",
        result,
        max_length=80,
    )
    if pillar and pillar not in EDITORIAL_CONTENT_PILLARS:
        result.error(
            "unknown_content_pillar",
            f"Unknown content pillar '{pillar}'. Available: {sorted(EDITORIAL_CONTENT_PILLARS)}",
            "editorial.content_pillar",
        )

    _required_text(
        editorial,
        "viewer_promise",
        "editorial.viewer_promise",
        result,
        max_length=300,
    )
    _required_text(editorial, "payoff", "editorial.payoff", result, max_length=300)

    hook = editorial.get("hook")
    if not isinstance(hook, Mapping):
        result.error("invalid_editorial_hook", "editorial.hook must be a mapping", "editorial.hook")
    else:
        primary_hook = _required_text(
            hook,
            "primary",
            "editorial.hook.primary",
            result,
            max_length=160,
        )
        alternatives = hook.get("alternatives")
        if not isinstance(alternatives, list) or len(alternatives) < 2:
            result.error(
                "insufficient_hook_alternatives",
                "editorial.hook.alternatives must contain at least two alternatives",
                "editorial.hook.alternatives",
            )
        else:
            cleaned = [item.strip() for item in alternatives if isinstance(item, str) and item.strip()]
            if len(cleaned) != len(alternatives):
                result.error(
                    "invalid_hook_alternative",
                    "Every hook alternative must be non-empty text",
                    "editorial.hook.alternatives",
                )
            all_hooks = ([primary_hook] if primary_hook else []) + cleaned
            if len({item.casefold() for item in all_hooks}) != len(all_hooks):
                result.error(
                    "duplicate_editorial_hook",
                    "Primary and alternative hooks must be unique",
                    "editorial.hook",
                )
        if primary_hook and len(primary_hook.split()) > 15:
            result.warn(
                "long_primary_hook",
                "The primary hook exceeds 15 words and may be slow in a cold feed",
                "editorial.hook.primary",
            )

    viewer_value = editorial.get("viewer_value")
    if not isinstance(viewer_value, Mapping):
        result.error(
            "invalid_viewer_value",
            "editorial.viewer_value must be a mapping",
            "editorial.viewer_value",
        )
    else:
        value_type = _required_text(
            viewer_value,
            "type",
            "editorial.viewer_value.type",
            result,
            max_length=80,
        )
        if value_type and value_type not in VIEWER_VALUE_TYPES:
            result.error(
                "unknown_viewer_value_type",
                f"Unknown viewer value type '{value_type}'. Available: {sorted(VIEWER_VALUE_TYPES)}",
                "editorial.viewer_value.type",
            )
        _required_text(
            viewer_value,
            "takeaway",
            "editorial.viewer_value.takeaway",
            result,
            max_length=300,
        )

    target = editorial.get("target_duration_seconds")
    target_number = _as_positive_number(
        target,
        "editorial.target_duration_seconds",
        result,
    )
    if target_number is not None:
        if target_number < 10:
            result.error(
                "editorial_duration_too_short",
                "editorial.target_duration_seconds must be at least 10 seconds",
                "editorial.target_duration_seconds",
            )
        aspect = str(cfg.get("aspect", ""))
        if aspect == "9:16" and target_number > 60:
            result.warn(
                "long_short_form_target",
                "Portrait target duration exceeds 60 seconds; document the retention rationale",
                "editorial.target_duration_seconds",
            )
        render_limit = cfg.get("max_duration", cfg.get("duration"))
        if render_limit is not None:
            try:
                render_limit_number = float(render_limit)
                if render_limit_number > target_number + 5:
                    result.warn(
                        "duration_budget_mismatch",
                        "Render duration exceeds the editorial target by more than five seconds",
                        "max_duration",
                    )
            except (TypeError, ValueError):
                pass

    music_asset = cfg.get("music") or cfg.get("music_track")
    if music_asset:
        rights = cfg.get("music_rights")
        if not isinstance(rights, Mapping):
            result.error(
                "missing_music_rights",
                "recipe_version 2 requires music_rights for configured music",
                "music_rights",
            )
        else:
            declared_asset = _required_text(
                rights,
                "asset",
                "music_rights.asset",
                result,
                max_length=260,
            )
            if declared_asset and str(music_asset) != declared_asset:
                result.error(
                    "music_rights_asset_mismatch",
                    "music_rights.asset must match the configured music asset",
                    "music_rights.asset",
                )
            license_type = _required_text(
                rights,
                "license_type",
                "music_rights.license_type",
                result,
                max_length=80,
            )
            if license_type and license_type not in MUSIC_LICENSE_TYPES:
                result.error(
                    "unsupported_music_license",
                    f"Unsupported music license type '{license_type}'",
                    "music_rights.license_type",
                )
            if rights.get("commercial_use") is not True:
                result.error(
                    "music_not_cleared_for_commercial_use",
                    "music_rights.commercial_use must be true",
                    "music_rights.commercial_use",
                )
            _required_text(
                rights,
                "evidence",
                "music_rights.evidence",
                result,
                max_length=500,
            )


def _validate_recipe_version(cfg: Mapping, result: ProjectValidationResult) -> None:
    version = cfg.get("recipe_version")
    if version is None:
        result.warn(
            "legacy_editorial_contract",
            "Recipe has no recipe_version; migrate to recipe_version 2 for viewer-first validation",
            "recipe_version",
        )
        return
    if isinstance(version, bool) or not isinstance(version, int):
        result.error("invalid_recipe_version", "recipe_version must be an integer", "recipe_version")
        return
    if version > CURRENT_RECIPE_VERSION or version < 1:
        result.error(
            "unsupported_recipe_version",
            f"recipe_version {version} is unsupported; current version is {CURRENT_RECIPE_VERSION}",
            "recipe_version",
        )
        return
    if version < CURRENT_RECIPE_VERSION:
        result.warn(
            "legacy_editorial_contract",
            f"recipe_version {version} does not enforce the version {CURRENT_RECIPE_VERSION} editorial contract",
            "recipe_version",
        )
        return
    _validate_editorial_contract(cfg, result)


def validate_recipe(
    cfg: Mapping,
    available_presets: Iterable[str],
    resolve_path: Callable,
) -> ProjectValidationResult:
    """Validate a loaded recipe and all mandatory local media references."""
    result = ProjectValidationResult()
    preset_names = set(available_presets)
    base_dir = cfg.get("_project_dir")

    _validate_recipe_version(cfg, result)

    preset = cfg.get("preset", "cinematic_landscape")
    if preset not in preset_names:
        result.error(
            "unknown_preset",
            f"Unknown preset '{preset}'. Available: {sorted(preset_names)}",
            "preset",
        )

    footage_value = cfg.get("footage_dir") or cfg.get("footage")
    footage_dir = resolve_path(footage_value, base_dir)
    if not footage_value:
        result.error("missing_footage", "footage_dir is required", "footage_dir")
    elif not footage_dir or not footage_dir.is_dir():
        result.error("footage_not_found", f"Footage directory not found: {footage_dir}", "footage_dir")

    output_value = cfg.get("output_file") or cfg.get("output")
    if not output_value:
        result.error("missing_output", "output_file is required", "output_file")

    duration_value = cfg.get("max_duration", cfg.get("duration"))
    if duration_value is not None:
        _as_positive_number(duration_value, "duration", result)

    shots = cfg.get("shots") or cfg.get("timeline")
    if shots is not None and not isinstance(shots, list):
        result.error("invalid_shots", "shots/timeline must be a list", "shots")
        shots = []

    def _check_media_file(filename, field_label: str, shot_label: str) -> None:
        if not filename:
            result.error("missing_shot_file", f"{shot_label} has no file", field_label)
        elif footage_dir and footage_dir.is_dir():
            candidate = resolve_path(filename, footage_dir)
            fallback = list(footage_dir.rglob(Path(str(filename)).name)) if not candidate.is_file() else [candidate]
            if not fallback:
                result.error("shot_file_not_found", f"{shot_label} media not found: {filename}", field_label)

    if cfg.get("progress_hud") is not None:
        try:
            normalize_progress_hud_config(cfg.get("progress_hud"))
        except ValueError as exc:
            result.error("invalid_progress_hud", str(exc), "progress_hud")

    for index, shot in enumerate(shots or [], start=1):
        field_name = f"shots[{index - 1}]"
        if isinstance(shot, Mapping) and (shot.get("callout") is not None or shot.get("callouts") is not None):
            try:
                normalize_shot_callouts(dict(shot))
            except ValueError as exc:
                result.error("invalid_shot_callout", f"Shot #{index} callout invalid: {exc}", f"{field_name}.callout")

        if isinstance(shot, Mapping) and shot.get("layout") is None and isinstance(shot.get("clips"), list):
            sub_clips = shot.get("clips") or []
            if not sub_clips:
                result.error("empty_scene_clips", f"Shot #{index} clips list cannot be empty", f"{field_name}.clips")
                continue
            for sub_idx, sub in enumerate(sub_clips):
                sub_field = f"{field_name}.clips[{sub_idx}]"
                if isinstance(sub, Mapping):
                    s_file = sub.get("file") or sub.get("filename")
                    s_start = sub.get("start", 0.0)
                    s_end = sub.get("end")
                    s_dur = sub.get("duration", cfg.get("clip_duration", 3.0))
                    is_sub_auto = (
                        sub.get("auto_window") is True
                        or (isinstance(s_start, str) and s_start.strip().casefold() == "auto")
                        or ("start" not in sub and "end" not in sub)
                    )
                elif isinstance(sub, str):
                    s_file, s_start, s_end, s_dur, is_sub_auto = sub, 0.0, None, 3.0, True
                else:
                    result.error("invalid_shot", f"Shot #{index} clip #{sub_idx + 1} is invalid", sub_field)
                    continue
                _check_media_file(s_file, sub_field, f"Shot #{index} clip #{sub_idx + 1}")
                try:
                    if is_sub_auto:
                        if float(s_dur) <= 0:
                            raise ValueError
                    else:
                        sn = float(s_start)
                        en = float(s_end) if s_end is not None else sn + float(s_dur)
                        if sn < 0 or en <= sn:
                            raise ValueError
                except (TypeError, ValueError):
                    result.error(
                        "invalid_shot_timing",
                        f"Shot #{index} clip #{sub_idx + 1} requires valid timing",
                        sub_field,
                    )
            continue

        if isinstance(shot, Mapping) and (shot.get("layout") is not None or shot.get("cards") or shot.get("photos")):
            try:
                layout_cfg = normalize_layout_config(shot)
                if layout_cfg:
                    for c_idx, c_file in enumerate(layout_cfg["files"]):
                        _check_media_file(c_file, f"{field_name}.cards[{c_idx}]", f"Shot #{index} card #{c_idx + 1}")
            except ValueError as exc:
                result.error("invalid_shot_layout", f"Shot #{index} layout invalid: {exc}", f"{field_name}.layout")
            continue

        if isinstance(shot, Mapping):
            filename = shot.get("file") or shot.get("filename")
            start = shot.get("start", 0.0)
            end = shot.get("end")
        elif isinstance(shot, (list, tuple)) and len(shot) >= 3:
            filename, start, end = shot[:3]
        else:
            result.error("invalid_shot", f"Shot #{index} must define file, start, and end", field_name)
            continue

        _check_media_file(filename, field_name, f"Shot #{index}")

        is_auto = isinstance(shot, Mapping) and (
            shot.get("auto_window") is True
            or (isinstance(start, str) and start.strip().casefold() == "auto")
            or ("start" not in shot and "end" not in shot)
        )
        try:
            if is_auto:
                dur_val = shot.get("duration", cfg.get("clip_duration", 5.0)) if isinstance(shot, Mapping) else 5.0
                if float(dur_val) <= 0:
                    raise ValueError
            else:
                start_number = float(start)
                default_dur = float(shot.get("duration", 5.0)) if isinstance(shot, Mapping) else 5.0
                end_number = float(end) if end is not None else start_number + default_dur
                if start_number < 0 or end_number <= start_number:
                    raise ValueError
        except (TypeError, ValueError):
            result.error(
                "invalid_shot_timing",
                f"Shot #{index} requires start >= 0 and end > start (or start: auto with duration > 0)",
                field_name,
            )

        if isinstance(shot, Mapping):
            raw_speed = shot.get("speed", shot.get("playback_speed"))
            if raw_speed is not None:
                try:
                    speed_val = float(raw_speed)
                    if isinstance(raw_speed, bool) or speed_val < 0.2 or speed_val > 8.0:
                        raise ValueError
                except (TypeError, ValueError):
                    result.error(
                        "invalid_shot_speed",
                        f"Shot #{index} speed must be a number between 0.2 and 8.0",
                        f"{field_name}.speed",
                    )
            if "speed_ramp" in shot and shot.get("speed_ramp") is not None:
                try:
                    normalize_speed_ramp(1.0, shot.get("speed_ramp"))
                except ValueError as exc:
                    result.error(
                        "invalid_shot_speed_ramp",
                        f"Shot #{index} speed_ramp invalid: {exc}",
                        f"{field_name}.speed_ramp",
                    )
            if "silence_trim" in shot and shot.get("silence_trim") is not None:
                try:
                    normalize_silence_trim_config(shot.get("silence_trim"))
                except ValueError as exc:
                    result.error(
                        "invalid_silence_trim",
                        f"Shot #{index} silence_trim invalid: {exc}",
                        f"{field_name}.silence_trim",
                    )
            if "scene_split" in shot and shot.get("scene_split") is not None:
                try:
                    normalize_scene_split_config(shot.get("scene_split"))
                except ValueError as exc:
                    result.error(
                        "invalid_scene_split",
                        f"Shot #{index} scene_split invalid: {exc}",
                        f"{field_name}.scene_split",
                    )

    if "silence_trim" in cfg and cfg.get("silence_trim") is not None:
        try:
            normalize_silence_trim_config(cfg.get("silence_trim"))
        except ValueError as exc:
            result.error("invalid_silence_trim", f"silence_trim invalid: {exc}", "silence_trim")

    if "scene_split" in cfg and cfg.get("scene_split") is not None:
        try:
            normalize_scene_split_config(cfg.get("scene_split"))
        except ValueError as exc:
            result.error("invalid_scene_split", f"scene_split invalid: {exc}", "scene_split")

    platform_spec = cfg.get("platform_export") if "platform_export" in cfg else cfg.get("platforms")
    if platform_spec is not None:
        try:
            normalize_platform_export_config(platform_spec)
        except ValueError as exc:
            result.error("invalid_platform_export", f"platform_export invalid: {exc}", "platform_export")

    if "cavalry" in cfg and cfg.get("cavalry") is not None:
        try:
            cav_cfg = normalize_cavalry_config(
                cfg.get("cavalry"),
                base_dir=base_dir,
                output_file=resolve_path(output_value, base_dir) if output_value else None,
                footage_dir=footage_dir,
            )
            if cav_cfg is not None:
                cards_dir = Path(cav_cfg["cards_dir"])
                has_cards = cards_dir.is_dir() and any(
                    p.is_file() and (p.suffix.lower() in CAVALRY_CARD_EXTENSIONS or p.name == "cavalry_manifest.json")
                    for p in cards_dir.iterdir()
                )
                if not has_cards:
                    result.warn(
                        "cavalry_cards_pending",
                        f"Cavalry enabled but no exported title cards found yet in {cards_dir} "
                        "(built-in overlays will be used as fallback)",
                        "cavalry.cards_dir",
                    )
        except ValueError as exc:
            result.error("invalid_cavalry_config", f"cavalry invalid: {exc}", "cavalry")

    if "hyperframes" in cfg and cfg.get("hyperframes") is not None:
        try:
            hf_cfg = normalize_hyperframes_config(
                cfg.get("hyperframes"),
                base_dir=base_dir,
                output_file=resolve_path(output_value, base_dir) if output_value else None,
                footage_dir=footage_dir,
            )
            if hf_cfg is not None:
                overlays_dir = Path(hf_cfg["overlays_dir"])
                has_overlays = overlays_dir.is_dir() and any(
                    p.is_file()
                    and (p.suffix.lower() in HYPERFRAMES_OVERLAY_EXTENSIONS or p.name == "hyperframes_manifest.json")
                    for p in overlays_dir.iterdir()
                )
                if not has_overlays and hf_cfg.get("cues"):
                    result.warn(
                        "hyperframes_overlays_pending",
                        f"Hyperframes enabled but no rendered overlays found yet in {overlays_dir} "
                        "(built-in callouts will be used as fallback)",
                        "hyperframes.overlays_dir",
                    )
        except ValueError as exc:
            result.error("invalid_hyperframes_config", f"hyperframes invalid: {exc}", "hyperframes")

    if cfg.get("a_roll") is not None:
        _check_media_file(cfg.get("a_roll"), "a_roll", "A-roll")

    raw_segments = cfg.get("segments")
    if raw_segments is not None:
        if not isinstance(raw_segments, list):
            result.error("invalid_segments", "segments must be a list", "segments")
        else:
            for s_idx, seg in enumerate(raw_segments):
                seg_field = f"segments[{s_idx}]"
                if not isinstance(seg, Mapping):
                    result.error("invalid_segment", f"Segment #{s_idx + 1} must be a mapping", seg_field)
                    continue
                try:
                    s_val = float(seg.get("start"))
                    e_val = float(seg.get("end"))
                    if s_val < 0 or e_val <= s_val:
                        raise ValueError
                except (TypeError, ValueError):
                    result.error(
                        "invalid_segment_timing",
                        f"Segment #{s_idx + 1} requires start >= 0 and end > start",
                        seg_field,
                    )
                if seg.get("zoom") is not None:
                    try:
                        z_val = float(seg["zoom"])
                        if isinstance(seg["zoom"], bool) or not (1.0 <= z_val <= 2.0):
                            raise ValueError
                    except (TypeError, ValueError):
                        result.error(
                            "invalid_segment_zoom",
                            f"Segment #{s_idx + 1} zoom must be between 1.0 and 2.0",
                            f"{seg_field}.zoom",
                        )

    raw_broll = cfg.get("b_roll_inserts")
    if raw_broll is not None:
        if not isinstance(raw_broll, list):
            result.error("invalid_b_roll_inserts", "b_roll_inserts must be a list", "b_roll_inserts")
        else:
            for b_idx, ins in enumerate(raw_broll):
                b_field = f"b_roll_inserts[{b_idx}]"
                if not isinstance(ins, Mapping):
                    result.error("invalid_b_roll_insert", f"B-roll insert #{b_idx + 1} must be a mapping", b_field)
                    continue
                _check_media_file(ins.get("file"), f"{b_field}.file", f"B-roll insert #{b_idx + 1}")
                try:
                    at_val = float(ins.get("at", ins.get("start", 0.0)))
                    dur_val = float(ins.get("duration", 3.0))
                    if at_val < 0 or dur_val <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    result.error(
                        "invalid_b_roll_timing",
                        f"B-roll insert #{b_idx + 1} requires at >= 0 and duration > 0",
                        b_field,
                    )

    raw_patches = cfg.get("voice_patches")
    if raw_patches is not None:
        if not isinstance(raw_patches, list):
            result.error("invalid_voice_patches", "voice_patches must be a list", "voice_patches")
        else:
            for p_idx, patch in enumerate(raw_patches):
                p_field = f"voice_patches[{p_idx}]"
                if not isinstance(patch, Mapping) or not str(patch.get("text", "")).strip():
                    result.error("invalid_voice_patch", f"Voice patch #{p_idx + 1} requires non-empty text", p_field)

    if not shots and not cfg.get("a_roll") and footage_dir and footage_dir.is_dir():
        has_media = any(
            path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS
            for path in footage_dir.iterdir()
        )
        if not has_media:
            result.error("empty_footage", f"No supported media found in {footage_dir}", "footage_dir")

    voiceover = cfg.get("voiceover")
    if isinstance(voiceover, Mapping):
        text = str(voiceover.get("text", "")).strip()
        if not text:
            result.error("empty_voiceover", "voiceover.text cannot be empty", "voiceover.text")
        speed = voiceover.get("speed", 0.92)
        try:
            speed_number = float(speed)
            if not 0.5 <= speed_number <= 2.0:
                result.error("invalid_voiceover_speed", "voiceover.speed must be between 0.5 and 2.0", "voiceover.speed")
        except (TypeError, ValueError):
            result.error("invalid_voiceover_speed", "voiceover.speed must be numeric", "voiceover.speed")

    if not cfg.get("music") and not cfg.get("music_track"):
        result.warn("default_music", "No music configured; the preset default will be used", "music")

    return result
