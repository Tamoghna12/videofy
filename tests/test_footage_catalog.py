import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import render_template
from video_templates.core.footage_catalog import (
    catalog_footage,
    is_auto_window_shot,
    select_best_window,
)
from video_templates.core.project_validation import validate_recipe
from video_templates.core.story_planner import build_story_plan


class FootageCatalogTests(unittest.TestCase):
    def _write_checkerboard(self, path: Path):
        grid = np.indices((720, 1280)).sum(axis=0) % 2
        rgb = np.repeat((grid * 255).astype(np.uint8)[..., None], 3, axis=2)
        Image.fromarray(rgb).save(path)

    def test_catalog_ranks_quality_and_marks_duplicates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_checkerboard(root / "harbour_view.jpg")
            self._write_checkerboard(root / "harbour_view_copy.jpg")
            Image.new("RGB", (320, 240), color=(5, 5, 5)).save(root / "dark_frame.jpg")
            cfg = {
                "aspect": "16:9",
                "title": "Harbour journey",
                "editorial": {
                    "viewer_promise": "Show the harbour clearly",
                    "hook": {"primary": "A harbour at blue hour"},
                    "viewer_value": {"takeaway": "Visit the harbour"},
                },
            }

            items = catalog_footage(root, cfg=cfg, cache_dir=root / "cache", workers=1)
            self.assertEqual(len(items), 3)
            self.assertGreater(items[0].technical_score, items[-1].technical_score)
            self.assertTrue(any(item.duplicate_of for item in items))
            dark = next(item for item in items if item.path.endswith("dark_frame.jpg"))
            self.assertIn("dark", dark.notes)

    def test_catalog_cache_returns_same_results(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_checkerboard(root / "coast.jpg")
            first = catalog_footage(root, cache_dir=root / "cache", workers=1)
            second = catalog_footage(root, cache_dir=root / "cache", workers=1)
            self.assertEqual(first, second)

    def test_select_best_window_picks_sharp_smooth_middle_section(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            clip = root / "sample.mp4"
            clip.write_bytes(b"synthetic-video-payload")

            def fake_frame(_path: Path, timestamp: float) -> np.ndarray:
                h, w = 216, 384
                if timestamp < 3.2:
                    # Dark, flat, soft opening (0..3.2s)
                    return np.full((h, w, 3), 0.04, dtype=np.float32)
                if timestamp <= 7.8:
                    # Sharp, well-exposed, smoothly shifting pattern (3.2..7.8s)
                    shift = int((timestamp - 3.2) * 6)
                    yy, xx = np.indices((h, w))
                    checker = (((xx + shift) // 4 + (yy // 4)) % 2).astype(np.float32)
                    frame = 0.25 + 0.50 * checker
                    return np.repeat(frame[..., None], 3, axis=2)
                # Violent whip-pan / blown-out tail (>7.8s)
                val = 0.96 if int(timestamp * 10) % 2 == 0 else 0.02
                return np.full((h, w, 3), val, dtype=np.float32)

            with mock.patch("video_templates.core.footage_catalog._frame_from_video", side_effect=fake_frame):
                win = select_best_window(
                    clip,
                    target_duration=3.5,
                    step=1.0,
                    edge_margin=0.5,
                    cache_dir=root / "cache",
                    clip_duration=11.0,
                )

            self.assertGreaterEqual(win.start, 3.0)
            self.assertLessEqual(win.end, 8.2)
            self.assertAlmostEqual(win.duration, 3.5, places=1)
            self.assertGreater(win.score, 65.0)

            # Second call with same parameters must hit the window cache without extracting frames
            with mock.patch("video_templates.core.footage_catalog._frame_from_video") as mocked_extract:
                cached_win = select_best_window(
                    clip,
                    target_duration=3.5,
                    step=1.0,
                    edge_margin=0.5,
                    cache_dir=root / "cache",
                    clip_duration=11.0,
                )
                mocked_extract.assert_not_called()
            self.assertEqual(win, cached_win)

    def test_is_auto_window_shot_and_recipe_validation(self):
        self.assertTrue(is_auto_window_shot({"file": "a.mp4", "start": "auto", "duration": 6.0}))
        self.assertTrue(is_auto_window_shot({"file": "a.mp4", "auto_window": True, "duration": 5.0}))
        self.assertTrue(is_auto_window_shot({"file": "a.mp4", "caption": "Opening"}))
        self.assertFalse(is_auto_window_shot({"file": "a.mp4", "start": 1.5, "end": 6.5}))

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            footage = root / "footage"
            footage.mkdir()
            (footage / "a.mp4").write_bytes(b"clip")
            cfg = {
                "name": "Auto window test",
                "preset": "cinematic_landscape",
                "footage_dir": "footage",
                "output_file": "out.mp4",
                "_project_dir": root,
                "editorial": {
                    "target_duration_seconds": 12,
                    "hook": {"primary": "Testing automatic window selection."},
                    "payoff": "Every clip uses its sharpest stable section.",
                },
                "shots": [
                    {
                        "file": "a.mp4",
                        "start": "auto",
                        "duration": 6.0,
                        "caption": "ACT I",
                        "voiceover": "Testing automatic window selection in declarative recipes.",
                    }
                ],
            }
            report = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            self.assertTrue(report.valid, report.errors)
            plan = build_story_plan(cfg)
            self.assertEqual(len(plan.beats), 1)
            self.assertGreaterEqual(plan.beats[0].source_duration_seconds, 6.0)

    def test_catalog_skips_generated_dirs_and_exports_sheet(self):
        from video_templates.core.footage_catalog import export_catalog_sheet

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._write_checkerboard(root / "hero.jpg")
            (root / "output").mkdir()
            (root / "output" / "final.mp4").write_bytes(b"rendered")
            (root / "output" / ".staged.123.partial.mp4").write_bytes(b"bad")
            (root / "_tmp_work").mkdir()
            (root / "_tmp_work" / "seg_00.mp4").write_bytes(b"tmp")
            (root / "hero.preview.mp4").write_bytes(b"preview")

            items = catalog_footage(root, cache_dir=root / ".videofy_cache", workers=1)
            self.assertEqual([Path(i.path).name for i in items], ["hero.jpg"])

            sheet = export_catalog_sheet(items, root / "sheet.png", limit=4, root=root)
            self.assertIsNotNone(sheet)
            self.assertTrue(sheet.is_file())


if __name__ == "__main__":
    unittest.main()
