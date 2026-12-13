import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from video_templates.core.downloads import DownloadError, secure_download
from video_templates.core.speech_enhancer import VoiceStudioTTSClient


class DownloadSecurityTests(unittest.TestCase):
    def test_plain_http_is_rejected_before_network_access(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(DownloadError):
                secure_download("http://example.com/file", Path(temp) / "file")

    def test_non_allowlisted_host_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(DownloadError):
                secure_download(
                    "https://example.com/file",
                    Path(temp) / "file",
                    allowed_hosts={"upload.wikimedia.org"},
                )

    def test_voice_service_rejects_non_http_and_remote_plain_http(self):
        with self.assertRaises(ValueError):
            VoiceStudioTTSClient(api_url="file:///tmp/socket")
        with self.assertRaises(ValueError):
            VoiceStudioTTSClient(api_url="http://example.com/v1")
        self.assertEqual(VoiceStudioTTSClient(api_url="http://127.0.0.1:3900/v1").model, "tts-1")

    @patch("video_templates.core.downloads.urllib.request.urlopen")
    def test_download_is_atomic_and_checksum_verified(self, urlopen):
        payload = b"trusted media bytes"

        class Response(io.BytesIO):
            headers = {"Content-Length": str(len(payload))}

            def geturl(self):
                return "https://upload.wikimedia.org/file.ogg"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        urlopen.return_value = Response(payload)
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "file.ogg"
            result = secure_download(
                "https://upload.wikimedia.org/file.ogg",
                target,
                expected_sha256=hashlib.sha256(payload).hexdigest(),
                allowed_hosts={"upload.wikimedia.org"},
            )
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(result["bytes"], len(payload))
            self.assertFalse(list(Path(temp).glob("*.part")))

    @patch("video_templates.core.downloads.urllib.request.urlopen")
    def test_oversized_declared_download_is_rejected(self, urlopen):
        class Response(io.BytesIO):
            headers = {"Content-Length": "500"}

            def geturl(self):
                return "https://upload.wikimedia.org/file.ogg"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        urlopen.return_value = Response(b"x")
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(DownloadError):
                secure_download(
                    "https://upload.wikimedia.org/file.ogg",
                    Path(temp) / "file.ogg",
                    allowed_hosts={"upload.wikimedia.org"},
                    max_bytes=100,
                )


if __name__ == "__main__":
    unittest.main()
