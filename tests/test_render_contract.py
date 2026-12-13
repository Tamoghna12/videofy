import tempfile
import unittest
from pathlib import Path

from render_template import preview_output_path, run_render_transaction, verify_render_result


class RenderContractTests(unittest.TestCase):
    def test_preview_output_does_not_replace_final(self):
        final = Path("edit/final.mp4")
        self.assertEqual(preview_output_path(final), Path("edit/final.preview.mp4"))

    def test_missing_output_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(RuntimeError):
                verify_render_result({}, Path(temp) / "missing.mp4")

    def test_failed_qc_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output.mp4"
            output.write_bytes(b"video")
            with self.assertRaises(RuntimeError):
                verify_render_result({"qc_validation": {"valid": False, "reason": "bad"}}, output)

    def test_nonempty_valid_output_passes(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "output.mp4"
            output.write_bytes(b"video")
            result = {"qc_validation": {"valid": True}}
            self.assertIs(verify_render_result(result, output), result)

    def test_render_is_published_atomically_after_qc(self):
        with tempfile.TemporaryDirectory() as temp:
            final_output = Path(temp) / "final.mp4"

            def renderer(**kwargs):
                staging = Path(kwargs["output_file"])
                self.assertNotEqual(staging, final_output)
                staging.write_bytes(b"new-video")
                return {"output_file": str(staging), "qc_validation": {"valid": True}}

            result = run_render_transaction(renderer, {"output_file": final_output}, final_output)
            self.assertEqual(final_output.read_bytes(), b"new-video")
            self.assertEqual(result["output_file"], str(final_output))

    def test_failed_render_does_not_replace_existing_output(self):
        with tempfile.TemporaryDirectory() as temp:
            final_output = Path(temp) / "final.mp4"
            final_output.write_bytes(b"previous-video")

            def renderer(**kwargs):
                Path(kwargs["output_file"]).write_bytes(b"invalid-video")
                return {"qc_validation": {"valid": False, "reason": "bad"}}

            with self.assertRaises(RuntimeError):
                run_render_transaction(renderer, {"output_file": final_output}, final_output)
            self.assertEqual(final_output.read_bytes(), b"previous-video")


if __name__ == "__main__":
    unittest.main()
