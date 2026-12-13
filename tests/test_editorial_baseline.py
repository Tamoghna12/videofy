import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import yaml

from video_templates.core.editorial_baseline import (
    EditorialConfigError,
    main,
    summarize_baseline,
    validate_baseline,
    validate_strategy,
)


class EditorialBaselineTests(unittest.TestCase):
    def _strategy(self):
        return {
            "schema_version": 1,
            "profile": {"id": "test"},
            "content_pillars": [{"id": "one"}],
            "scorecard": {
                "min_score": 1,
                "max_score": 10,
                "release_threshold": 8,
                "target_score": 8.5,
                "dimensions": {
                    "quality": {"label": "Quality", "weight": 0.5, "anchors": {5: "ok"}},
                    "value": {"label": "Value", "weight": 0.5, "anchors": {5: "ok"}},
                },
            },
        }

    def _baseline(self):
        return {
            "schema_version": 1,
            "baseline": {"id": "test-baseline"},
            "videos": [
                {
                    "id": "video-one",
                    "project": "projects/one.yaml",
                    "output": "edit/one.mp4",
                    "reviews": [
                        {
                            "reviewer_id": "a",
                            "scores": {"quality": 8, "value": 6},
                        },
                        {
                            "reviewer_id": "b",
                            "scores": {"quality": 10, "value": 8},
                        },
                    ],
                }
            ],
        }

    def test_valid_strategy_and_baseline(self):
        strategy = self._strategy()
        baseline = self._baseline()
        self.assertEqual(validate_strategy(strategy), [])
        self.assertEqual(validate_baseline(baseline, strategy), [])

        summary = summarize_baseline(baseline, strategy)
        self.assertEqual(summary.video_count, 1)
        self.assertEqual(summary.review_count, 2)
        self.assertEqual(summary.dimensions, {"quality": 9.0, "value": 7.0})
        self.assertEqual(summary.overall_score, 8.0)

    def test_strategy_rejects_invalid_weights(self):
        strategy = self._strategy()
        strategy["scorecard"]["dimensions"]["value"]["weight"] = 0.25
        errors = validate_strategy(strategy)
        self.assertTrue(any("weights must total 1.0" in error for error in errors))

    def test_baseline_reports_all_score_shape_errors(self):
        strategy = self._strategy()
        baseline = self._baseline()
        baseline["videos"][0]["reviews"][0]["scores"] = {"quality": 11, "other": 5}
        errors = validate_baseline(baseline, strategy)
        self.assertTrue(any("missing: value" in error for error in errors))
        self.assertTrue(any("unknown: other" in error for error in errors))
        self.assertTrue(any("must be between 1 and 10" in error for error in errors))

    def test_duplicate_video_and_reviewer_ids_are_rejected(self):
        strategy = self._strategy()
        baseline = self._baseline()
        duplicate = dict(baseline["videos"][0])
        baseline["videos"].append(duplicate)
        baseline["videos"][0]["reviews"][1]["reviewer_id"] = "a"
        errors = validate_baseline(baseline, strategy)
        self.assertIn("duplicate video id: video-one", errors)
        self.assertIn("videos[0] has duplicate reviewer_id: a", errors)

    def test_summary_refuses_invalid_input(self):
        baseline = self._baseline()
        baseline["videos"] = []
        with self.assertRaises(EditorialConfigError):
            summarize_baseline(baseline, self._strategy())

    def test_cli_emits_json_and_checks_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "projects").mkdir()
            (root / "edit").mkdir()
            (root / "projects" / "one.yaml").write_text("name: one\n", encoding="utf-8")
            (root / "edit" / "one.mp4").write_bytes(b"video")

            strategy_path = root / "strategy.yaml"
            baseline_path = root / "baseline.yaml"
            strategy_path.write_text(yaml.safe_dump(self._strategy()), encoding="utf-8")
            baseline = self._baseline()
            baseline["strategy"] = "strategy.yaml"
            baseline["workspace_root"] = "."
            baseline_path.write_text(yaml.safe_dump(baseline), encoding="utf-8")

            stdout = StringIO()
            stderr = StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main([str(baseline_path), "--check-assets", "--format", "json"])
            self.assertEqual(code, 0, stderr.getvalue())
            report = json.loads(stdout.getvalue())
            self.assertEqual(report["overall_score"], 8.0)

    def test_repository_baseline_is_valid(self):
        root = Path(__file__).resolve().parents[1]
        baseline_path = root / "editorial" / "baselines" / "viewer_baseline_2026-09-30.yaml"
        baseline = yaml.safe_load(baseline_path.read_text(encoding="utf-8"))
        strategy = yaml.safe_load((root / "editorial" / "strategy.yaml").read_text(encoding="utf-8"))
        # Rendered edit/ deliverables are gitignored on fresh CI checkouts
        has_local_assets = (root / "edit").is_dir()
        self.assertEqual(validate_baseline(baseline, strategy, workspace_root=root, check_assets=has_local_assets), [])


if __name__ == "__main__":
    unittest.main()
