from pathlib import Path

import numpy as np
from scipy.io import wavfile

from video_templates.core.voiceover import build_timeline_voiceover


def test_curated_narration_keeps_short_scene_gaps_and_final_words(tmp_path):
    phrases = []
    for index in range(3):
        wave = tmp_path / f"phrase_{index}.wav"
        wavfile.write(wave, 24000, np.full(24000, 1000, dtype=np.int16))
        phrases.append({"duration": 1.0, "wav_file": str(wave), "words": [], "text": "Final words"})
    starts = [0.1, 1.4, 2.7]
    result = build_timeline_voiceover(phrases, starts, 3.9, tmp_path)
    assert [p["timeline_start"] for p in phrases] == starts
    assert phrases[-1]["timeline_end"] < 3.9
    _, audio = wavfile.read(result["audio_file"])
    assert audio[int(3.6 * 24000)] != 0
    assert "0:00:02.70" in Path(result["subtitles_ass"]).read_text(encoding="utf-8")


def test_automatic_narration_retains_breath_gap(tmp_path):
    wave = tmp_path / "phrase.wav"
    wavfile.write(wave, 24000, np.zeros(24000, dtype=np.int16))
    phrases = [dict(duration=1.0, wav_file=str(wave), words=[], text="Test") for _ in range(2)]
    build_timeline_voiceover(phrases, None, 6.0, tmp_path)
    assert phrases[0]["timeline_start"] == 1.5
    assert phrases[1]["timeline_start"] == 3.35
