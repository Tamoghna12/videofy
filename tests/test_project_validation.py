import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

import render_template
from video_templates.core.project_validation import validate_recipe


class ProjectValidationTests(unittest.TestCase):
    def _recipe(self, root: Path):
        footage = root / "footage"
        footage.mkdir()
        (footage / "clip.mp4").write_bytes(b"placeholder")
        return {
            "name": "Test project",
            "preset": "fast_cuts_short",
            "footage_dir": "footage",
            "output_file": "output/test.mp4",
            "_project_dir": root,
        }

    def _v2_recipe(self, root: Path):
        recipe = self._recipe(root)
        recipe.update(
            {
                "recipe_version": 2,
                "aspect": "9:16",
                "music": "test_track.mp3",
                "music_rights": {
                    "asset": "test_track.mp3",
                    "license_type": "original",
                    "commercial_use": True,
                    "evidence": "Created for the test fixture",
                },
                "editorial": {
                    "audience": {
                        "primary": "International postgraduate students living away from home",
                        "awareness": "cold",
                    },
                    "content_pillar": "migration_identity",
                    "viewer_promise": "Show a specific emotional truth about moving abroad.",
                    "hook": {
                        "primary": "Moving abroad changes more than your address.",
                        "alternatives": [
                            "Nobody warned me about the silence after landing.",
                            "Two suitcases can hold a life, but not a home.",
                        ],
                    },
                    "payoff": "Solitude can become useful space for rebuilding identity.",
                    "viewer_value": {
                        "type": "emotional_insight",
                        "takeaway": "Early isolation after relocation is normal and temporary.",
                    },
                    "target_duration_seconds": 48,
                },
            }
        )
        return recipe

    def test_valid_recipe(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = self._recipe(Path(temp))
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            self.assertTrue(result.valid, result.errors)
            self.assertIn("legacy_editorial_contract", {issue.code for issue in result.warnings})

    def test_valid_v2_editorial_contract(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = self._v2_recipe(Path(temp))
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            self.assertTrue(result.valid, result.errors)
            self.assertNotIn("legacy_editorial_contract", {issue.code for issue in result.warnings})

    def test_v2_requires_editorial_contract(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = self._recipe(Path(temp))
            cfg["recipe_version"] = 2
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            self.assertIn("missing_editorial_contract", {issue.code for issue in result.errors})

    def test_v2_reports_editorial_shape_and_value_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = self._v2_recipe(Path(temp))
            cfg["editorial"]["content_pillar"] = "viral_content"
            cfg["editorial"]["hook"]["alternatives"] = [cfg["editorial"]["hook"]["primary"]]
            cfg["editorial"]["viewer_value"]["type"] = "vibes"
            cfg["editorial"]["target_duration_seconds"] = 5
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            codes = {issue.code for issue in result.errors}
            self.assertTrue(
                {
                    "unknown_content_pillar",
                    "insufficient_hook_alternatives",
                    "unknown_viewer_value_type",
                    "editorial_duration_too_short",
                }.issubset(codes)
            )

    def test_v2_blocks_unverified_or_mismatched_music_rights(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = self._v2_recipe(Path(temp))
            cfg["music_rights"]["asset"] = "different.mp3"
            cfg["music_rights"]["commercial_use"] = False
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            codes = {issue.code for issue in result.errors}
            self.assertTrue(
                {"music_rights_asset_mismatch", "music_not_cleared_for_commercial_use"}.issubset(codes)
            )

    def test_v2_warns_about_retention_and_duration_risks(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = self._v2_recipe(Path(temp))
            cfg["editorial"]["hook"]["primary"] = (
                "This deliberately overlong opening sentence explains far too much before giving a cold viewer "
                "a compelling reason to continue watching."
            )
            cfg["editorial"]["target_duration_seconds"] = 61
            cfg["max_duration"] = 80
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            codes = {issue.code for issue in result.warnings}
            self.assertTrue(
                {"long_primary_hook", "long_short_form_target", "duration_budget_mismatch"}.issubset(codes)
            )

    def test_missing_footage_is_error(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = {
                "preset": "fast_cuts_short",
                "footage_dir": "missing",
                "output_file": "out.mp4",
                "_project_dir": root,
            }
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            self.assertFalse(result.valid)
            self.assertIn("footage_not_found", {issue.code for issue in result.errors})

    def test_invalid_shot_timing_and_file_are_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = self._recipe(root)
            cfg["shots"] = [{"file": "missing.mp4", "start": 5, "end": 2}]
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            codes = {issue.code for issue in result.errors}
            self.assertIn("shot_file_not_found", codes)
            self.assertIn("invalid_shot_timing", codes)

    def test_absolute_project_path_is_supported_by_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = self._recipe(root)
            cfg.pop("_project_dir")
            recipe = root / "project.yaml"
            recipe.write_text(yaml.safe_dump(cfg), encoding="utf-8")
            command = [sys.executable, str(Path(render_template.__file__).resolve()), "--project", str(recipe), "--validate"]
            completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(completed.returncode, 0, (completed.stdout or "") + (completed.stderr or ""))

    def test_absolute_glob_expansion(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "a.yaml").touch()
            (root / "b.yaml").touch()
            matches = render_template.expand_project_paths(str(root / "*.yaml"))
            self.assertEqual([path.name for path in matches], ["a.yaml", "b.yaml"])

    def test_unknown_preset_missing_output_and_empty_footage_are_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            footage = root / "footage"
            footage.mkdir()
            cfg = {"preset": "unknown", "footage_dir": "footage", "_project_dir": root}
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            codes = {issue.code for issue in result.errors}
            self.assertTrue({"unknown_preset", "missing_output", "empty_footage"}.issubset(codes))

    def test_voiceover_schema_is_enforced(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = self._recipe(root)
            cfg["voiceover"] = {"text": "", "speed": 4}
            result = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            codes = {issue.code for issue in result.errors}
            self.assertTrue({"empty_voiceover", "invalid_voiceover_speed"}.issubset(codes))


if __name__ == "__main__":
    unittest.main()
