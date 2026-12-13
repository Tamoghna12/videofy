"""Blinded paired-viewer validation and Phase 4 release evidence."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import shutil
import statistics
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from video_templates.core.editorial_baseline import load_yaml_mapping, validate_strategy


SUPPORTED_SCHEMA_VERSION = 1
VARIANTS = ("baseline", "candidate")


class AudienceValidationError(ValueError):
    """Raised when a Phase 4 study or operation is invalid."""


@dataclass(frozen=True)
class Phase4Summary:
    study_id: str
    status: str
    minimum_panel_size: int
    pair_count: int
    complete_pair_count: int
    target_reviewer_count: int
    pairs: tuple[dict[str, Any], ...]
    release_ready: bool
    blockers: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_workspace_path(workspace_root: Path, value: object, field: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise AudienceValidationError(f"{field} must be a non-empty relative path")
    relative = Path(value)
    if relative.is_absolute():
        raise AudienceValidationError(f"{field} must be relative for a portable study")
    resolved = (workspace_root / relative).resolve()
    if resolved != workspace_root and workspace_root not in resolved.parents:
        raise AudienceValidationError(f"{field} escapes workspace_root")
    return resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_study_context(study_path: Path) -> tuple[dict[str, Any], dict[str, Any], Path]:
    study_path = study_path.resolve()
    study = load_yaml_mapping(study_path)
    strategy_value = study.get("strategy")
    if not isinstance(strategy_value, str) or not strategy_value.strip():
        raise AudienceValidationError("strategy must be a relative YAML path")
    if Path(strategy_value).is_absolute():
        raise AudienceValidationError("strategy must be a relative YAML path")
    strategy_path = (study_path.parent / strategy_value).resolve()
    strategy = load_yaml_mapping(strategy_path)
    root_value = study.get("workspace_root", ".")
    if not isinstance(root_value, str) or Path(root_value).is_absolute():
        raise AudienceValidationError("workspace_root must be a relative path")
    workspace_root = (study_path.parent / root_value).resolve()
    reviews_file = study.get("reviews_file")
    if reviews_file:
        if not isinstance(reviews_file, str) or Path(reviews_file).is_absolute():
            raise AudienceValidationError("reviews_file must be a relative path")
        reviews_path = (study_path.parent / reviews_file).resolve()
        if reviews_path != study_path.parent and study_path.parent not in reviews_path.parents:
            raise AudienceValidationError("reviews_file escapes the study directory")
        review_document = load_yaml_mapping(reviews_path)
        external_reviews = review_document.get("reviews", [])
        if not isinstance(external_reviews, list):
            raise AudienceValidationError("reviews_file must contain a reviews list")
        study = dict(study)
        study["reviews"] = list(study.get("reviews", [])) + external_reviews
    return study, strategy, workspace_root


def validate_study(
    study: Mapping[str, Any],
    strategy: Mapping[str, Any],
    *,
    workspace_root: Path,
    check_assets: bool = False,
) -> list[str]:
    errors = validate_strategy(strategy)
    if study.get("schema_version") != SUPPORTED_SCHEMA_VERSION:
        errors.append(f"schema_version must be {SUPPORTED_SCHEMA_VERSION}")

    metadata = study.get("study")
    if not isinstance(metadata, Mapping):
        errors.append("study must be a mapping")
        return errors
    if not str(metadata.get("id", "")).strip():
        errors.append("study.id is required")
    panel_size = metadata.get("minimum_panel_size")
    if isinstance(panel_size, bool) or not isinstance(panel_size, int) or panel_size < 5:
        errors.append("study.minimum_panel_size must be an integer of at least 5")

    scorecard = strategy.get("scorecard", {})
    dimensions = scorecard.get("dimensions", {}) if isinstance(scorecard, Mapping) else {}
    dimension_names = set(dimensions)
    minimum = scorecard.get("min_score", 1)
    maximum = scorecard.get("max_score", 10)

    pairs = study.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        errors.append("pairs must contain at least one baseline/candidate comparison")
        return errors
    pair_ids: set[str] = set()
    pair_hashes: dict[tuple[str, str], str] = {}
    for pair_index, pair in enumerate(pairs):
        prefix = f"pairs[{pair_index}]"
        if not isinstance(pair, Mapping):
            errors.append(f"{prefix} must be a mapping")
            continue
        pair_id = str(pair.get("id", "")).strip()
        if not pair_id:
            errors.append(f"{prefix}.id is required")
        elif pair_id in pair_ids:
            errors.append(f"duplicate pair id: {pair_id}")
        pair_ids.add(pair_id)
        for variant in VARIANTS:
            row = pair.get(variant)
            field = f"{prefix}.{variant}"
            if not isinstance(row, Mapping):
                errors.append(f"{field} must be a mapping")
                continue
            for asset_field in ("project", "output"):
                try:
                    path = _safe_workspace_path(workspace_root, row.get(asset_field), f"{field}.{asset_field}")
                except AudienceValidationError as error:
                    errors.append(str(error))
                    continue
                if check_assets and not path.is_file():
                    errors.append(f"{field}.{asset_field} does not exist: {path}")
                expected_hash = row.get("sha256") if asset_field == "output" else None
                if asset_field == "output" and (
                    not isinstance(expected_hash, str)
                    or len(expected_hash) != 64
                    or any(character not in "0123456789abcdef" for character in expected_hash.casefold())
                ):
                    errors.append(f"{field}.sha256 must be a 64-character SHA-256 digest")
                elif check_assets and path.is_file() and expected_hash and _sha256(path) != expected_hash:
                    errors.append(f"{field}.sha256 does not match: {path}")
                if asset_field == "output" and isinstance(expected_hash, str):
                    pair_hashes[(pair_id, variant)] = expected_hash

    seen_reviews: set[tuple[str, str, str]] = set()
    review_orders: dict[tuple[str, str], dict[str, int]] = {}
    reviews = study.get("reviews", [])
    if not isinstance(reviews, list):
        errors.append("reviews must be a list")
        reviews = []
    for review_index, review in enumerate(reviews):
        prefix = f"reviews[{review_index}]"
        if not isinstance(review, Mapping):
            errors.append(f"{prefix} must be a mapping")
            continue
        reviewer_id = str(review.get("reviewer_id", "")).strip()
        pair_id = str(review.get("pair_id", "")).strip()
        variant = review.get("variant")
        if not reviewer_id:
            errors.append(f"{prefix}.reviewer_id is required")
        if review.get("reviewer_type") != "target_audience":
            errors.append(f"{prefix}.reviewer_type must be target_audience")
        if pair_id not in pair_ids:
            errors.append(f"{prefix}.pair_id is unknown: {pair_id}")
        if variant not in VARIANTS:
            errors.append(f"{prefix}.variant must be baseline or candidate")
        key = (reviewer_id, pair_id, str(variant))
        if key in seen_reviews:
            errors.append(f"duplicate review: {reviewer_id}/{pair_id}/{variant}")
        seen_reviews.add(key)
        order = review.get("order")
        if order not in (1, 2):
            errors.append(f"{prefix}.order must be 1 or 2")
        elif variant in VARIANTS:
            review_orders.setdefault((reviewer_id, pair_id), {})[str(variant)] = order
        expected_media_hash = pair_hashes.get((pair_id, str(variant)))
        if expected_media_hash and review.get("media_sha256") != expected_media_hash:
            errors.append(f"{prefix}.media_sha256 does not match the bound {variant} media")
        scores = review.get("scores")
        if not isinstance(scores, Mapping):
            errors.append(f"{prefix}.scores must be a mapping")
            continue
        missing = dimension_names - set(scores)
        unknown = set(scores) - dimension_names
        if missing:
            errors.append(f"{prefix}.scores missing: {', '.join(sorted(missing))}")
        if unknown:
            errors.append(f"{prefix}.scores unknown: {', '.join(sorted(unknown))}")
        for name in dimension_names & set(scores):
            value = scores[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"{prefix}.scores.{name} must be numeric")
            elif not float(minimum) <= float(value) <= float(maximum):
                errors.append(f"{prefix}.scores.{name} must be between {minimum} and {maximum}")

    for (reviewer_id, pair_id), orders in review_orders.items():
        if all(variant in orders for variant in VARIANTS) and orders["baseline"] == orders["candidate"]:
            errors.append(f"{reviewer_id}/{pair_id} baseline and candidate must have different presentation orders")

    measurements = study.get("platform_measurements", [])
    if not isinstance(measurements, list):
        errors.append("platform_measurements must be a list")
    else:
        rate_fields = {"opening_hold_rate", "completion_rate", "rewatch_rate", "saves_per_view", "shares_per_view"}
        for index, measurement in enumerate(measurements):
            prefix = f"platform_measurements[{index}]"
            if not isinstance(measurement, Mapping):
                errors.append(f"{prefix} must be a mapping")
                continue
            if measurement.get("pair_id") not in pair_ids:
                errors.append(f"{prefix}.pair_id is unknown")
            if measurement.get("variant") not in VARIANTS:
                errors.append(f"{prefix}.variant must be baseline or candidate")
            views = measurement.get("views")
            if isinstance(views, bool) or not isinstance(views, int) or views < 1:
                errors.append(f"{prefix}.views must be a positive integer")
            for field in rate_fields:
                if field not in measurement:
                    continue
                value = measurement[field]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                    errors.append(f"{prefix}.{field} must be between 0 and 1")
            watch_time = measurement.get("average_watch_time_seconds")
            if watch_time is not None and (
                isinstance(watch_time, bool) or not isinstance(watch_time, (int, float)) or watch_time < 0
            ):
                errors.append(f"{prefix}.average_watch_time_seconds must be non-negative")
    return errors


def _weighted_score(scores: Mapping[str, Any], dimensions: Mapping[str, Any]) -> float:
    return sum(float(scores[name]) * float(config["weight"]) for name, config in dimensions.items())


def summarize_study(study: Mapping[str, Any], strategy: Mapping[str, Any]) -> Phase4Summary:
    scorecard = strategy["scorecard"]
    dimensions = scorecard["dimensions"]
    metadata = study["study"]
    panel_size = int(metadata["minimum_panel_size"])
    reviews = [review for review in study.get("reviews", []) if review.get("reviewer_type") == "target_audience"]
    rules = metadata.get("release_rules", {})
    minimum_median = float(rules.get("minimum_candidate_median", scorecard["release_threshold"]))
    minimum_delta = float(rules.get("minimum_paired_improvement", 0.0))
    max_regression = float(rules.get("max_dimension_regression", 0.0))

    pair_rows = []
    blockers = []
    complete_pair_count = 0
    all_reviewers: set[str] = set()
    for pair in study["pairs"]:
        pair_id = pair["id"]
        by_reviewer: dict[str, dict[str, Mapping[str, Any]]] = {}
        for review in reviews:
            if review.get("pair_id") == pair_id and review.get("variant") in VARIANTS:
                reviewer_id = str(review["reviewer_id"])
                by_reviewer.setdefault(reviewer_id, {})[str(review["variant"])] = review
        paired = {key: value for key, value in by_reviewer.items() if all(v in value for v in VARIANTS)}
        all_reviewers.update(paired)
        complete = len(paired) >= panel_size
        if complete:
            complete_pair_count += 1
        else:
            blockers.append(f"{pair_id}: needs {panel_size - len(paired)} more complete paired target-viewer reviews")

        medians: dict[str, Any] = {}
        if paired:
            for variant in VARIANTS:
                rows = [item[variant] for item in paired.values()]
                dimension_medians = {
                    name: round(statistics.median(float(row["scores"][name]) for row in rows), 2)
                    for name in dimensions
                }
                overall_values = [_weighted_score(row["scores"], dimensions) for row in rows]
                medians[variant] = {
                    "dimensions": dimension_medians,
                    "overall": round(statistics.median(overall_values), 2),
                }
            deltas = [
                _weighted_score(items["candidate"]["scores"], dimensions)
                - _weighted_score(items["baseline"]["scores"], dimensions)
                for items in paired.values()
            ]
            paired_delta = round(statistics.median(deltas), 2)
        else:
            paired_delta = None

        passed = False
        if complete:
            candidate_score = medians["candidate"]["overall"]
            regressions = {
                name: round(medians["candidate"]["dimensions"][name] - medians["baseline"]["dimensions"][name], 2)
                for name in dimensions
            }
            passed = (
                candidate_score >= minimum_median
                and paired_delta is not None
                and paired_delta >= minimum_delta
                and all(delta >= -max_regression for delta in regressions.values())
            )
            if not passed:
                blockers.append(f"{pair_id}: completed panel does not satisfy release rules")
        pair_rows.append(
            {
                "id": pair_id,
                "paired_target_reviewers": len(paired),
                "complete": complete,
                "medians": medians,
                "median_paired_improvement": paired_delta,
                "passed": passed,
            }
        )

    ready = complete_pair_count == len(study["pairs"]) and all(row["passed"] for row in pair_rows)
    status = "passed" if ready else ("failed" if complete_pair_count == len(study["pairs"]) else "collecting")
    return Phase4Summary(
        study_id=str(metadata["id"]),
        status=status,
        minimum_panel_size=panel_size,
        pair_count=len(study["pairs"]),
        complete_pair_count=complete_pair_count,
        target_reviewer_count=len(all_reviewers),
        pairs=tuple(pair_rows),
        release_ready=ready,
        blockers=tuple(blockers),
    )


def _review_html(reviewer_id: str, clips: list[dict[str, Any]], dimensions: Mapping[str, str]) -> str:
    cards = []
    options = "".join(f'<option value="{value}">{value}</option>' for value in range(1, 11))
    for clip in clips:
        score_fields = "".join(
            f'<label>{html.escape(label)}<select data-score="{html.escape(name)}" required>'
            f'<option value="">Choose 1-10</option>{options}</select></label>'
            for name, label in dimensions.items()
        )
        cards.append(
            f'<section class="clip" data-clip="{html.escape(clip["clip"])}">'
            f'<h2>Clip {int(clip["clip_number"])} of {len(clips)}</h2>'
            f'<video controls playsinline preload="metadata" src="{html.escape(clip["clip"])}"></video>'
            f'<div class="scores">{score_fields}</div>'
            '<label>Where did your interest drop?<textarea data-feedback="interest_drop"></textarea></label>'
            '<label>What do you remember or take away?<textarea data-feedback="retained"></textarea></label>'
            '<label>Would you save, share, or follow? Why?<textarea data-feedback="save_share_follow"></textarea></label>'
            "</section>"
        )
    public_config = json.dumps(
        [{key: value for key, value in clip.items() if key in {"clip", "pair_slot", "order"}} for clip in clips]
    ).replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Videofy viewer study {html.escape(reviewer_id)}</title>
<style>
body{{font:16px system-ui,sans-serif;max-width:760px;margin:auto;padding:24px;background:#111;color:#eee}}
.notice{{padding:16px;background:#20242b;border-left:4px solid #68d391}}.clip{{margin:32px 0;padding:20px;background:#1b1b1b;border-radius:12px}}
video{{display:block;width:min(100%,360px);max-height:70vh;margin:12px auto;background:#000}}label{{display:block;margin:12px 0}}
.scores{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px}}select,textarea{{display:block;width:100%;margin-top:5px;padding:8px;box-sizing:border-box}}
textarea{{min-height:70px}}button{{font-size:18px;padding:12px 18px;background:#68d391;border:0;border-radius:8px;cursor:pointer}}
</style></head><body>
<h1>Viewer study</h1><div class="notice">Reviewer {html.escape(reviewer_id)}. Watch each clip once, in order, with your normal sound/caption behaviour. Score independently before discussing it.</div>
{''.join(cards)}
<button id="download">Download completed response</button>
<script>
const reviewer={json.dumps(reviewer_id)}, clips={public_config};
document.getElementById('download').addEventListener('click',()=>{{
  const responses=[]; let complete=true;
  document.querySelectorAll('.clip').forEach((section,index)=>{{
    const scores={{}}; section.querySelectorAll('[data-score]').forEach(input=>{{if(!input.value)complete=false; scores[input.dataset.score]=Number(input.value)}});
    const feedback={{}}; section.querySelectorAll('[data-feedback]').forEach(input=>feedback[input.dataset.feedback]=input.value.trim());
    responses.push({{...clips[index],scores,feedback}});
  }});
  if(!complete){{alert('Please score every dimension for every clip.');return}}
  const payload={{reviewer_id:reviewer,reviewer_type:'target_audience',responses}};
  const blob=new Blob([JSON.stringify(payload,null,2)+'\\n'],{{type:'application/json'}});
  const link=document.createElement('a'); link.href=URL.createObjectURL(blob); link.download='response.completed.json'; link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}});
</script></body></html>"""


def collect_review_responses(packs_dir: Path) -> list[dict[str, Any]]:
    """Normalize completed participant response files using the private assignment key."""
    packs_dir = packs_dir.resolve()
    key_path = packs_dir / "assignment_key.json"
    key_document = json.loads(key_path.read_text(encoding="utf-8"))
    assignments = {
        (str(row["reviewer_id"]), str(row["clip"])): row for row in key_document.get("assignments", [])
    }
    reviews = []
    seen: set[tuple[str, str]] = set()
    for response_path in sorted(packs_dir.glob("P*/response.completed.json")):
        document = json.loads(response_path.read_text(encoding="utf-8"))
        reviewer_id = str(document.get("reviewer_id", ""))
        if reviewer_id != response_path.parent.name:
            raise AudienceValidationError(f"Reviewer ID does not match response directory: {response_path}")
        if document.get("reviewer_type") != "target_audience":
            raise AudienceValidationError(f"Invalid reviewer_type in {response_path}")
        responses = document.get("responses")
        if not isinstance(responses, list):
            raise AudienceValidationError(f"responses must be a list in {response_path}")
        for response in responses:
            clip = str(response.get("clip", "")) if isinstance(response, Mapping) else ""
            assignment = assignments.get((reviewer_id, clip))
            if not assignment:
                raise AudienceValidationError(f"Unknown clip assignment {reviewer_id}/{clip}")
            key = (reviewer_id, clip)
            if key in seen:
                raise AudienceValidationError(f"Duplicate completed response {reviewer_id}/{clip}")
            seen.add(key)
            reviews.append(
                {
                    "reviewer_id": reviewer_id,
                    "reviewer_type": "target_audience",
                    "pair_id": assignment["pair_id"],
                    "variant": assignment["variant"],
                    "order": assignment["order"],
                    "scores": response.get("scores"),
                    "evidence": response.get("feedback", {}),
                    "media_sha256": assignment["sha256"],
                }
            )
    return reviews


def create_review_packs(
    study: Mapping[str, Any], workspace_root: Path, output_dir: Path, reviewer_count: int
) -> dict[str, Any]:
    if reviewer_count < int(study["study"]["minimum_panel_size"]):
        raise AudienceValidationError("reviewer_count cannot be below study.minimum_panel_size")
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    assignment_key = []
    reviewers = []
    pairs = list(study["pairs"])
    for reviewer_index in range(reviewer_count):
        reviewer_id = f"P{reviewer_index + 1:02d}"
        reviewer_dir = output_dir / reviewer_id
        reviewer_dir.mkdir(parents=True, exist_ok=True)
        ordered_pairs = pairs[reviewer_index % len(pairs) :] + pairs[: reviewer_index % len(pairs)]
        if reviewer_index % 2:
            ordered_pairs.reverse()
        response_rows = []
        public_clips = []
        clip_number = 0
        for pair_index, pair in enumerate(ordered_pairs):
            variants = list(VARIANTS)
            if (reviewer_index + pair_index) % 2:
                variants.reverse()
            for order, variant in enumerate(variants, start=1):
                clip_number += 1
                source = _safe_workspace_path(
                    workspace_root, pair[variant]["output"], f"pairs.{pair['id']}.{variant}.output"
                )
                filename = f"clip_{clip_number:02d}{source.suffix.lower()}"
                destination = reviewer_dir / filename
                if destination.exists():
                    same_file = False
                    try:
                        same_file = os.path.samefile(source, destination)
                    except OSError:
                        pass
                    if not same_file and _sha256(destination) != _sha256(source):
                        raise FileExistsError(f"Existing review clip differs: {destination}")
                else:
                    try:
                        os.link(source, destination)
                    except OSError:
                        shutil.copy2(source, destination)
                public_clips.append(
                    {"clip": filename, "clip_number": clip_number, "pair_slot": pair_index + 1, "order": order}
                )
                response_rows.append(
                    {
                        "clip": filename,
                        "pair_slot": pair_index + 1,
                        "order": order,
                        "scores": {name: None for name in study["score_dimensions"]},
                        "feedback": {"interest_drop": "", "retained": "", "save_share_follow": ""},
                    }
                )
                assignment_key.append(
                    {
                        "reviewer_id": reviewer_id,
                        "clip": filename,
                        "pair_id": pair["id"],
                        "variant": variant,
                        "order": order,
                        "sha256": pair[variant]["sha256"],
                    }
                )
        (reviewer_dir / "manifest.json").write_text(
            json.dumps({"reviewer_id": reviewer_id, "clips": public_clips}, indent=2) + "\n", encoding="utf-8"
        )
        (reviewer_dir / "response.yaml").write_text(
            yaml.safe_dump({"reviewer_id": reviewer_id, "reviewer_type": "target_audience", "responses": response_rows}, sort_keys=False),
            encoding="utf-8",
        )
        labels = study.get("score_labels", {name: name.replace("_", " ").title() for name in study["score_dimensions"]})
        (reviewer_dir / "index.html").write_text(
            _review_html(reviewer_id, public_clips, labels), encoding="utf-8"
        )
        reviewers.append({"reviewer_id": reviewer_id, "directory": str(reviewer_dir)})
    key_path = output_dir / "assignment_key.json"
    key_path.write_text(json.dumps({"study_id": study["study"]["id"], "assignments": assignment_key}, indent=2) + "\n", encoding="utf-8")
    return {"reviewer_count": reviewer_count, "reviewers": reviewers, "assignment_key": str(key_path)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path)
    parser.add_argument("--check-assets", action="store_true")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--make-packs", type=Path)
    parser.add_argument("--reviewer-count", type=int)
    parser.add_argument("--ingest-packs", type=Path, help="Read P*/response.completed.json files")
    parser.add_argument("--reviews-output", type=Path, help="Normalized reviews YAML written during ingestion")
    parser.add_argument("--gate", action="store_true", help="Return non-zero until the real viewer release gate passes")
    args = parser.parse_args(argv)
    try:
        study, strategy, workspace_root = resolve_study_context(args.study)
        collected_count = None
        if args.ingest_packs:
            collected_reviews = collect_review_responses(args.ingest_packs)
            if not collected_reviews:
                raise AudienceValidationError(f"No completed responses found under {args.ingest_packs}")
            study = dict(study)
            study["reviews"] = collected_reviews
            reviews_output = (args.reviews_output or (args.study.resolve().parent / "reviews.yaml")).resolve()
            reviews_output.parent.mkdir(parents=True, exist_ok=True)
            reviews_output.write_text(
                yaml.safe_dump({"reviews": collected_reviews}, sort_keys=False), encoding="utf-8"
            )
            collected_count = len(collected_reviews)
        errors = validate_study(study, strategy, workspace_root=workspace_root, check_assets=args.check_assets)
        if errors:
            raise AudienceValidationError("\n".join(errors))
        runtime_study = dict(study)
        runtime_study["score_dimensions"] = list(strategy["scorecard"]["dimensions"])
        runtime_study["score_labels"] = {
            name: config.get("label", name.replace("_", " ").title())
            for name, config in strategy["scorecard"]["dimensions"].items()
        }
        summary = summarize_study(study, strategy)
        payload: dict[str, Any] = {"validation": "passed", "summary": summary.as_dict()}
        if collected_count is not None:
            payload["collected_review_rows"] = collected_count
        if args.make_packs:
            count = args.reviewer_count or int(study["study"]["minimum_panel_size"])
            payload["review_packs"] = create_review_packs(runtime_study, workspace_root, args.make_packs, count)
        if args.report:
            args.report.resolve().parent.mkdir(parents=True, exist_ok=True)
            args.report.resolve().write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        if args.format == "json":
            print(json.dumps(payload, indent=2))
        else:
            print(f"Phase 4 study: {summary.study_id}")
            print(f"Validation: passed | Status: {summary.status}")
            print(f"Complete pairs: {summary.complete_pair_count}/{summary.pair_count}")
            for blocker in summary.blockers:
                print(f"  - {blocker}")
        return 2 if args.gate and not summary.release_ready else 0
    except (AudienceValidationError, OSError, KeyError, yaml.YAMLError) as error:
        print(f"Phase 4 validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
