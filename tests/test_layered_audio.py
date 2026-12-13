"""Unit tests for layered audio filter generation and continuous ambience mixing."""

from video_templates.core.audio import build_layered_audio_filter, interval_envelope


def test_interval_envelope_basic():
    duck = [(2.0, 5.0), (10.0, 15.0)]
    expr = interval_envelope(duck, outside=1.0, inside=0.5, ramp_in=0.5, ramp_out=0.5, total_duration=20.0)
    assert "between(t,2.00,5.00)" in expr
    assert "between(t,10.00,15.00)" in expr
    assert "0.500" in expr
    assert "1.000" in expr


def test_build_layered_audio_filter_contains_continuous_sfx_and_aloop():
    T = 60.0
    duck = [(5.0, 10.0), (25.0, 30.0)]
    silent_camera_gaps = [(10.0, 20.0)]

    flt = build_layered_audio_filter(
        total_duration=T,
        music_idx=1,
        music_volume=0.45,
        music_duck_ratio=0.55,
        native_idx=2,
        native_volume=1.0,
        native_duck_ratio=0.60,
        sfx_idx=3,
        sfx_volume=0.18,
        sfx_gate_intervals=silent_camera_gaps,
        vox_idx=4,
        ducking_intervals=duck,
        target_lufs=-16,
    )

    # 1. Background music must have aloop to guarantee continuous playback without running out
    assert "[1:a]aloop=loop=-1:size=2e+09" in flt

    # 2. Ambient soundbed (sfx) must maintain a continuous baseline acoustic floor (never 0.000)
    assert "[3:a]aloop=loop=-1:size=2e+09" in flt
    # Check that sfx floor is 55% of 0.18 (0.099)
    assert "0.099" in flt
    assert "0.180" in flt

    # 3. Location sound (native audio) is mixed
    assert "[nat]" in flt

    # 4. Voiceover is mixed
    assert "[vox]" in flt

    # 5. Output mastered to target LUFS
    assert "loudnorm=I=-16" in flt
    assert "[aout]" in flt


def test_build_layered_audio_filter_without_native_or_sfx():
    flt = build_layered_audio_filter(
        total_duration=30.0,
        music_idx=1,
        music_volume=0.50,
        target_lufs=-14,
    )
    assert "[1:a]aloop=loop=-1" in flt
    assert "loudnorm=I=-14" in flt
    assert "[aout]" in flt


def test_audio_filters_conform_sample_rate_and_pts():
    """Every looped/mixed branch and loudnorm output must conform to 48 kHz + PTS-STARTPTS."""
    from video_templates.core.audio import _AUDIO_CONFORM, build_audio_filter

    layered = build_layered_audio_filter(
        total_duration=40.0,
        music_idx=1,
        native_idx=2,
        sfx_idx=3,
        vox_idx=4,
    )
    assert layered.count(_AUDIO_CONFORM) >= 4
    assert "loudnorm=I=-16:LRA=11:TP=-1.5,aresample=48000" in layered

    simple = build_audio_filter(total_duration=25.0, has_sfx=True)
    assert _AUDIO_CONFORM in simple
    assert "loudnorm=I=-16:LRA=9:TP=-1.5,aresample=48000" in simple

