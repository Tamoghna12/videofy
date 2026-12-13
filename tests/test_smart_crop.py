import unittest
from unittest.mock import patch

from video_templates.core.smart_crop import calculate_smart_crop


class SmartCropFallbackTests(unittest.TestCase):
    def test_missing_opencv_falls_back_to_center(self):
        with patch("video_templates.core.smart_crop.cv2", None):
            self.assertEqual(
                calculate_smart_crop("clip.mp4", 0, 3, 1920, 1080, 1080, 1920),
                (0.5, 0.5),
            )


if __name__ == "__main__":
    unittest.main()
