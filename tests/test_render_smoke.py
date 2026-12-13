import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

import render_template
from video_templates.mcp_bridge import validate_deliverable


@pytest.mark.render
@unittest.skipUnless(os.environ.get("VIDEOFY_RUN_RENDER_TESTS") == "1", "render smoke tests are opt-in")
class SyntheticRenderSmokeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
    def test_fast_cuts_produces_valid_portrait_video(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            footage = root / "footage"
            footage.mkdir()
            source = footage / "clip_1.mp4"
            subprocess.run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "3.2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
            ], check=True, timeout=60)
            shutil.copy2(source, footage / "clip_2.mp4")
            shutil.copy2(source, footage / "clip_3.mp4")
            output = root / "output.mp4"
            command = [
                sys.executable, str(Path(render_template.__file__).resolve()),
                "--preset", "fast_cuts_short", "--footage", str(footage), "--output", str(output),
                "--duration", "6", "--accel", "cpu", "--music", "none", "--sfx", "none",
            ]
            completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=180)
            self.assertEqual(completed.returncode, 0, (completed.stdout or "") + (completed.stderr or ""))
            self.assertTrue(output.is_file())
            self.assertTrue(validate_deliverable(output, "9:16")["valid"])


if __name__ == "__main__":
    unittest.main()
