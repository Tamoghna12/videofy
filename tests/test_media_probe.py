import json
import subprocess
import unittest
from unittest.mock import patch

from video_templates.core.conformer import probe_clip_dimensions, probe_clip_duration
from video_templates.mcp_bridge import probe_clip_metadata, validate_deliverable


class MediaProbeTests(unittest.TestCase):
    @patch("video_templates.core.conformer.subprocess.check_output")
    def test_dimensions_are_returned(self, check_output):
        check_output.return_value = json.dumps({"streams": [{"width": 3840, "height": 2160}]}).encode()
        self.assertEqual(probe_clip_dimensions("clip.mp4"), (3840, 2160))

    @patch("video_templates.core.conformer.subprocess.check_output")
    def test_invalid_dimensions_raise(self, check_output):
        check_output.return_value = b'{"streams": [{}]}'
        with self.assertRaises(RuntimeError):
            probe_clip_dimensions("clip.mp4")

    @patch("video_templates.core.conformer.subprocess.check_output")
    def test_probe_duration_rejects_failure(self, check_output):
        check_output.side_effect = subprocess.CalledProcessError(1, ["ffprobe"])
        with self.assertRaises(RuntimeError):
            probe_clip_duration("clip.mp4")

    @patch("video_templates.mcp_bridge.subprocess.check_output")
    @patch("video_templates.mcp_bridge.Path.is_file", return_value=True)
    @patch("video_templates.mcp_bridge.Path.stat")
    def test_fractional_fps_is_parsed_without_eval(self, stat, is_file, check_output):
        stat.return_value.st_size = 100
        check_output.return_value = json.dumps({
            "format": {"duration": "10", "size": "100", "bit_rate": "1000"},
            "streams": [{
                "codec_type": "video", "codec_name": "av1", "width": 1920, "height": 1080,
                "r_frame_rate": "30000/1001",
            }],
        }).encode()
        result = probe_clip_metadata("clip.mp4")
        self.assertTrue(result["success"])
        self.assertAlmostEqual(result["fps"], 29.970, places=3)

    @patch("video_templates.mcp_bridge.probe_clip_metadata")
    def test_deliverable_validation_contract(self, probe):
        probe.return_value = {
            "success": True,
            "duration": 10.0,
            "width": 1920,
            "height": 1080,
            "fps": 24.0,
            "size_bytes": 1_048_576,
        }
        result = validate_deliverable("clip.mp4", "16:9")
        self.assertTrue(result["valid"])
        self.assertEqual(result["size_mb"], 1.0)

    @patch("video_templates.mcp_bridge.probe_clip_metadata")
    def test_deliverable_rejects_wrong_resolution(self, probe):
        probe.return_value = {
            "success": True, "duration": 10, "width": 640, "height": 360,
            "fps": 24, "size_bytes": 100,
        }
        self.assertFalse(validate_deliverable("clip.mp4", "9:16")["valid"])

    @patch("video_templates.mcp_bridge.probe_clip_metadata")
    def test_deliverable_accepts_declared_preview_resolution(self, probe):
        probe.return_value = {
            "success": True, "duration": 10, "width": 540, "height": 960,
            "fps": 18, "size_bytes": 100,
        }
        result = validate_deliverable(
            "preview.mp4",
            "9:16",
            expected_resolution=(540, 960),
        )
        self.assertTrue(result["valid"])


if __name__ == "__main__":
    unittest.main()
