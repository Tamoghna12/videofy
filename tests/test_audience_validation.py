import hashlib
import json
from pathlib import Path

from video_templates.core.audience_validation import (
    collect_review_responses,
    create_review_packs,
    summarize_study,
    validate_study,
)


def strategy():
    return {
        "schema_version": 1,
        "profile": {"id": "test"},
        "content_pillars": [{"id": "practical"}],
        "scorecard": {
            "min_score": 1,
            "max_score": 10,
            "release_threshold": 8,
            "target_score": 8.5,
            "dimensions": {
                "quality": {"label": "Quality", "weight": 0.5, "anchors": {8: "good"}},
                "value": {"label": "Value", "weight": 0.5, "anchors": {8: "good"}},
            },
        },
    }


def study(tmp_path: Path):
    for relative in ("projects/base.yaml", "projects/new.yaml", "edit/base.mp4", "edit/new.mp4"):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video" if path.suffix == ".mp4" else b"name: test\n")
    media_hash = hashlib.sha256(b"video").hexdigest()
    return {
        "schema_version": 1,
        "study": {
            "id": "phase4-test",
            "minimum_panel_size": 5,
            "release_rules": {
                "minimum_candidate_median": 8,
                "minimum_paired_improvement": 0.25,
                "max_dimension_regression": 0,
            },
        },
        "pairs": [
            {
                "id": "pair-one",
                "baseline": {
                    "project": "projects/base.yaml",
                    "output": "edit/base.mp4",
                    "sha256": media_hash,
                },
                "candidate": {
                    "project": "projects/new.yaml",
                    "output": "edit/new.mp4",
                    "sha256": media_hash,
                },
            }
        ],
        "reviews": [],
        "platform_measurements": [],
    }


def add_panel(document):
    for number in range(1, 6):
        for order, variant, score in ((1, "baseline", 7), (2, "candidate", 8.5)):
            document["reviews"].append(
                {
                    "reviewer_id": f"P{number:02d}",
                    "reviewer_type": "target_audience",
                    "pair_id": "pair-one",
                    "variant": variant,
                    "order": order,
                    "scores": {"quality": score, "value": score},
                    "media_sha256": document["pairs"][0][variant]["sha256"],
                }
            )


def test_repository_shape_validates_assets_and_collects(tmp_path):
    document = study(tmp_path)
    assert validate_study(document, strategy(), workspace_root=tmp_path, check_assets=True) == []
    summary = summarize_study(document, strategy())
    assert summary.status == "collecting"
    assert summary.complete_pair_count == 0
    assert not summary.release_ready


def test_complete_improved_panel_passes_release_gate(tmp_path):
    document = study(tmp_path)
    add_panel(document)
    assert validate_study(document, strategy(), workspace_root=tmp_path) == []
    summary = summarize_study(document, strategy())
    assert summary.status == "passed"
    assert summary.release_ready
    assert summary.pairs[0]["median_paired_improvement"] == 1.5


def test_completed_panel_below_threshold_fails(tmp_path):
    document = study(tmp_path)
    add_panel(document)
    for review in document["reviews"]:
        if review["variant"] == "candidate":
            review["scores"] = {"quality": 7.1, "value": 7.1}
    summary = summarize_study(document, strategy())
    assert summary.status == "failed"
    assert not summary.release_ready


def test_study_rejects_path_escape_and_non_target_review(tmp_path):
    document = study(tmp_path)
    document["pairs"][0]["candidate"]["output"] = "../outside.mp4"
    document["reviews"].append(
        {
            "reviewer_id": "creator",
            "reviewer_type": "expert_proxy",
            "pair_id": "pair-one",
            "variant": "candidate",
            "order": 1,
            "scores": {"quality": 8, "value": 8},
            "media_sha256": document["pairs"][0]["candidate"]["sha256"],
        }
    )
    errors = validate_study(document, strategy(), workspace_root=tmp_path)
    assert any("escapes workspace_root" in error for error in errors)
    assert any("reviewer_type must be target_audience" in error for error in errors)


def test_review_packs_are_blinded_and_counterbalanced(tmp_path):
    document = study(tmp_path)
    document["score_dimensions"] = ["quality", "value"]
    result = create_review_packs(document, tmp_path, tmp_path / "packs", 5)
    assert result["reviewer_count"] == 5
    assert (tmp_path / "packs" / "assignment_key.json").is_file()
    for number in range(1, 6):
        reviewer = tmp_path / "packs" / f"P{number:02d}"
        assert (reviewer / "clip_01.mp4").is_file()
        assert (reviewer / "clip_02.mp4").is_file()
        response = (reviewer / "response.yaml").read_text(encoding="utf-8")
        assert "baseline" not in response
        assert "candidate" not in response
        review_page = (reviewer / "index.html").read_text(encoding="utf-8")
        assert "baseline" not in review_page
        assert "candidate" not in review_page
    key = json.loads((tmp_path / "packs" / "assignment_key.json").read_text(encoding="utf-8"))
    for pair_id in {row["pair_id"] for row in key["assignments"]}:
        baseline_first = sum(
            row["variant"] == "baseline" and row["order"] == 1
            for row in key["assignments"]
            if row["pair_id"] == pair_id
        )
        candidate_first = sum(
            row["variant"] == "candidate" and row["order"] == 1
            for row in key["assignments"]
            if row["pair_id"] == pair_id
        )
        assert abs(baseline_first - candidate_first) <= 1

    manifest = json.loads((tmp_path / "packs" / "P01" / "manifest.json").read_text(encoding="utf-8"))
    completed = {
        "reviewer_id": "P01",
        "reviewer_type": "target_audience",
        "responses": [
            {
                **clip,
                "scores": {"quality": 8, "value": 7},
                "feedback": {"retained": "A clear takeaway"},
            }
            for clip in manifest["clips"]
        ],
    }
    (tmp_path / "packs" / "P01" / "response.completed.json").write_text(
        json.dumps(completed), encoding="utf-8"
    )
    normalized = collect_review_responses(tmp_path / "packs")
    assert len(normalized) == 2
    assert {row["variant"] for row in normalized} == {"baseline", "candidate"}


def test_repository_phase4_study_is_asset_bound_and_valid():
    import yaml

    root = Path(__file__).resolve().parents[1]
    study_path = root / "editorial" / "phase4" / "study.yaml"
    document = yaml.safe_load(study_path.read_text(encoding="utf-8"))
    strategy_document = yaml.safe_load((root / "editorial" / "strategy.yaml").read_text(encoding="utf-8"))
    # Rendered edit/ and _archive/ binaries are gitignored on fresh CI checkouts
    has_local_assets = (root / "edit").is_dir() and (root / "_archive").is_dir()
    assert validate_study(document, strategy_document, workspace_root=root, check_assets=has_local_assets) == []
