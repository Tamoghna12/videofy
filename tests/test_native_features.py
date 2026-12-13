import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import render_template
from video_templates.core.conformer import (
    build_speed_filter,
    conform_clip,
    normalize_speed_ramp,
    resolve_shot_speed,
)
from video_templates.core.platform_export import (
    default_platform_output_path,
    export_for_platform,
    normalize_platform_export_config,
    resolve_platform_profile,
    run_platform_exports,
)
from video_templates.core.project_validation import validate_recipe
from video_templates.core.scene_split import (
    _build_scenes_from_cuts,
    detect_scenes,
    expand_shots_with_scenes,
    normalize_scene_split_config,
)
from video_templates.core.silence_trim import (
    compute_active_intervals,
    normalize_silence_trim_config,
    trim_clip_silence,
)
from video_templates.core.story_planner import build_story_plan


class SpeedRampTests(unittest.TestCase):
    def test_constant_speed_and_2pt_ramp_math(self):
        const_desc = normalize_speed_ramp(2.0, None)
        self.assertEqual(const_desc["mode"], "constant")
        self.assertAlmostEqual(const_desc["effective_speed"], 2.0)
        prefix, out_dur, _ = build_speed_filter(6.0, speed=2.0)
        self.assertIn("setpts=(PTS-STARTPTS)/2.000000,", prefix)
        self.assertAlmostEqual(out_dur, 3.0)

        ramp_desc = normalize_speed_ramp(1.0, {"start_speed": 2.0, "end_speed": 1.0, "curve": "ease_out"})
        self.assertEqual(ramp_desc["mode"], "ramp_2pt")
        # Harmonic mean of 2.0 and 1.0 is 2 / (0.5 + 1.0) = 1.3333
        self.assertAlmostEqual(ramp_desc["effective_speed"], 1.3333, places=3)
        r_prefix, r_dur, _ = build_speed_filter(4.0, speed_ramp="fast_in")
        self.assertIn("setpts='((T-STARTT)*(", r_prefix)
        self.assertLess(r_dur, 4.0)

    def test_3pt_hero_slowmo_and_fast_in_out_presets(self):
        hero = normalize_speed_ramp(1.0, "hero_slowmo")
        self.assertEqual(hero["mode"], "ramp_3pt")
        self.assertAlmostEqual(hero["mid_speed"], 0.5)
        prefix, out_dur, _ = build_speed_filter(4.0, speed_ramp="hero_slowmo")
        self.assertIn("if(lte(T-STARTT,", prefix)
        self.assertGreater(out_dur, 4.0)

        shot = {"file": "a.mp4", "start": 0.0, "end": 6.0, "speed_ramp": "fast_in_out"}
        base_s, ramp_spec, eff_s = resolve_shot_speed(shot)
        self.assertAlmostEqual(base_s, 2.4)
        self.assertIsNotNone(ramp_spec)
        self.assertGreater(eff_s, 1.2)

    def test_invalid_speed_ramp_raises(self):
        with self.assertRaises(ValueError):
            normalize_speed_ramp(10.0)
        with self.assertRaises(ValueError):
            normalize_speed_ramp(1.0, "unknown_preset")
        with self.assertRaises(ValueError):
            normalize_speed_ramp(1.0, {"start_speed": 0.05, "end_speed": 1.0})
        with self.assertRaises(ValueError):
            normalize_speed_ramp(True)


class SilenceTrimTests(unittest.TestCase):
    def test_normalize_silence_trim_config(self):
        self.assertIsNone(normalize_silence_trim_config(False))
        cfg = normalize_silence_trim_config(True)
        self.assertEqual(cfg["mode"], "edges")
        self.assertEqual(cfg["threshold_db"], -35.0)

        custom = normalize_silence_trim_config(
            {"threshold_db": -40, "min_silence_duration": 0.5, "padding": 0.2, "mode": "active_window"}
        )
        self.assertEqual(custom["threshold_db"], -40.0)
        self.assertEqual(custom["mode"], "active_window")

        with self.assertRaises(ValueError):
            normalize_silence_trim_config({"threshold_db": 5})
        with self.assertRaises(ValueError):
            normalize_silence_trim_config({"mode": "invalid"})

    def test_compute_active_intervals_and_trim_edges(self):
        active = compute_active_intervals(
            0.0,
            10.0,
            [(0.0, 1.5), (4.0, 5.0), (8.2, 10.0)],
            padding=0.1,
        )
        self.assertEqual(active, [(1.4, 4.1), (4.9, 8.3)])

        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / "clip.mp4"
            clip.write_bytes(b"synthetic-video-placeholder")
            with patch(
                "video_templates.core.silence_trim.detect_silence_intervals",
                return_value=[(0.0, 1.2), (6.5, 8.0)],
            ):
                res = trim_clip_silence(
                    clip,
                    start=0.0,
                    end=8.0,
                    silence_trim={"padding": 0.1, "mode": "edges"},
                    cache_dir=Path(temp) / "cache",
                )
                self.assertAlmostEqual(res["start"], 1.1)
                self.assertAlmostEqual(res["end"], 6.6)
                self.assertAlmostEqual(res["trimmed_seconds"], 2.5)


class SceneSplitTests(unittest.TestCase):
    def test_build_scenes_merges_short_segments_and_caps_count(self):
        scenes = _build_scenes_from_cuts(
            0.0,
            12.0,
            [0.4, 4.0, 8.5],
            min_scene_duration=1.2,
            max_scenes=2,
        )
        self.assertEqual(len(scenes), 2)
        self.assertAlmostEqual(scenes[0]["start"], 0.0)
        self.assertAlmostEqual(scenes[0]["end"], 4.0)
        self.assertAlmostEqual(scenes[1]["start"], 4.0)
        self.assertAlmostEqual(scenes[1]["end"], 12.0)

    def test_expand_shots_splits_multi_scene_shot_and_distributes_narration(self):
        with tempfile.TemporaryDirectory() as temp:
            footage = Path(temp) / "footage"
            footage.mkdir()
            clip = footage / "walk.mp4"
            clip.write_bytes(b"video")

            shots = [
                {
                    "file": "walk.mp4",
                    "start": 0.0,
                    "end": 9.0,
                    "caption": "ACT II // MARKET",
                    "scene_split": {"threshold": 0.3, "number_captions": True},
                    "voiceover": "First sentence on the cobbles. Second sentence by the gate.",
                }
            ]
            fake_scenes = [
                {"index": 0, "start": 0.0, "end": 4.2, "duration": 4.2},
                {"index": 1, "start": 4.2, "end": 9.0, "duration": 4.8},
            ]
            with patch("video_templates.core.scene_split.detect_scenes", return_value=fake_scenes):
                expanded = expand_shots_with_scenes(shots, footage)
                self.assertEqual(len(expanded), 2)
                self.assertEqual(expanded[0]["caption"], "ACT II // MARKET (1/2)")
                self.assertEqual(expanded[1]["caption"], "ACT II // MARKET (2/2)")
                self.assertEqual(expanded[0]["voiceover"], "First sentence on the cobbles.")
                self.assertEqual(expanded[1]["voiceover"], "Second sentence by the gate.")


class PlatformExportTests(unittest.TestCase):
    def test_platform_profiles_and_normalization(self):
        yt = resolve_platform_profile("youtube")
        self.assertEqual(yt["aspect"], "16:9")
        self.assertEqual(yt["target_lufs"], -16.0)

        reels = resolve_platform_profile("reels")
        self.assertEqual(reels["platform"], "instagram_reels")
        self.assertEqual(reels["aspect"], "9:16")
        self.assertEqual(reels["target_lufs"], -14.0)

        jobs = normalize_platform_export_config(
            {
                "platforms": ["youtube", "tiktok", {"platform": "instagram_feed", "reframe": "pad_blur"}],
                "output_dir": "exports",
            }
        )
        self.assertEqual([j["platform"] for j in jobs], ["youtube", "tiktok", "instagram_feed"])
        self.assertEqual(jobs[0]["output_dir"], "exports")

        out_path = default_platform_output_path(Path("edit/story.mp4"), "tiktok", preview=True)
        self.assertEqual(out_path, Path("edit/story.tiktok.preview.mp4"))

        with self.assertRaises(ValueError):
            normalize_platform_export_config(["unknown_platform"])


class RecipeValidationAndPlannerIntegrationTests(unittest.TestCase):
    def test_v2_recipe_validates_and_plans_new_features(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            footage = root / "footage"
            footage.mkdir()
            (footage / "a.mp4").write_bytes(b"video")
            cfg = {
                "recipe_version": 2,
                "name": "Feature integration test",
                "preset": "cinematic_landscape",
                "aspect": "16:9",
                "footage_dir": "footage",
                "output_file": "edit/out.mp4",
                "_project_dir": root,
                "silence_trim": True,
                "scene_split": {"threshold": 0.32, "min_scene_duration": 1.5},
                "platform_export": ["youtube", "instagram_reels", "tiktok"],
                "music": "track.mp3",
                "music_rights": {
                    "asset": "track.mp3",
                    "license_type": "cc0",
                    "commercial_use": True,
                    "evidence": "test",
                },
                "editorial": {
                    "audience": {"primary": "Test audience", "awareness": "cold"},
                    "content_pillar": "reflective_local_travel",
                    "viewer_promise": "Test promise",
                    "hook": {
                        "primary": "Walking through quiet winter streets.",
                        "alternatives": ["Alt hook 1", "Alt hook 2"],
                    },
                    "payoff": "Silence reveals the architecture.",
                    "viewer_value": {"type": "emotional_insight", "takeaway": "Slow down."},
                    "target_duration_seconds": 15,
                },
                "shots": [
                    {
                        "file": "a.mp4",
                        "start": 0.0,
                        "end": 8.0,
                        "speed_ramp": {"start_speed": 2.0, "end_speed": 1.0, "curve": "ease_out"},
                        "silence_trim": {"threshold_db": -35, "min_silence_duration": 0.3},
                        "scene_split": {"threshold": 0.3, "mode": "best"},
                        "caption": "ACT I",
                        "voiceover": "Walking through quiet winter streets.",
                    },
                    {
                        "file": "a.mp4",
                        "start": 0.0,
                        "end": 12.0,
                        "speed": 2.0,
                        "caption": "ACT II",
                        "voiceover": "Silence reveals the architecture.",
                    },
                ],
            }
            report = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            self.assertTrue(report.valid, report.errors)

            plan = build_story_plan(cfg)
            self.assertEqual(len(plan.beats), 2)
            # Shot 1: 8.0s ramped (eff_speed=1.3333) -> 6.0s source_duration
            self.assertAlmostEqual(plan.beats[0].source_duration_seconds, 6.0, places=1)
            # Shot 2: 12.0s @ speed=2.0 -> 6.0s source_duration
            self.assertAlmostEqual(plan.beats[1].source_duration_seconds, 6.0, places=1)

    def test_validation_catches_invalid_feature_configs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            footage = root / "footage"
            footage.mkdir()
            (footage / "a.mp4").write_bytes(b"video")
            cfg = {
                "preset": "cinematic_landscape",
                "footage_dir": "footage",
                "output_file": "edit/out.mp4",
                "_project_dir": root,
                "platform_export": ["nonexistent_network"],
                "shots": [
                    {
                        "file": "a.mp4",
                        "start": 0.0,
                        "end": 4.0,
                        "speed_ramp": "invalid_curve",
                        "silence_trim": {"threshold_db": 20},
                        "scene_split": {"threshold": 2.5},
                    }
                ],
            }
            report = validate_recipe(cfg, render_template.PRESETS, render_template.resolve_project_path)
            codes = {issue.code for issue in report.errors}
            self.assertTrue(
                {
                    "invalid_shot_speed_ramp",
                    "invalid_silence_trim",
                    "invalid_scene_split",
                    "invalid_platform_export",
                }.issubset(codes)
            )


@unittest.skipUnless(os.environ.get("VIDEOFY_RUN_RENDER_TESTS") == "1", "render smoke tests are opt-in")
class NativeFeaturesRenderSmokeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
    def test_speed_ramp_silence_trim_scene_split_and_platform_export_e2e(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src_clip = root / "source.mp4"
            # Generate 4.0s clip with 0.8s leading silence, 2.4s tone, 0.8s trailing silence
            # and a distinct visual color change at t=2.0s for scene detection
            subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=navy:s=640x360:r=24:d=2.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=crimson:s=640x360:r=24:d=2.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "aevalsrc='if(between(t,0.8,3.2),0.4*sin(2*PI*440*t),0)':s=48000:d=4.0",
                    "-filter_complex",
                    "[0:v][1:v]concat=n=2:v=1:a=0[vout]",
                    "-map",
                    "[vout]",
                    "-map",
                    "2:a",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(src_clip),
                ],
                check=True,
                timeout=60,
            )

            # 1. Test silence_trim on real audio stream
            trimmed = trim_clip_silence(
                src_clip,
                start=0.0,
                end=4.0,
                silence_trim={"threshold_db": -30, "min_silence_duration": 0.3, "padding": 0.05},
            )
            self.assertGreater(trimmed["start"], 0.4)
            self.assertLess(trimmed["end"], 3.6)

            # 2. Test scene_split on real visual cut at t=2.0s
            scenes = detect_scenes(src_clip, start=0.0, end=4.0, threshold=0.20, min_scene_duration=1.0)
            self.assertEqual(len(scenes), 2)

            # 3. Test conform_clip with speed_ramp
            ramped_out = root / "ramped.mp4"
            conform_clip(
                src_clip,
                start=0.0,
                end=4.0,
                out_path=ramped_out,
                target_res="960x540",
                fps=18,
                accel="cpu",
                preview=True,
                speed_ramp="fast_in",
            )
            self.assertTrue(ramped_out.is_file())

            # 4. Test platform_export from 16:9 preview master to tiktok (9:16) and square (1:1)
            exports = run_platform_exports(
                ramped_out,
                ["tiktok", {"platform": "square", "reframe": "pad_blur"}],
                base_dir=root,
                accel="cpu",
                preview=True,
            )
            self.assertEqual(len(exports), 2)
            self.assertTrue(Path(exports[0]["output_file"]).is_file())
            self.assertEqual(exports[0]["resolution"], "540x960")
            self.assertTrue(Path(exports[1]["output_file"]).is_file())
            self.assertEqual(exports[1]["resolution"], "540x540")


if __name__ == "__main__":
    unittest.main()

