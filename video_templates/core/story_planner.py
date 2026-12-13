"""Deterministic viewer-first story planning for versioned project recipes."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from .conformer import resolve_shot_speed


WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[’'-][A-Za-z0-9]+)*")
PAUSE_RE = re.compile(r"\[pause\s+(\d+)ms\]", re.IGNORECASE)
PRONUNCIATION_RE = re.compile(r"\[\[[^\]]+\]\]")


@dataclass(frozen=True)
class StoryBeat:
    index: int
    role: str
    start_seconds: float
    duration_seconds: float
    source_duration_seconds: float
    speech_seconds: float
    word_count: int
    caption: str
    voiceover: str


@dataclass(frozen=True)
class StoryPlan:
    project_name: str
    target_duration_seconds: float
    projected_duration_seconds: float
    target_word_budget: int
    actual_word_count: int
    estimated_speech_seconds: float
    hook_alignment: float
    payoff_alignment: float
    beats: tuple[StoryBeat, ...]
    warnings: tuple[str, ...]
    recommendations: tuple[str, ...]

    @property
    def duration_delta_seconds(self) -> float:
        return round(self.projected_duration_seconds - self.target_duration_seconds, 2)

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["duration_delta_seconds"] = self.duration_delta_seconds
        result["beats"] = [asdict(beat) for beat in self.beats]
        return result


def clean_narration(text: str) -> str:
    """Remove synthesis control tokens while preserving the spoken spelling."""

    without_pronunciations = PRONUNCIATION_RE.sub("", text or "")
    return PAUSE_RE.sub("", without_pronunciations).strip()


def narration_metrics(text: str, *, speed: float = 1.0, base_wpm: float = 150.0) -> dict[str, float | int]:
    """Estimate spoken duration including explicit and punctuation pauses."""

    source = text or ""
    cleaned = clean_narration(source)
    words = WORD_RE.findall(cleaned)
    safe_speed = max(0.5, min(float(speed), 2.0))
    speech_seconds = len(words) / (base_wpm * safe_speed) * 60.0
    explicit_pause = sum(int(value) for value in PAUSE_RE.findall(source)) / 1000.0
    sentence_pause = len(re.findall(r"[.!?]+", cleaned)) * 0.18
    clause_pause = len(re.findall(r"[,;:]+", cleaned)) * 0.07
    total = speech_seconds + explicit_pause + sentence_pause + clause_pause
    return {
        "word_count": len(words),
        "speech_seconds": round(total, 2),
        "explicit_pause_seconds": round(explicit_pause, 2),
    }


def subdivide_scene_duration_to_beats(
    total_scene_duration: float,
    sub_clips: list[Any],
    beat_times: list[float] | None = None,
    scene_start_time: float = 0.0,
    tolerance: float = 0.55,
) -> list[float]:
    """Subdivide a scene's total duration across multiple B-roll sub-clips, snapping cuts to beats.

    Preserves the exact `total_scene_duration` so voiceover synchronization across the
    timeline never drifts, while snapping internal B-roll cut boundaries to musical beats.
    """
    n = len(sub_clips)
    if n <= 0:
        return []
    if n == 1:
        return [round(float(total_scene_duration), 3)]

    weights: list[float] = []
    for sub in sub_clips:
        if isinstance(sub, Mapping):
            s_raw = sub.get("start")
            is_auto = (
                sub.get("auto_window") is True
                or (isinstance(s_raw, str) and s_raw.strip().casefold() == "auto")
                or ("start" not in sub and "end" not in sub)
            )
            _, _, spd = resolve_shot_speed(sub)
            if is_auto:
                w = float(sub.get("duration", 3.0))
            else:
                st = float(s_raw if s_raw is not None else 0.0)
                en = float(sub.get("end", st + float(sub.get("duration", 3.0)) * spd))
                w = max(0.8, (en - st) / spd)
        else:
            w = 3.0
        weights.append(max(0.8, w))

    weight_sum = sum(weights)
    ideal_durs = [total_scene_duration * (w / weight_sum) for w in weights]

    if not beat_times:
        rounded = [round(d, 3) for d in ideal_durs[:-1]]
        rounded.append(round(max(0.5, total_scene_duration - sum(rounded)), 3))
        return rounded

    # Snap internal cut points (1 .. n-1) to nearby musical beats relative to scene_start_time
    rel_beats = sorted(
        b - scene_start_time
        for b in beat_times
        if 0.8 <= (b - scene_start_time) <= (total_scene_duration - 0.8)
    )
    cut_points = [0.0]
    cum = 0.0
    for idx in range(n - 1):
        cum += ideal_durs[idx]
        min_allowed = cut_points[-1] + 0.9
        max_allowed = total_scene_duration - (n - 1 - idx) * 0.9
        candidates = [
            b for b in rel_beats
            if min_allowed <= b <= max_allowed and abs(b - cum) <= tolerance
        ]
        if candidates:
            snapped_cut = min(candidates, key=lambda b: abs(b - cum))
        else:
            snapped_cut = min(max_allowed, max(min_allowed, cum))
        cut_points.append(round(float(snapped_cut), 3))
    cut_points.append(round(float(total_scene_duration), 3))

    durs = [round(cut_points[i + 1] - cut_points[i], 3) for i in range(n)]
    # Ensure exact sum equals total_scene_duration
    durs[-1] = round(float(total_scene_duration) - sum(durs[:-1]), 3)
    return durs


def _compute_shot_source_duration(shot: Any, default_clip_dur: float = 5.0) -> float:
    """Compute effective source duration for single-clip shots, multi-clip scenes, or layouts."""
    if isinstance(shot, Mapping):
        if isinstance(shot.get("clips"), list) and shot.get("clips"):
            total = 0.0
            for sub in shot["clips"]:
                total += _compute_shot_source_duration(sub, default_clip_dur=3.0)
            return max(0.1, total)

        raw_start = shot.get("start")
        is_auto = (
            shot.get("auto_window") is True
            or (isinstance(raw_start, str) and raw_start.strip().casefold() == "auto")
            or ("start" not in shot and "end" not in shot)
        )
        try:
            _, _, shot_speed = resolve_shot_speed(shot)
        except ValueError:
            raw_speed = shot.get("speed", shot.get("playback_speed", 1.0))
            shot_speed = max(0.2, min(float(raw_speed or 1.0), 8.0))
        default_dur = float(shot.get("duration", default_clip_dur))
        if is_auto:
            start = 0.0
            end = default_dur * shot_speed
        else:
            start = float(raw_start if raw_start is not None else 0.0)
            end = float(shot.get("end", start + default_dur * shot_speed))
        return max(0.1, (end - start) / shot_speed)

    if isinstance(shot, (list, tuple)) and len(shot) >= 3:
        return max(0.1, float(shot[2]) - float(shot[1]))
    return max(0.1, float(default_clip_dur))


def _tokens(text: str) -> set[str]:
    stop = {
        "a", "an", "and", "are", "as", "at", "be", "for", "from", "how", "i",
        "in", "is", "it", "me", "my", "of", "on", "or", "that", "the", "this",
        "to", "was", "what", "when", "with", "you", "your",
    }
    return {word.casefold() for word in WORD_RE.findall(clean_narration(text)) if word.casefold() not in stop}


def text_alignment(expected: str, actual: str) -> float:
    """Return a transparent token-overlap score between 0 and 1."""

    left, right = _tokens(expected), _tokens(actual)
    if not left or not right:
        return 0.0
    return round(len(left & right) / len(left | right), 3)


def _beat_role(progress: float) -> str:
    if progress < 0.08:
        return "hook"
    if progress < 0.25:
        return "context"
    if progress < 0.60:
        return "development"
    if progress < 0.82:
        return "insight"
    return "payoff"


def build_story_plan(cfg: Mapping[str, Any]) -> StoryPlan:
    """Compile an editorial recipe into measurable narrative beats."""

    editorial = cfg.get("editorial")
    if not isinstance(editorial, Mapping):
        raise ValueError("A version 2 editorial mapping is required to build a story plan")
    shots = cfg.get("shots") or cfg.get("timeline") or []
    if not shots and isinstance(cfg.get("photos"), list):
        photo_duration = float(cfg.get("photo_duration", 1.2))
        shots = [
            {
                "start": 0.0,
                "end": photo_duration,
                "caption": Path(str(photo)).stem.replace("_", " "),
            }
            for photo in cfg["photos"]
        ]
    if not isinstance(shots, list) or not shots:
        raise ValueError("At least one planned shot is required to build a story plan")

    target = float(editorial.get("target_duration_seconds", cfg.get("max_duration", 60.0)))
    speed = float(cfg.get("voiceover_speed", 1.0))
    target_wpm = 150.0 * max(0.5, min(speed, 2.0))
    hook = editorial.get("hook") if isinstance(editorial.get("hook"), Mapping) else {}
    primary_hook = str(hook.get("primary", ""))
    payoff = str(editorial.get("payoff", ""))

    provisional: list[dict[str, Any]] = []
    total_words = 0
    total_speech = 0.0
    default_clip_dur = float(cfg.get("clip_duration", 5.0))
    for index, shot in enumerate(shots):
        if isinstance(shot, Mapping):
            caption = str(shot.get("caption", f"Scene {index + 1:02d}"))
            voiceover = str(shot.get("voiceover") or shot.get("narration") or "")
            lead = float(shot.get("voiceover_lead", 0.4))
            tail = float(shot.get("voiceover_tail", 0.8))
        else:
            caption = str(shot[3]) if len(shot) > 3 else f"Scene {index + 1:02d}"
            voiceover, lead, tail = "", 0.4, 0.8
        source_duration = _compute_shot_source_duration(shot, default_clip_dur=default_clip_dur)
        metrics = narration_metrics(voiceover, speed=speed)
        spoken = float(metrics["speech_seconds"])
        planned_duration = max(source_duration, spoken + lead + tail) if voiceover else source_duration
        total_words += int(metrics["word_count"])
        total_speech += spoken

        trans_val = shot.get("transition") if isinstance(shot, Mapping) else None
        trans_dur = float(shot.get("transition_duration", 0.6)) if isinstance(shot, Mapping) else 0.6
        has_trans = bool(trans_val) and index > 0
        clamped_tdur = min(trans_dur, planned_duration * 0.45) if has_trans else 0.0

        provisional.append(
            {
                "index": index,
                "duration": planned_duration,
                "source_duration": source_duration,
                "speech_seconds": spoken,
                "word_count": int(metrics["word_count"]),
                "caption": caption,
                "voiceover": voiceover,
                "transition_duration": clamped_tdur,
            }
        )

    projected = sum(item["duration"] for item in provisional) - sum(item.get("transition_duration", 0.0) for item in provisional)
    cursor = 0.0
    beats: list[StoryBeat] = []
    for item in provisional:
        t_trans = item.get("transition_duration", 0.0)
        cursor = max(0.0, cursor - t_trans)
        progress = cursor / projected if projected else 0.0
        beats.append(
            StoryBeat(
                index=item["index"],
                role=_beat_role(progress),
                start_seconds=round(cursor, 2),
                duration_seconds=round(item["duration"], 2),
                source_duration_seconds=round(item["source_duration"], 2),
                speech_seconds=round(item["speech_seconds"], 2),
                word_count=item["word_count"],
                caption=item["caption"],
                voiceover=item["voiceover"],
            )
        )
        cursor += item["duration"]

    first_voiceover = next((beat.voiceover for beat in beats if beat.voiceover), "")
    ending_voiceover = " ".join(beat.voiceover for beat in beats[-2:])
    hook_alignment = text_alignment(primary_hook, first_voiceover)
    payoff_alignment = text_alignment(payoff, ending_voiceover)
    word_budget = round(target / 60.0 * target_wpm)

    warnings: list[str] = []
    recommendations: list[str] = []
    if projected > target + 2:
        overrun = projected - target
        warnings.append(f"Projected story is {overrun:.1f}s over the {target:.1f}s target")
        if any(beat.speech_seconds > beat.source_duration_seconds + 0.5 for beat in beats):
            recommendations.append(
                f"Recover approximately {overrun:.1f}s by tightening long voiceovers and/or their visual holds"
            )
        else:
            recommendations.append(f"Shorten selected visual ranges by approximately {overrun:.1f}s")
    if total_words > word_budget:
        warnings.append(f"Narration has {total_words} words; target budget is approximately {word_budget}")
    if total_words and hook_alignment < 0.20:
        warnings.append("The declared primary hook is not clearly delivered in the opening voiceover")
        recommendations.append("Rewrite the first spoken line around the declared primary hook")
    if total_words and payoff_alignment < 0.12:
        warnings.append("The ending voiceover has weak lexical alignment with the declared payoff")
        recommendations.append("Make the final one or two lines explicitly resolve the opening promise")
    represented_roles = {beat.role for beat in beats}
    for role in ("hook", "context", "development", "insight", "payoff"):
        if role not in represented_roles:
            warnings.append(f"No timeline beat currently represents the {role} stage")
    if any(beat.speech_seconds > beat.source_duration_seconds + 0.5 for beat in beats):
        warnings.append("One or more voiceovers require held frames beyond their selected source ranges")
        recommendations.append("Select longer source ranges or tighten the affected narration")

    return StoryPlan(
        project_name=str(cfg.get("name", "Unnamed project")),
        target_duration_seconds=round(target, 2),
        projected_duration_seconds=round(projected, 2),
        target_word_budget=word_budget,
        actual_word_count=total_words,
        estimated_speech_seconds=round(total_speech, 2),
        hook_alignment=hook_alignment,
        payoff_alignment=payoff_alignment,
        beats=tuple(beats),
        warnings=tuple(warnings),
        recommendations=tuple(dict.fromkeys(recommendations)),
    )


def format_story_plan(plan: StoryPlan) -> str:
    lines = [
        f"Story plan: {plan.project_name}",
        (
            f"Target {plan.target_duration_seconds:.1f}s | projected {plan.projected_duration_seconds:.1f}s "
            f"| words {plan.actual_word_count}/{plan.target_word_budget}"
        ),
        (
            f"Hook alignment {plan.hook_alignment:.2f} | payoff alignment {plan.payoff_alignment:.2f}"
            if plan.actual_word_count
            else "Hook/payoff lexical alignment: n/a (visual-only plan)"
        ),
        "",
        "Timeline beats",
    ]
    for beat in plan.beats:
        lines.append(
            f"  {beat.start_seconds:>5.1f}s  {beat.role:<11} {beat.duration_seconds:>5.1f}s  "
            f"{beat.word_count:>3} words  {beat.caption}"
        )
    if plan.warnings:
        lines.extend(("", "Warnings"))
        lines.extend(f"  - {warning}" for warning in plan.warnings)
    if plan.recommendations:
        lines.extend(("", "Recommended changes"))
        lines.extend(f"  - {item}" for item in plan.recommendations)
    return "\n".join(lines)


def write_story_plan(plan: StoryPlan, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(plan.as_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return output


def write_cavalry_cues(
    cfg: Mapping[str, Any],
    output: Path | None = None,
    *,
    story_plan: StoryPlan | None = None,
    beat_times: list[float] | None = None,
    fps: float = 24.0,
    cards_dir: Path | None = None,
    write_scripts: bool = True,
) -> dict[str, Any]:
    """Export ``cavalry_cues.json`` (locations, dates, durations, beat_times) for Cavalry GUI."""

    from ..integrations.cavalry import export_cavalry_cues

    resolved_plan = story_plan if story_plan is not None else (
        build_story_plan(cfg) if isinstance(cfg.get("editorial"), Mapping) else None
    )
    return export_cavalry_cues(
        cfg,
        output_path=output,
        story_plan=resolved_plan,
        beat_times=beat_times,
        fps=fps,
        cards_dir=cards_dir,
        write_scripts=write_scripts,
    )
