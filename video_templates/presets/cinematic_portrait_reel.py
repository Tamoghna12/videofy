"""
cinematic_portrait_reel.py - Preset: 9:16 Portrait Reel with Top & Bottom Black Frames.

Combines:
- 9:16 Vertical Portrait composition (1080x1920)
- Top black frame (h=200px) with series/chapter title, scene location badges, and animated gold progress bar
- Bottom black frame (h=260px) dedicated to kinetic word-by-word highlighted spoken subtitles
- Active visual viewport (1080x1460) with Ken Burns motion and film-look color grading
- Centered glassmorphic Intro Card (0.4s - 4.2s) and Outro Card (final 4.5s) with smooth fades
- Master video fade-in from pure black (1.0s) and fade-out to pure black (1.2s)
- Audio mastering with smooth exponential ducking (0.55s ease-in, 0.85s ease-out) and fade-out
"""
from .cinematic_landscape import render as _render_cinematic


def render(*args, **kwargs):
    kwargs.setdefault("aspect", "9:16")
    kwargs.setdefault("black_bars", True)
    return _render_cinematic(*args, **kwargs)
