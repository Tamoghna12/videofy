"""Unit tests for Whisper word alignment and acoustic voice onset detection."""

import numpy as np
import scipy.io.wavfile as wavfile
from video_templates.core.voiceover import align_tokens_to_whisper, detect_voice_onset


def test_align_tokens_exact_match():
    tokens = ["December", "twenty", "second"]
    whisper_words = [
        {"word": "December", "start": 0.35, "end": 0.85},
        {"word": "twenty", "start": 0.85, "end": 1.25},
        {"word": "second", "start": 1.25, "end": 1.70},
    ]
    res = align_tokens_to_whisper(tokens, whisper_words, dur=2.0)
    assert len(res) == 3
    assert res[0]["word"] == "December"
    assert res[0]["start"] == 0.35
    assert res[0]["end"] == 0.85
    assert res[1]["word"] == "twenty"
    assert res[2]["word"] == "second"
    assert res[2]["end"] == 1.70


def test_align_tokens_split_compound_word():
    tokens = ["December", "twenty-second.", "Heading", "across"]
    whisper_words = [
        {"word": "December", "start": 0.00, "end": 0.78},
        {"word": "twenty", "start": 0.78, "end": 1.24},
        {"word": "-second.", "start": 1.24, "end": 1.72},
        {"word": "Heading", "start": 2.06, "end": 2.28},
        {"word": "across", "start": 2.28, "end": 2.62},
    ]
    res = align_tokens_to_whisper(tokens, whisper_words, dur=3.0)
    assert len(res) == 4
    assert res[0]["word"] == "December"
    assert res[1]["word"] == "twenty-second."
    assert res[1]["start"] == 0.78
    assert res[1]["end"] == 1.72  # spans across both split tokens
    assert res[2]["word"] == "Heading"
    assert res[2]["start"] == 2.06
    assert res[3]["word"] == "across"
    assert res[3]["start"] == 2.28


def test_align_tokens_whisper_repetition_and_glitches():
    tokens = ["towards", "the", "foothills."]
    whisper_words = [
        {"word": "towards", "start": 3.50, "end": 4.62},
        {"word": "towards", "start": 4.62, "end": 4.80},  # hallucinated repetition
        {"word": "the", "start": 4.80, "end": 4.80},      # zero-duration glitch
        {"word": "foothills.", "start": 4.80, "end": 5.42},
    ]
    res = align_tokens_to_whisper(tokens, whisper_words, dur=6.0)
    assert len(res) == 3
    assert res[0]["word"] == "towards"
    assert res[1]["word"] == "the"
    assert res[2]["word"] == "foothills."
    # Guarantee strictly non-decreasing timestamps
    for i in range(len(res) - 1):
        assert res[i]["start"] <= res[i + 1]["start"]
        assert res[i]["end"] > res[i]["start"]


def test_detect_voice_onset(tmp_path):
    wav_path = tmp_path / "test_onset.wav"
    sr = 24000
    # 0.4 seconds of silence followed by 0.5 seconds of a 440Hz sine tone
    silence = np.zeros(int(sr * 0.4), dtype=np.int16)
    t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False)
    tone = (np.sin(2 * np.pi * 440 * t) * 20000).astype(np.int16)
    audio = np.concatenate([silence, tone])
    wavfile.write(str(wav_path), sr, audio)

    onset = detect_voice_onset(wav_path)
    assert 0.38 <= onset <= 0.42

    # Clamping test in align_tokens_to_whisper
    tokens = ["Hello", "world"]
    whisper_words = [
        {"word": "Hello", "start": 0.00, "end": 0.90},
        {"word": "world", "start": 0.90, "end": 1.40},
    ]
    res = align_tokens_to_whisper(tokens, whisper_words, dur=2.0, wav_path=wav_path)
    assert len(res) == 2
    assert res[0]["start"] >= 0.38  # Clamped to voice onset

