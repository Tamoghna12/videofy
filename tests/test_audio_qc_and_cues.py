"""Unit tests for audio_qc, sfx_cues, openverse_audio, and updated layered mixing."""

import io
import json
import wave
from pathlib import Path

import numpy as np

from video_templates.core.audio import build_layered_audio_filter
from video_templates.core.audio_qc import (
    analyze_audio_track,
    audit_media_audio,
    critique_audio_mix,
)
from video_templates.core.openverse_audio import (
    fetch_verified_openverse_audio,
    rank_openverse_candidates,
    search_openverse_audio,
)
from video_templates.core.sfx_cues import (
    analyze_sfx_clip,
    build_automatic_shot_cues,
    compute_cue_start_time,
    render_sfx_cue_track,
)


def _write_stereo_wav(path: Path, left: np.ndarray, right: np.ndarray, sr: int = 48000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    stereo = np.column_stack((np.clip(left, -1.0, 1.0), np.clip(right, -1.0, 1.0)))
    pcm = (stereo * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def test_audio_qc_flags_mud_phase_and_mid_silence(tmp_path):
    sr = 48000
    t = np.linspace(0, 6.0, int(sr * 6.0), endpoint=False)

    # 1. Sub-bass mud track (45 Hz sine) + mid-program silence gap (1.5s..3.0s)
    mud = 0.45 * np.sin(2 * np.pi * 45.0 * t)
    mud[int(sr * 1.5) : int(sr * 3.0)] = 0.0
    mud_wav = _write_stereo_wav(tmp_path / "mud_gap.wav", mud, mud, sr=sr)

    report = audit_media_audio(
        mud_wav,
        output_png=tmp_path / "qc_mud.png",
        visual_cuts=[1.5, 3.0],
        target_lufs=-16.0,
    )
    codes = {issue["code"] for issue in report["issues"]}
    assert "sub_mud" in codes
    assert "mid_silence_gap" in codes
    assert report["score"] < 80
    assert (tmp_path / "qc_mud.png").is_file()

    # 2. Out-of-phase stereo (L = -R) & short clip (<250ms) safety
    tone = 0.25 * np.sin(2 * np.pi * 1000.0 * t[: int(sr * 0.15)])
    phase_wav = _write_stereo_wav(tmp_path / "phase.wav", tone, -tone, sr=sr)
    metrics_phase = analyze_audio_track(phase_wav)
    crit_phase = critique_audio_mix(metrics_phase)
    assert metrics_phase["lr_correlation"] < -0.9
    assert any(i["code"] == "phase_cancellation" for i in crit_phase["issues"])


def test_sfx_cues_anchoring_monofold_and_render(tmp_path):
    sr = 48000
    dur = 0.6
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    # Ramp up so peak occurs around ~0.35s and ends cleanly
    env = np.exp(-((t - 0.35) ** 2) / (2 * 0.05**2))
    sig = 0.4 * env * np.sin(2 * np.pi * 1400.0 * t)
    # Inverted right channel triggers mono-fold safety in sfx_cues
    cue_wav = _write_stereo_wav(tmp_path / "swish.wav", sig, -sig, sr=sr)

    stats = analyze_sfx_clip(str(cue_wav))
    assert stats["peak_time"] > 0.25
    assert stats["lr_correlation"] < -0.9

    tl_peak, _ = compute_cue_start_time(2.0, "peak", stats)
    assert abs(tl_peak - (2.0 - (stats["peak_time"] - stats["active_start"]))) < 1e-3

    tl_arr, _ = compute_cue_start_time(2.0, "arrive", stats)
    assert abs(tl_arr - (2.0 - (stats["arrive_time"] - stats["active_start"]))) < 1e-3

    out_stem = tmp_path / "cue_stem.wav"
    res = render_sfx_cue_track(
        [
            {"file": cue_wav, "t": 2.0, "anchor": "peak", "gain_db": -6.0, "label": "whoosh"},
        ],
        total_duration=4.0,
        output_path=out_stem,
        ducking_intervals=[(1.5, 2.5)],
    )
    assert out_stem.is_file()
    assert res["cue_count"] == 1

    # Verify automatic shot cues debouncing
    built = build_automatic_shot_cues(
        [
            {"t": 1.0, "kind": "transition", "transition": "fade"},
            {"t": 1.2, "kind": "still_cut"},  # < 0.7s min_spacing -> skipped
            {"t": 3.0, "kind": "layout_reveal"},
        ],
        lambda _name: cue_wav,
        min_spacing_s=0.70,
    )
    assert len(built) == 2


def test_openverse_search_rank_and_qc_filtering(tmp_path):
    sr = 48000
    t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False)
    clean_tone = 0.3 * np.sin(2 * np.pi * 1200.0 * t)
    silent_tone = np.zeros_like(t)
    clean_src = _write_stereo_wav(tmp_path / "clean_src.wav", clean_tone, clean_tone, sr=sr)
    silent_src = _write_stereo_wav(tmp_path / "silent_src.wav", silent_tone, silent_tone, sr=sr)

    payload = {
        "results": [
            {
                "id": "bad-http",
                "title": "Insecure",
                "url": "http://example.com/a.mp3",
                "duration": 500,
                "license": "cc0",
            },
            {
                "id": "silent-cand",
                "title": "Dead Air",
                "url": "https://cdn.freesound.org/previews/1/silent.mp3",
                "duration": 500,
                "license": "cc0",
                "creator": "alice",
                "sample_rate": 48000,
            },
            {
                "id": "good-cand",
                "title": "Crisp Chime",
                "url": "https://cdn.freesound.org/previews/2/chime.mp3",
                "duration": 500,
                "license": "by",
                "license_version": "4.0",
                "creator": "bob",
                "sample_rate": 48000,
                "foreign_landing_url": "https://openverse.org/audio/good-cand",
            },
        ]
    }

    class _FakeResp:
        def __init__(self, data):
            self._buf = io.BytesIO(json.dumps(data).encode("utf-8"))

        def read(self):
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    cands = search_openverse_audio("chime", opener=lambda req, timeout=20: _FakeResp(payload))
    assert len(cands) == 3

    ranked = rank_openverse_candidates(cands, target_duration_s=0.5)
    assert [c["id"] for c in ranked] == ["silent-cand", "good-cand"]

    def _fake_download(url, target_path, **_kw):
        src = silent_src if "silent.mp3" in url else clean_src
        Path(target_path).write_bytes(src.read_bytes())
        return Path(target_path)

    out_mp3 = tmp_path / "fetched.mp3"
    meta = fetch_verified_openverse_audio(
        "chime",
        out_mp3,
        target_duration_s=0.5,
        search_fn=lambda q, **_kw: cands,
        download_fn=_fake_download,
    )
    assert out_mp3.is_file()
    assert meta["openverse_id"] == "good-cand"
    assert meta["creator"] == "bob"


def test_build_layered_audio_filter_eq_cues_and_pts():
    flt = build_layered_audio_filter(
        20.0,
        music_idx=1,
        music_volume=0.72,
        music_lowshelf_db=-8.5,
        sfx_idx=2,
        sfx_volume=0.16,
        sfx_floor_ratio=0.22,
        sfx_highpass_hz=135,
        sfx_gate_intervals=[(2.0, 5.0)],
        cue_idx=3,
        cue_volume=0.85,
        target_lufs=-16,
    )
    assert "highpass=f=50,lowshelf=g=-8.5:f=145:t=q:w=0.65" in flt
    assert "dynaudnorm" not in flt
    assert "highpass=f=135,lowpass=f=11000" in flt
    assert "[3:a]" in flt and "[cue]" in flt
    assert "loudnorm=I=-16:LRA=11:TP=-1.5,aresample=48000" in flt
    assert "alimiter=limit=0.891:attack=5:release=60:level=disabled" in flt
    assert "asetpts=PTS-STARTPTS[aout]" in flt


def test_cinematic_landscape_sfx_cues_without_native_audio(tmp_path, monkeypatch):
    """Photo-only renders with native_audio disabled and sfx_cues enabled must not crash."""
    from PIL import Image

    from video_templates.presets import cinematic_landscape

    footage_dir = tmp_path / "footage"
    footage_dir.mkdir()
    img_path = footage_dir / "photo_01.jpg"
    Image.new("RGB", (640, 360), (40, 80, 120)).save(img_path)

    sr = 48000
    t = np.linspace(0, 1.0, sr, endpoint=False)
    tone = 0.25 * np.sin(2 * np.pi * 440.0 * t)
    bgm_wav = _write_stereo_wav(tmp_path / "bgm.wav", tone, tone, sr=sr)
    sfx_wav = _write_stereo_wav(tmp_path / "cue.wav", tone * 0.5, tone * 0.5, sr=sr)

    out_mp4 = tmp_path / "out.mp4"
    monkeypatch.setattr(
        cinematic_landscape,
        "conform_clip",
        lambda src, start, end, out_path, **kw: Path(out_path).write_bytes(b"fake-clip") and None,
    )
    monkeypatch.setattr(
        cinematic_landscape,
        "assemble_timeline_with_transitions",
        lambda **kw: Path(kw["raw_master"]).write_bytes(b"raw") and None,
    )
    monkeypatch.setattr(
        cinematic_landscape,
        "build_automatic_shot_cues",
        lambda events, resolver, **kw: [{"file": str(sfx_wav), "t": 1.0, "anchor": "peak"}],
    )
    monkeypatch.setattr(cinematic_landscape, "render_sfx_cue_track", lambda cues, *a, **kw: Path(a[1] if len(a) > 1 else kw["output_path"]).write_bytes(b"cue") and None or {"cue_count": len(cues)})
    monkeypatch.setattr(cinematic_landscape, "probe_clip_duration", lambda p: 4.0)
    monkeypatch.setattr(cinematic_landscape, "validate_deliverable", lambda *a, **kw: {"ok": True})
    monkeypatch.setattr(cinematic_landscape, "audit_media_audio", lambda *a, **kw: {"score": 95, "grade": "broadcast_ready", "issues": []})
    monkeypatch.setattr(cinematic_landscape.subprocess, "check_output", lambda *a, **kw: b"4.0\n")

    captured_filters = []

    def _fake_subprocess_run(cmd, check=False, **kw):
        if "-filter_complex" in cmd:
            captured_filters.append(cmd[cmd.index("-filter_complex") + 1])
        Path(cmd[-1]).write_bytes(b"ok")
        return None

    monkeypatch.setattr(cinematic_landscape.subprocess, "run", _fake_subprocess_run)

    res = cinematic_landscape.render(
        footage_dir=str(footage_dir),
        output_file=str(out_mp4),
        shots=[
            {"file": "photo_01.jpg", "duration": 2.0, "motion": "zoom_in", "caption": "OPEN"},
            {"file": "photo_01.jpg", "duration": 2.0, "motion": "zoom_out", "transition": "dissolve"},
        ],
        music=str(bgm_wav),
        native_audio={"enabled": False},
        sfx_cues=True,
        preview=True,
        use_cache=False,
        audio_qc=False,
    )

    assert res["output_file"] == str(out_mp4)
    assert out_mp4.is_file()
    assert any("[cue]" in flt and "[aout]" in flt for flt in captured_filters)
