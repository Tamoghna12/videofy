import math
import struct
import subprocess
import wave
from pathlib import Path

from video_templates.core.audio import (
    _format_atempo_chain,
    _format_music_mood_eq,
    build_music_cues_from_shots,
    render_dynamic_music_timeline,
)


def _write_sine_wav(path: Path, freq_hz: float, duration_s: float = 3.0, sr: int = 48000) -> Path:
    n_samples = int(sr * duration_s)
    amp = int(0.25 * 32767)
    frames = bytearray()
    for n in range(n_samples):
        val = int(amp * math.sin(2.0 * math.pi * freq_hz * (n / sr)))
        frames.extend(struct.pack("<hh", val, val))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))
    return path


def test_format_atempo_and_mood_helpers():
    assert _format_atempo_chain(1.0) == ""
    assert _format_atempo_chain(1.12) == "atempo=1.1200"
    assert _format_atempo_chain(0.85) == "atempo=0.8500"
    assert "atempo=" in _format_atempo_chain(0.45)
    assert "treble=g=2.5" in _format_music_mood_eq("bright")
    assert "lowpass=f=6800" in _format_music_mood_eq("warm")
    assert "bass=g=2.5" in _format_music_mood_eq("driving")
    assert _format_music_mood_eq("unknown") == ""


def test_build_music_cues_from_shots_coalesces_and_splits(tmp_path):
    t1 = tmp_path / "track_a.wav"
    t2 = tmp_path / "track_b.wav"
    t1.write_bytes(b"RIFF")
    t2.write_bytes(b"RIFF")
    lookup = {"track_a.wav": t1, "track_b.wav": t2}

    rows = [
        {"start": 0.0, "duration": 4.0, "music": "track_a.wav", "music_speed": 1.08, "music_mood": "bright"},
        {"start": 4.0, "duration": 4.0},
        {"start": 8.0, "duration": 4.0, "music_speed": 0.94, "music_mood": "warm"},
        {"start": 12.0, "duration": 5.0, "music": "track_b.wav", "music_speed": 1.05, "music_mood": "driving"},
    ]
    cues = build_music_cues_from_shots(
        rows,
        default_music="track_a.wav",
        total_duration=17.0,
        resolve_fn=lambda name: lookup.get(str(name)),
    )

    assert len(cues) == 3
    assert cues[0]["start"] == 0.0
    assert cues[0]["end"] == 8.0
    assert abs(cues[0]["speed"] - 1.08) < 1e-4
    assert cues[0]["mood"] == "bright"

    assert cues[1]["path"] == t1
    assert cues[1]["start"] == 8.0
    assert cues[1]["end"] == 12.0
    assert abs(cues[1]["speed"] - 0.94) < 1e-4
    assert cues[1]["mood"] == "warm"

    assert cues[2]["path"] == t2
    assert cues[2]["start"] == 12.0
    assert cues[2]["end"] == 17.0
    assert cues[2]["mood"] == "driving"


def test_render_dynamic_music_timeline_continuous_and_exact_duration(tmp_path):
    t1 = _write_sine_wav(tmp_path / "c1.wav", freq_hz=330.0, duration_s=4.0)
    t2 = _write_sine_wav(tmp_path / "c2.wav", freq_hz=440.0, duration_s=4.0)
    out_wav = tmp_path / "dynamic_mix.wav"

    cues = [
        {"path": t1, "start": 0.0, "end": 4.0, "speed": 1.15, "volume": 1.0, "mood": "bright", "crossfade": 0.8},
        {"path": t1, "start": 4.0, "end": 8.0, "speed": 0.88, "volume": 0.95, "mood": "warm", "crossfade": 0.8},
        {"path": t2, "start": 8.0, "end": 12.0, "speed": 1.06, "volume": 1.0, "mood": "driving", "crossfade": 0.8},
    ]
    res = render_dynamic_music_timeline(cues, total_duration=12.0, output_path=out_wav)
    assert res == out_wav
    assert out_wav.is_file()

    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 48000
        dur_s = wf.getnframes() / float(wf.getframerate())
        assert abs(dur_s - 12.0) <= 0.05

    silence = subprocess.run(
        ["ffmpeg", "-i", str(out_wav), "-af", "silencedetect=noise=-40dB:d=0.25", "-f", "null", "-"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert "silence_start" not in silence.stderr
