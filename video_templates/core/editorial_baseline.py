"""Viewer-focused editorial strategy and baseline scoring.

This module deliberately does not make creative decisions for the renderer. It
provides the Phase 0 measurement contract used to describe an audience, score
existing videos consistently, and establish a baseline for later automation.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml


SUPPORTED_SCHEMA_VERSION = 1


class EditorialConfigError(ValueError):
    """Raised when an editorial strategy or baseline is invalid."""


@dataclass(frozen=True)
class EditorialSummary:
    """Aggregated scores for one baseline dataset."""

    baseline_id: str
    video_count: int
    review_count: int
    dimensions: dict[str, float]
    videos: tuple[dict[str, Any], ...]
    overall_score: float
    release_threshold: float
    target_score: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "baseline_id": self.baseline_id,
            "video_count": self.video_count,
            "review_count": self.review_count,
            "dimensions": self.dimensions,
            "videos": list(self.videos),
            "overall_score": self.overall_score,
            "release_threshold": self.release_threshold,
            "target_score": self.target_score,
            "gap_to_target": round(self.target_score - self.overall_score, 2),
        }


def load_yaml_mapping(path: Path) -> dict[str, Any]:
    """Load a YAML document and require a mapping at its root."""

    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise EditorialConfigError(f"File not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise EditorialConfigError(f"Invalid YAML in {path}: {exc}") from exc

    if not isinstance(document, dict):
        raise EditorialConfigError(f"Expected a YAML mapping in {path}")
    return document


def _number(value: Any, field: str, errors: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{field} must be numeric")
        return None
    return float(value)


def validate_strategy(strategy: Mapping[str, Any]) -> list[str]:
    """Return all machine-readable editorial strategy validation errors."""

    errors: list[str] = []
    if strategy.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        errors.append(f"schema_version must be {SUPPORTED_SCHEMA_VERSION}")

    profile = strategy.get("profile")
    if not isinstance(profile, Mapping) or not str(profile.get("id", "")).strip():
        errors.append("profile.id is required")

    pillars = strategy.get("content_pillars")
    if not isinstance(pillars, list) or not pillars:
        errors.append("content_pillars must contain at least one pillar")

    scorecard = strategy.get("scorecard")
    if not isinstance(scorecard, Mapping):
        errors.append("scorecard must be a mapping")
        return errors

    minimum = _number(scorecard.get("min_score"), "scorecard.min_score", errors)
    maximum = _number(scorecard.get("max_score"), "scorecard.max_score", errors)
    threshold = _number(scorecard.get("release_threshold"), "scorecard.release_threshold", errors)
    target = _number(scorecard.get("target_score"), "scorecard.target_score", errors)
    if minimum is not None and maximum is not None and minimum >= maximum:
        errors.append("scorecard.min_score must be lower than max_score")
    if minimum is not None and maximum is not None:
        for name, value in (("release_threshold", threshold), ("target_score", target)):
            if value is not None and not minimum <= value <= maximum:
                errors.append(f"scorecard.{name} must be within the score range")
    if threshold is not None and target is not None and threshold > target:
        errors.append("scorecard.release_threshold cannot exceed target_score")

    dimensions = scorecard.get("dimensions")
    if not isinstance(dimensions, Mapping) or not dimensions:
        errors.append("scorecard.dimensions must contain at least one dimension")
        return errors

    weight_total = 0.0
    for key, config in dimensions.items():
        field = f"scorecard.dimensions.{key}"
        if not isinstance(config, Mapping):
            errors.append(f"{field} must be a mapping")
            continue
        weight = _number(config.get("weight"), f"{field}.weight", errors)
        if weight is not None:
            if weight <= 0:
                errors.append(f"{field}.weight must be greater than zero")
            weight_total += weight
        if not str(config.get("label", "")).strip():
            errors.append(f"{field}.label is required")
        anchors = config.get("anchors")
        if not isinstance(anchors, Mapping) or not anchors:
            errors.append(f"{field}.anchors must define scoring guidance")
    if dimensions and abs(weight_total - 1.0) > 1e-6:
        errors.append(f"dimension weights must total 1.0, got {weight_total:.6f}")
    return errors


def validate_baseline(
    baseline: Mapping[str, Any],
    strategy: Mapping[str, Any],
    *,
    workspace_root: Path | None = None,
    check_assets: bool = False,
) -> list[str]:
    """Return all baseline errors without stopping after the first failure."""

    errors = validate_strategy(strategy)
    if baseline.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        errors.append(f"baseline schema_version must be {SUPPORTED_SCHEMA_VERSION}")

    metadata = baseline.get("baseline")
    if not isinstance(metadata, Mapping) or not str(metadata.get("id", "")).strip():
        errors.append("baseline.id is required")

    dimensions = strategy.get("scorecard", {}).get("dimensions", {})
    required_dimensions = set(dimensions)
    minimum = float(strategy.get("scorecard", {}).get("min_score", 1.0))
    maximum = float(strategy.get("scorecard", {}).get("max_score", 10.0))

    videos = baseline.get("videos")
    if not isinstance(videos, list) or not videos:
        errors.append("videos must contain at least one evaluated video")
        return errors

    seen_video_ids: set[str] = set()
    for video_index, video in enumerate(videos):
        prefix = f"videos[{video_index}]"
        if not isinstance(video, Mapping):
            errors.append(f"{prefix} must be a mapping")
            continue
        video_id = str(video.get("id", "")).strip()
        if not video_id:
            errors.append(f"{prefix}.id is required")
        elif video_id in seen_video_ids:
            errors.append(f"duplicate video id: {video_id}")
        seen_video_ids.add(video_id)

        for field in ("project", "output"):
            value = str(video.get(field, "")).strip()
            if not value:
                errors.append(f"{prefix}.{field} is required")
            elif check_assets and workspace_root is not None and not (workspace_root / value).is_file():
                errors.append(f"{prefix}.{field} does not exist: {value}")

        reviews = video.get("reviews")
        if not isinstance(reviews, list) or not reviews:
            errors.append(f"{prefix}.reviews must contain at least one review")
            continue
        seen_reviewers: set[str] = set()
        for review_index, review in enumerate(reviews):
            review_prefix = f"{prefix}.reviews[{review_index}]"
            if not isinstance(review, Mapping):
                errors.append(f"{review_prefix} must be a mapping")
                continue
            reviewer_id = str(review.get("reviewer_id", "")).strip()
            if not reviewer_id:
                errors.append(f"{review_prefix}.reviewer_id is required")
            elif reviewer_id in seen_reviewers:
                errors.append(f"{prefix} has duplicate reviewer_id: {reviewer_id}")
            seen_reviewers.add(reviewer_id)

            scores = review.get("scores")
            if not isinstance(scores, Mapping):
                errors.append(f"{review_prefix}.scores must be a mapping")
                continue
            missing = required_dimensions - set(scores)
            unknown = set(scores) - required_dimensions
            if missing:
                errors.append(f"{review_prefix}.scores missing: {', '.join(sorted(missing))}")
            if unknown:
                errors.append(f"{review_prefix}.scores unknown: {', '.join(sorted(unknown))}")
            for dimension, value in scores.items():
                score = _number(value, f"{review_prefix}.scores.{dimension}", errors)
                if score is not None and not minimum <= score <= maximum:
                    errors.append(
                        f"{review_prefix}.scores.{dimension} must be between {minimum:g} and {maximum:g}"
                    )
    return errors


def summarize_baseline(baseline: Mapping[str, Any], strategy: Mapping[str, Any]) -> EditorialSummary:
    """Validate and aggregate a baseline using equal reviewer/video weighting."""

    errors = validate_baseline(baseline, strategy)
    if errors:
        raise EditorialConfigError("; ".join(errors))

    scorecard = strategy["scorecard"]
    dimensions: Mapping[str, Mapping[str, Any]] = scorecard["dimensions"]
    dimension_totals = {key: 0.0 for key in dimensions}
    video_rows: list[dict[str, Any]] = []
    review_count = 0

    for video in baseline["videos"]:
        reviews = video["reviews"]
        review_count += len(reviews)
        means = {
            key: sum(float(review["scores"][key]) for review in reviews) / len(reviews)
            for key in dimensions
        }
        for key, value in means.items():
            dimension_totals[key] += value
        weighted = sum(means[key] * float(config["weight"]) for key, config in dimensions.items())
        video_rows.append(
            {
                "id": video["id"],
                "title": video.get("title", video["id"]),
                "review_count": len(reviews),
                "dimensions": {key: round(value, 2) for key, value in means.items()},
                "score": round(weighted, 2),
            }
        )

    video_count = len(video_rows)
    dimension_means = {
        key: round(total / video_count, 2) for key, total in dimension_totals.items()
    }
    overall = sum(
        dimension_means[key] * float(config["weight"]) for key, config in dimensions.items()
    )
    return EditorialSummary(
        baseline_id=baseline["baseline"]["id"],
        video_count=video_count,
        review_count=review_count,
        dimensions=dimension_means,
        videos=tuple(video_rows),
        overall_score=round(overall, 2),
        release_threshold=float(scorecard["release_threshold"]),
        target_score=float(scorecard["target_score"]),
    )


def _format_table(summary: EditorialSummary, strategy: Mapping[str, Any]) -> str:
    labels = {
        key: config["label"] for key, config in strategy["scorecard"]["dimensions"].items()
    }
    lines = [
        f"Editorial baseline: {summary.baseline_id}",
        f"Videos: {summary.video_count} | Reviews: {summary.review_count}",
        "",
        "Video scores",
    ]
    for video in summary.videos:
        lines.append(f"  {video['score']:>4.2f}  {video['title']}")
    lines.extend(("", "Dimension scores"))
    for key, value in summary.dimensions.items():
        lines.append(f"  {value:>4.2f}  {labels[key]}")
    lines.extend(
        (
            "",
            f"Overall: {summary.overall_score:.2f}/10",
            f"Release threshold: {summary.release_threshold:.2f}/10",
            f"Target: {summary.target_score:.2f}/10",
            f"Gap to target: {summary.target_score - summary.overall_score:.2f}",
        )
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate and summarize a viewer-quality baseline")
    parser.add_argument("baseline", type=Path, help="Path to an editorial baseline YAML file")
    parser.add_argument("--strategy", type=Path, help="Override the strategy path declared by the baseline")
    parser.add_argument("--check-assets", action="store_true", help="Require referenced projects and outputs")
    parser.add_argument("--format", choices=("table", "json"), default="table")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    baseline_path = args.baseline.resolve()
    try:
        baseline = load_yaml_mapping(baseline_path)
        strategy_value = args.strategy or baseline.get("strategy")
        if not strategy_value:
            raise EditorialConfigError("baseline.strategy is required when --strategy is not supplied")
        strategy_path = Path(strategy_value)
        if not strategy_path.is_absolute():
            strategy_path = baseline_path.parent / strategy_path
        strategy = load_yaml_mapping(strategy_path.resolve())

        root_value = baseline.get("workspace_root", ".")
        workspace_root = (baseline_path.parent / str(root_value)).resolve()
        errors = validate_baseline(
            baseline,
            strategy,
            workspace_root=workspace_root,
            check_assets=args.check_assets,
        )
        if errors:
            raise EditorialConfigError("\n".join(f"- {error}" for error in errors))
        summary = summarize_baseline(baseline, strategy)
    except EditorialConfigError as exc:
        print(f"Editorial baseline validation failed:\n{exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(summary.as_dict(), indent=2, sort_keys=True))
    else:
        print(_format_table(summary, strategy))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
