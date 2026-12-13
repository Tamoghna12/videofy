import tempfile
import unittest
from pathlib import Path
from unittest import mock

from video_templates.core.render_cache import (
    SegmentCache,
    VoiceoverCache,
    preview_encoder_args,
    segment_cache_key,
    voiceover_cache_key,
)
from video_templates.core.voiceover import synthesize_phrases_batch


class RenderCacheTests(unittest.TestCase):
    def test_unchanged_segment_is_reused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mp4"
            source.write_bytes(b"source")
            cache = SegmentCache(root / "cache")
            key = segment_cache_key("test", source, {"start": 0, "end": 1})
            calls = []

            def renderer(destination):
                calls.append(destination)
                destination.write_bytes(b"x" * 2048)

            first = root / "first.mp4"
            second = root / "second.mp4"
            cache.materialize(key, first, renderer)
            cache.materialize(key, second, renderer)

            self.assertEqual(len(calls), 1)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(cache.stats()["hits"], 1)
            self.assertEqual(cache.stats()["misses"], 1)

    def test_source_change_invalidates_key(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.mp4"
            source.write_bytes(b"one")
            first = segment_cache_key("test", source, {"start": 0})
            source.write_bytes(b"two-two")
            second = segment_cache_key("test", source, {"start": 0})
            self.assertNotEqual(first, second)

    def test_preview_encoder_prioritizes_speed(self):
        args = preview_encoder_args()
        self.assertIn("ultrafast", args)
        self.assertIn("30", args)

    def test_voiceover_cache_stores_and_restores_phrase_and_words(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache = VoiceoverCache(root / "cache")
            ref_audio = root / "ref.wav"
            ref_audio.write_bytes(b"RIFF" + b"\x00" * 2048)
            key = voiceover_cache_key("Hello world", ref_audio, speed=0.92, tts_backend="auto")

            dest_first = root / "out1.wav"
            self.assertIsNone(cache.get(key, dest_first))

            source_wav = root / "src.wav"
            source_wav.write_bytes(b"RIFF" + b"\x00" * 2048)
            expected_words = [
                {"word": "Hello", "start": 0.0, "end": 0.35},
                {"word": "world", "start": 0.36, "end": 0.72},
            ]
            cache.put(
                key,
                source_wav,
                {
                    "text": "Hello world",
                    "raw_text": "Hello world",
                    "duration": 0.75,
                    "words": expected_words,
                },
            )
            self.assertEqual(cache.stats()["misses"], 1)

            dest_second = root / "out2.wav"
            restored = cache.get(key, dest_second)
            self.assertIsNotNone(restored)
            self.assertEqual(restored["words"], expected_words)
            self.assertEqual(restored["duration"], 0.75)
            self.assertEqual(dest_second.read_bytes(), source_wav.read_bytes())
            self.assertEqual(cache.stats()["hits"], 1)

    def test_voiceover_cache_key_changes_with_text_or_speed(self):
        k1 = voiceover_cache_key("Phrase one", None, speed=0.92, tts_backend="auto")
        k2 = voiceover_cache_key("Phrase two", None, speed=0.92, tts_backend="auto")
        k3 = voiceover_cache_key("Phrase one", None, speed=1.05, tts_backend="auto")
        self.assertNotEqual(k1, k2)
        self.assertNotEqual(k1, k3)

    def test_synthesize_phrases_batch_skips_subprocess_when_cached(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache_dir = root / "cache"
            out_dir = root / "out"
            ref_audio = root / "ref.wav"
            ref_audio.write_bytes(b"RIFF" + b"\x02" * 2048)
            cache = VoiceoverCache(cache_dir)

            phrase_text = "Cached narration line"
            key = voiceover_cache_key(phrase_text, ref_audio, speed=0.92, tts_backend="auto")
            seed_wav = root / "seed.wav"
            seed_wav.write_bytes(b"RIFF" + b"\x01" * 2048)
            seed_words = [{"word": "Cached", "start": 0.0, "end": 0.4}]
            cache.put(
                key,
                seed_wav,
                {
                    "text": phrase_text,
                    "raw_text": phrase_text,
                    "duration": 1.1,
                    "words": seed_words,
                },
            )

            with mock.patch("video_templates.core.voiceover.subprocess.run") as mock_run:
                result = synthesize_phrases_batch(
                    phrases=[phrase_text],
                    output_dir=out_dir,
                    reference_audio=ref_audio,
                    speed=0.92,
                    tts_backend="auto",
                    cache_dir=cache_dir,
                    use_cache=True,
                )
                mock_run.assert_not_called()

            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["words"], seed_words)
            self.assertEqual(result[0]["duration"], 1.1)
            target_wav = out_dir / "phrase_0.wav"
            self.assertTrue(target_wav.exists())
            self.assertEqual(target_wav.read_bytes(), seed_wav.read_bytes())

    def test_inspect_prune_cache_and_sweep_stale_partials(self):
        import os
        import time
        from video_templates.core.render_cache import inspect_cache, prune_cache, sweep_stale_partials

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache_dir = root / "cache"
            seg_dir = cache_dir / "segments" / "aa"
            seg_dir.mkdir(parents=True)
            f_old = seg_dir / "old.mp4"
            f_new = seg_dir / "new.mp4"
            f_partial = seg_dir / ".old.123.partial.mp4"
            f_old.write_bytes(b"a" * 2048)
            f_new.write_bytes(b"b" * 2048)
            f_partial.write_bytes(b"c" * 512)
            past = time.time() - 3600
            os.utime(f_old, (past, past))

            info = inspect_cache(cache_dir)
            self.assertEqual(info["total_files"], 3)
            self.assertEqual(info["partial_files"], 1)

            pruned = prune_cache(cache_dir, max_gb=0.0, remove_partials=True)
            self.assertEqual(pruned["remaining_files"], 0)
            self.assertEqual(pruned["removed_files"], 3)

            out_dir = root / "output"
            out_dir.mkdir()
            (out_dir / "keep.mp4").write_bytes(b"final")
            orphan_file = out_dir / ".keep.abc.partial.mp4"
            orphan_dir = out_dir / "_tmp_.keep.abc.partial"
            orphan_file.write_bytes(b"orphan")
            orphan_dir.mkdir()
            (orphan_dir / "seg.mp4").write_bytes(b"seg")

            swept = sweep_stale_partials(out_dir, max_age_hours=0.0)
            self.assertEqual(swept["removed_files"], 1)
            self.assertEqual(swept["removed_dirs"], 1)
            self.assertTrue((out_dir / "keep.mp4").is_file())
            self.assertFalse(orphan_file.exists())
            self.assertFalse(orphan_dir.exists())


if __name__ == "__main__":
    unittest.main()
