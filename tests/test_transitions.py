import pathlib
import subprocess
import tempfile
import unittest

from video_templates.core.story_planner import build_story_plan
from video_templates.presets.cinematic_landscape import assemble_timeline_with_transitions


class TransitionTests(unittest.TestCase):
    def test_story_plan_with_transitions(self):
        cfg = {
            "recipe_version": 2,
            "max_duration": 60.0,
            "voiceover_speed": 1.0,
            "editorial": {
                "audience": {"primary": "Himalayan travelers", "awareness": "cold"},
                "content_pillar": "reflective_local_travel",
                "viewer_promise": "Journey to Kanchenjunga",
                "hook": {"primary": "Where Bengal dissolves"},
                "payoff": "Darjeeling asks only that you stand still",
                "viewer_value": {"type": "emotional_insight", "takeaway": "Wait for morning light"},
                "target_duration_seconds": 20.0,
            },
            "shots": [
                {"file": "clip1.mp4", "start": 0.0, "end": 5.0, "caption": "Scene 1"},
                {
                    "file": "clip2.mp4",
                    "start": 0.0,
                    "end": 6.0,
                    "caption": "Scene 2",
                    "transition": "fade",
                    "transition_duration": 0.5,
                },
                {"file": "clip3.mp4", "start": 0.0, "end": 4.0, "caption": "Scene 3"},
            ],
        }
        plan = build_story_plan(cfg)
        # Expected: 5.0 + (6.0 - 0.5) + 4.0 = 14.5
        self.assertAlmostEqual(plan.projected_duration_seconds, 14.5, places=2)
        self.assertEqual(len(plan.beats), 3)
        self.assertAlmostEqual(plan.beats[0].start_seconds, 0.0)
        self.assertAlmostEqual(plan.beats[1].start_seconds, 4.5)  # 5.0 - 0.5

    def test_assemble_timeline_with_transitions_synthetic(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        clips = []
        durs = [2.0, 2.0, 1.5]
        colors = ["red", "blue", "green"]
        for i, (col, dur) in enumerate(zip(colors, durs)):
            p = tmp / f"seg_{i:02d}.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", f"color=c={col}:s=320x240:d={dur}:r=24",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(p)
            ], check=True)
            clips.append(p)

        transitions = [
            None,
            {"type": "fade", "duration": 0.5},
            None,
        ]
        master = tmp / "raw_master.mp4"
        assemble_timeline_with_transitions(
            segments=clips,
            transitions=transitions,
            target_res="320x240",
            fps=24,
            raw_master=master,
            tmp_dir=tmp,
            accel="auto",
            preview=True,
        )
        self.assertTrue(master.is_file())
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(master)],
            capture_output=True,
            text=True,
            check=True,
        )
        dur = float(p.stdout.strip())
        expected = (2.0 + 2.0 - 0.5) + 1.5  # 5.0s
        self.assertAlmostEqual(dur, expected, delta=0.15)


if __name__ == "__main__":
    unittest.main()
