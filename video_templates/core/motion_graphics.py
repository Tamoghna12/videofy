"""
motion_graphics.py - Spring-Animated Transparent Motion Graphics Renderer for Videofy.

Renders crisp, antialiased, alpha-transparent ``.mov`` (PNG-in-MOV RGBA) motion-graphic
overlays directly into a project's ``hyperframes_overlays/`` directory from
``hyperframes_cues.json`` or declarative cue specs:

Supported cue ``kind`` templates (9:16 portrait or 16:9 landscape):
  * ``title_pill``        - Spring-sliding frosted glass headline pill with glowing gold dot
  * ``notification_stack``- Cascading iOS/macOS-style alert cards popping in with spring bounce
  * ``overload_meter``    - Animated radial/horizontal gauge filling to 100% with pulsing warning
  * ``kinetic_impact``    - Full-width bold impact stamp with animated accent underline & slam scale
  * ``callout_card``      - Editorial split-accent card with animated accent bar and staggered text
  * ``cta_card``          - Animated prompt/comment box with blinking typing cursor
  * ``checklist``         - Step-by-step animated checklist with spring row reveals & emerald checkmarks
  * ``comparison``        - Split-screen Before/After or Old/New comparison cards with VS badge
  * ``stat_counter``      - Giant rolling metric counter with prefix/suffix, lock-in pop & accent bar
"""

from __future__ import annotations

import json
import math
import os
import subprocess  # nosec B404
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _load_font(size: int, *, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, max(10, int(size)))
            except OSError:
                continue
    return ImageFont.load_default()


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def _ease_out_back(t: float, overshoot: float = 1.55) -> float:
    t = _clamp01(t)
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + overshoot * ((t - 1.0) ** 2)


def _ease_out_cubic(t: float) -> float:
    t = _clamp01(t)
    return 1.0 - (1.0 - t) ** 3


def _ease_in_cubic(t: float) -> float:
    t = _clamp01(t)
    return t ** 3


def _envelope(t: float, duration: float, enter_s: float = 0.34, exit_s: float = 0.26) -> tuple[float, float]:
    """Return ``(spring_progress, alpha_0_to_1)`` for time ``t`` inside ``[0, duration]``."""
    enter_p = _ease_out_back(t / max(0.05, enter_s))
    alpha_in = _ease_out_cubic(t / max(0.05, enter_s * 0.75))
    rem = duration - t
    if rem < exit_s:
        alpha_out = 1.0 - _ease_in_cubic(1.0 - rem / max(0.05, exit_s))
    else:
        alpha_out = 1.0
    return enter_p, _clamp01(min(alpha_in, alpha_out))


def _apply_alpha(img: Image.Image, opacity: float) -> Image.Image:
    op = _clamp01(opacity)
    if op >= 0.999:
        return img
    if op <= 0.001:
        return Image.new("RGBA", img.size, (0, 0, 0, 0))
    r, g, b, a = img.split()
    a = a.point(lambda px: int(px * op))
    return Image.merge("RGBA", (r, g, b, a))


def _draw_shadowed_rounded_rect(
    canvas: Image.Image,
    bbox: tuple[int, int, int, int],
    *,
    radius: int,
    fill: tuple[int, int, int, int],
    outline: tuple[int, int, int, int] | None = None,
    outline_width: int = 2,
    shadow_offset: tuple[int, int] = (0, 14),
    shadow_blur: int = 22,
    shadow_alpha: int = 120,
) -> None:
    x0, y0, x1, y1 = bbox
    shadow_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow_layer)
    sx, sy = shadow_offset
    s_draw.rounded_rectangle(
        [x0 + sx, y0 + sy, x1 + sx, y1 + sy],
        radius=radius,
        fill=(0, 0, 0, shadow_alpha),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=shadow_blur))
    canvas.alpha_composite(shadow_layer)

    card_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    c_draw = ImageDraw.Draw(card_layer)
    c_draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=radius,
        fill=fill,
        outline=outline,
        width=outline_width,
    )
    canvas.alpha_composite(card_layer)


def _render_title_pill_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    prog, alpha = _envelope(t, duration, enter_s=0.38, exit_s=0.28)
    if alpha <= 0.01:
        return img

    s = w / 1080.0
    title = str(cue.get("title") or "KEY POINT").upper()
    subtitle = str(cue.get("subtitle") or "")

    card_w = int(round(920 * s))
    card_h = int(round((176 if subtitle else 120) * s))
    base_x = (w - card_w) // 2
    base_y = int(round(165 * s))
    slide_y = int(round((1.0 - prog) * -90 * s))
    y0 = base_y + slide_y

    _draw_shadowed_rounded_rect(
        img,
        (base_x, y0, base_x + card_w, y0 + card_h),
        radius=int(round(28 * s)),
        fill=(14, 18, 28, 228),
        outline=(245, 184, 46, 215),
        outline_width=max(2, int(round(3 * s))),
        shadow_blur=int(round(20 * s)),
    )

    draw = ImageDraw.Draw(img)
    # Animated glowing live dot
    pulse = 0.65 + 0.35 * math.sin(t * 7.5)
    dot_r = int(round(10 * s))
    dot_cx = base_x + int(round(46 * s))
    dot_cy = y0 + int(round(56 * s))
    draw.ellipse(
        [dot_cx - dot_r * 2, dot_cy - dot_r * 2, dot_cx + dot_r * 2, dot_cy + dot_r * 2],
        fill=(245, 184, 46, int(75 * pulse)),
    )
    draw.ellipse(
        [dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r],
        fill=(255, 200, 60, 255),
    )

    # Animated gold progress accent bar along bottom of pill
    bar_pad = int(round(32 * s))
    bar_w = int(round((card_w - 2 * bar_pad) * _ease_out_cubic(min(1.0, t / max(0.3, duration - 0.3)))))
    bar_h = max(3, int(round(5 * s)))
    draw.rounded_rectangle(
        [base_x + bar_pad, y0 + card_h - int(round(16 * s)), base_x + bar_pad + max(bar_h, bar_w), y0 + card_h - int(round(16 * s)) + bar_h],
        radius=bar_h,
        fill=(245, 184, 46, 235),
    )

    f_title = _load_font(int(round(44 * s)), bold=True)
    f_sub = _load_font(int(round(25 * s)), bold=False)
    text_x = base_x + int(round(78 * s))
    draw.text((text_x, y0 + int(round(30 * s))), title, font=f_title, fill=(255, 255, 255, 255))
    if subtitle:
        sub_alpha = int(255 * _ease_out_cubic((t - 0.12) / 0.25))
        draw.text((text_x, y0 + int(round(94 * s))), subtitle, font=f_sub, fill=(245, 198, 86, sub_alpha))

    return _apply_alpha(img, alpha)


def _render_notification_stack_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    """Cascading notification alert cards popping in one-by-one like AI release overload."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _, global_alpha = _envelope(t, duration, enter_s=0.18, exit_s=0.30)
    if global_alpha <= 0.01:
        return img

    s = w / 1080.0
    raw_items = cue.get("items") or [
        {"app": "AI ALERT", "title": "New Frontier Model Live", "time": "now"},
        {"app": "DEV FEED", "title": "12 New Agent Frameworks", "time": "2m ago"},
        {"app": "RELEASE", "title": "Video Gen v4 Just Dropped", "time": "5m ago"},
    ]
    items: list[dict[str, str]] = []
    for it in raw_items:
        if isinstance(it, Mapping):
            items.append(
                {
                    "app": str(it.get("app", "AI UPDATE")).upper(),
                    "title": str(it.get("title", "")),
                    "time": str(it.get("time", "now")),
                    "badge": str(it.get("badge", "NEW")),
                }
            )
        else:
            items.append({"app": "AI ALERT", "title": str(it), "time": "now", "badge": "NEW"})

    card_w = int(round(920 * s))
    card_h = int(round(126 * s))
    gap = int(round(18 * s))
    base_x = (w - card_w) // 2
    top_y = int(round(150 * s))
    stagger = float(cue.get("stagger", 0.55))

    f_app = _load_font(int(round(20 * s)), bold=True)
    f_title = _load_font(int(round(34 * s)), bold=True)
    f_time = _load_font(int(round(20 * s)), bold=False)

    accent_palette = [
        (245, 184, 46, 255),
        (56, 189, 248, 255),
        (244, 114, 182, 255),
        (52, 211, 153, 255),
        (251, 146, 60, 255),
    ]

    for idx, it in enumerate(items[:5]):
        t_local = t - idx * stagger
        if t_local < 0.0:
            continue
        prog = _ease_out_back(t_local / 0.34, overshoot=1.7)
        c_alpha = _ease_out_cubic(t_local / 0.20)
        offset_x = int(round((1.0 - prog) * 140 * s))
        y0 = top_y + idx * (card_h + gap)
        x0 = base_x + offset_x

        card = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        accent = accent_palette[idx % len(accent_palette)]
        _draw_shadowed_rounded_rect(
            card,
            (x0, y0, x0 + card_w, y0 + card_h),
            radius=int(round(26 * s)),
            fill=(15, 19, 30, 232),
            outline=(255, 255, 255, 48),
            outline_width=max(1, int(round(2 * s))),
            shadow_blur=int(round(18 * s)),
            shadow_alpha=110,
        )
        draw = ImageDraw.Draw(card)
        # Left colored app icon badge
        icon_s = int(round(68 * s))
        ix0 = x0 + int(round(26 * s))
        iy0 = y0 + (card_h - icon_s) // 2
        draw.rounded_rectangle([ix0, iy0, ix0 + icon_s, iy0 + icon_s], radius=int(round(16 * s)), fill=accent)
        draw.text(
            (ix0 + int(round(14 * s)), iy0 + int(round(16 * s))),
            it["badge"][:3],
            font=_load_font(int(round(22 * s)), bold=True),
            fill=(12, 15, 24, 255),
        )

        tx = ix0 + icon_s + int(round(24 * s))
        draw.text((tx, y0 + int(round(22 * s))), it["app"], font=f_app, fill=accent)
        draw.text((tx, y0 + int(round(54 * s))), it["title"], font=f_title, fill=(255, 255, 255, 255))
        draw.text(
            (x0 + card_w - int(round(98 * s)), y0 + int(round(24 * s))),
            it["time"],
            font=f_time,
            fill=(180, 190, 210, 210),
        )
        img.alpha_composite(_apply_alpha(card, c_alpha))

    return _apply_alpha(img, global_alpha)


def _render_overload_meter_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    """Animated AI-pace overload bar filling rapidly with counter & pulsing red alert."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    prog, alpha = _envelope(t, duration, enter_s=0.32, exit_s=0.28)
    if alpha <= 0.01:
        return img

    s = w / 1080.0
    title = str(cue.get("title") or "AI PACE METER").upper()
    subtitle = str(cue.get("subtitle") or "Daily releases vs human bandwidth")
    fill_p = _ease_out_cubic(min(1.0, max(0.0, (t - 0.15) / max(0.6, duration * 0.55))))
    pct = int(round(15 + fill_p * 85))
    is_red = pct >= 85
    pulse = 0.55 + 0.45 * math.sin(t * 12.0)

    card_w = int(round(920 * s))
    card_h = int(round(230 * s))
    x0 = (w - card_w) // 2
    y0 = int(round(165 * s + (1.0 - prog) * -80 * s))

    border_col = (255, 72, 72, int(200 + 55 * pulse)) if is_red else (245, 184, 46, 220)
    _draw_shadowed_rounded_rect(
        img,
        (x0, y0, x0 + card_w, y0 + card_h),
        radius=int(round(28 * s)),
        fill=(14, 17, 26, 236),
        outline=border_col,
        outline_width=max(2, int(round(3 * s))),
        shadow_blur=int(round(22 * s)),
    )

    draw = ImageDraw.Draw(img)
    f_title = _load_font(int(round(34 * s)), bold=True)
    f_sub = _load_font(int(round(23 * s)), bold=False)
    f_pct = _load_font(int(round(44 * s)), bold=True)

    pad = int(round(36 * s))
    draw.text((x0 + pad, y0 + int(round(28 * s))), title, font=f_title, fill=(255, 255, 255, 255))
    status_txt = f"{pct}% OVERLOAD" if is_red else f"{pct}%"
    status_col = (255, 92, 92, 255) if is_red else (245, 198, 70, 255)
    bbox_pct = draw.textbbox((0, 0), status_txt, font=f_pct)
    pct_w = bbox_pct[2] - bbox_pct[0]
    draw.text((x0 + card_w - pad - pct_w, y0 + int(round(22 * s))), status_txt, font=f_pct, fill=status_col)

    draw.text((x0 + pad, y0 + int(round(78 * s))), subtitle, font=f_sub, fill=(185, 195, 215, 235))

    # Meter track + animated fill
    bar_x0 = x0 + pad
    bar_y0 = y0 + int(round(134 * s))
    bar_w = card_w - 2 * pad
    bar_h = int(round(42 * s))
    draw.rounded_rectangle(
        [bar_x0, bar_y0, bar_x0 + bar_w, bar_y0 + bar_h],
        radius=int(round(21 * s)),
        fill=(38, 44, 62, 255),
    )
    filled_w = max(bar_h, int(round(bar_w * (pct / 100.0))))
    bar_col = (245, 78, 78, 255) if is_red else (245, 184, 46, 255)
    draw.rounded_rectangle(
        [bar_x0, bar_y0, bar_x0 + filled_w, bar_y0 + bar_h],
        radius=int(round(21 * s)),
        fill=bar_col,
    )

    return _apply_alpha(img, alpha)


def _render_kinetic_impact_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    """High-impact spring-scaled editorial stamp for comedic or emphatic beats."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    prog, alpha = _envelope(t, duration, enter_s=0.22, exit_s=0.22)
    if alpha <= 0.01:
        return img

    s = w / 1080.0
    title = str(cue.get("title") or "NO IDEA.").upper()
    subtitle = str(cue.get("subtitle") or "")

    # Subtle slam zoom from 1.25 -> 1.0
    scale_mult = 1.0 + max(0.0, (1.0 - prog)) * 0.24
    f_big = _load_font(int(round(76 * s * scale_mult)), bold=True)
    f_sub = _load_font(int(round(30 * s)), bold=True)

    draw = ImageDraw.Draw(img)
    tb = draw.textbbox((0, 0), title, font=f_big)
    tw = tb[2] - tb[0]
    th = tb[3] - tb[1]
    cx = w // 2
    cy = int(round(290 * s))

    pad_x = int(round(44 * s))
    pad_y = int(round(24 * s))
    _draw_shadowed_rounded_rect(
        img,
        (cx - tw // 2 - pad_x, cy - th // 2 - pad_y, cx + tw // 2 + pad_x, cy + th // 2 + pad_y),
        radius=int(round(22 * s)),
        fill=(245, 184, 46, 245),
        shadow_blur=int(round(24 * s)),
        shadow_alpha=150,
    )
    draw = ImageDraw.Draw(img)
    draw.text((cx - tw // 2, cy - th // 2 - int(round(6 * s))), title, font=f_big, fill=(14, 16, 22, 255))

    if subtitle:
        sb = draw.textbbox((0, 0), subtitle, font=f_sub)
        sw = sb[2] - sb[0]
        sy = cy + th // 2 + pad_y + int(round(18 * s))
        draw.rounded_rectangle(
            [cx - sw // 2 - int(round(24 * s)), sy - int(round(8 * s)), cx + sw // 2 + int(round(24 * s)), sy + int(round(42 * s))],
            radius=int(round(14 * s)),
            fill=(14, 18, 28, 225),
        )
        draw.text((cx - sw // 2, sy), subtitle, font=f_sub, fill=(255, 255, 255, 255))

    return _apply_alpha(img, alpha)


def _render_cta_card_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    """Animated comment/prompt pill with live typewriter text + blinking cursor."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    prog, alpha = _envelope(t, duration, enter_s=0.36, exit_s=0.28)
    if alpha <= 0.01:
        return img

    s = w / 1080.0
    title = str(cue.get("title") or "HOW DO YOU KEEP UP?").upper()
    prompt_txt = str(cue.get("subtitle") or "Drop your workflow below...")

    card_w = int(round(920 * s))
    card_h = int(round(215 * s))
    x0 = (w - card_w) // 2
    y0 = int(round(165 * s + (1.0 - prog) * -80 * s))

    _draw_shadowed_rounded_rect(
        img,
        (x0, y0, x0 + card_w, y0 + card_h),
        radius=int(round(28 * s)),
        fill=(14, 18, 28, 236),
        outline=(56, 189, 248, 220),
        outline_width=max(2, int(round(3 * s))),
        shadow_blur=int(round(20 * s)),
    )

    draw = ImageDraw.Draw(img)
    pad = int(round(36 * s))
    f_title = _load_font(int(round(38 * s)), bold=True)
    f_input = _load_font(int(round(28 * s)), bold=False)

    draw.text((x0 + pad, y0 + int(round(28 * s))), title, font=f_title, fill=(255, 255, 255, 255))

    # Comment input field
    in_y0 = y0 + int(round(102 * s))
    in_h = int(round(74 * s))
    draw.rounded_rectangle(
        [x0 + pad, in_y0, x0 + card_w - pad, in_y0 + in_h],
        radius=int(round(18 * s)),
        fill=(28, 35, 52, 255),
        outline=(255, 255, 255, 60),
        width=max(1, int(round(2 * s))),
    )

    # Typewriter reveal of prompt text + blinking cursor
    type_progress = _clamp01((t - 0.25) / max(0.5, duration * 0.48))
    n_chars = int(round(len(prompt_txt) * type_progress))
    shown = prompt_txt[:n_chars]
    cursor_on = int(t * 3.0) % 2 == 0
    display = shown + ("|" if cursor_on else "")
    draw.text((x0 + pad + int(round(24 * s)), in_y0 + int(round(18 * s))), display, font=f_input, fill=(140, 220, 255, 255))

    return _apply_alpha(img, alpha)


def _render_checklist_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    """Animated step-by-step checklist card with spring row entry and animated checkmarks."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    prog, alpha = _envelope(t, duration, enter_s=0.30, exit_s=0.28)
    if alpha <= 0.01:
        return img

    s = w / 1080.0
    title = str(cue.get("title") or "3-STEP WORKFLOW").upper()
    raw_items = cue.get("items") or ["Capture raw take", "Auto-cut dead air", "Add motion graphics"]
    items = [str(it.get("title", it) if isinstance(it, Mapping) else it).strip() for it in raw_items if str(it).strip()][:5]
    if not items:
        items = ["Step 1", "Step 2", "Step 3"]

    stagger = float(cue.get("stagger", 0.55))
    card_w = int(round(920 * s))
    row_h = int(round(88 * s))
    header_h = int(round(108 * s))
    pad = int(round(36 * s))
    card_h = header_h + len(items) * row_h + int(round(28 * s))

    x0 = (w - card_w) // 2
    y0 = int(round(155 * s + (1.0 - prog) * -70 * s))

    _draw_shadowed_rounded_rect(
        img,
        (x0, y0, x0 + card_w, y0 + card_h),
        radius=int(round(28 * s)),
        fill=(14, 18, 28, 236),
        outline=(52, 211, 153, 210),
        outline_width=max(2, int(round(3 * s))),
        shadow_blur=int(round(22 * s)),
    )

    draw = ImageDraw.Draw(img)
    f_title = _load_font(int(round(36 * s)), bold=True)
    f_badge = _load_font(int(round(20 * s)), bold=True)
    f_row = _load_font(int(round(31 * s)), bold=True)

    draw.text((x0 + pad, y0 + int(round(30 * s))), title, font=f_title, fill=(255, 255, 255, 255))

    # Step count badge pill on top right
    badge_txt = f"{len(items)} STEPS"
    bb = draw.textbbox((0, 0), badge_txt, font=f_badge)
    bw = (bb[2] - bb[0]) + int(round(28 * s))
    bh = int(round(40 * s))
    bx0 = x0 + card_w - pad - bw
    by0 = y0 + int(round(32 * s))
    draw.rounded_rectangle([bx0, by0, bx0 + bw, by0 + bh], radius=int(round(14 * s)), fill=(52, 211, 153, 48))
    draw.text((bx0 + int(round(14 * s)), by0 + int(round(8 * s))), badge_txt, font=f_badge, fill=(52, 211, 153, 255))

    # Divider hairline
    div_y = y0 + header_h - int(round(12 * s))
    draw.line([(x0 + pad, div_y), (x0 + card_w - pad, div_y)], fill=(255, 255, 255, 35), width=max(1, int(round(2 * s))))

    for idx, text in enumerate(items):
        t_row = t - (0.18 + idx * stagger)
        if t_row < 0.0:
            continue
        r_prog = _ease_out_back(t_row / 0.30, overshoot=1.45)
        r_alpha = _ease_out_cubic(t_row / 0.18)
        checked_p = _ease_out_cubic((t_row - 0.16) / 0.18)

        row_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        r_draw = ImageDraw.Draw(row_layer)

        rx = x0 + pad + int(round((1.0 - r_prog) * 90 * s))
        ry = y0 + header_h + idx * row_h + int(round(6 * s))
        box_sz = int(round(48 * s))
        row_bg_x1 = x0 + card_w - pad
        r_draw.rounded_rectangle(
            [rx - int(round(8 * s)), ry - int(round(6 * s)), row_bg_x1, ry + box_sz + int(round(10 * s))],
            radius=int(round(16 * s)),
            fill=(255, 255, 255, int(14 + 14 * checked_p)),
        )

        # Checkbox morphing from slate to glowing emerald
        cb_fill = (
            int(38 + (52 - 38) * checked_p),
            int(46 + (211 - 46) * checked_p),
            int(64 + (153 - 64) * checked_p),
            255,
        )
        r_draw.rounded_rectangle([rx, ry, rx + box_sz, ry + box_sz], radius=int(round(13 * s)), fill=cb_fill)
        if checked_p > 0.15:
            # Crisp vector checkmark tick
            p1 = (rx + int(round(13 * s)), ry + int(round(25 * s)))
            p2 = (rx + int(round(21 * s)), ry + int(round(34 * s)))
            p3 = (rx + int(round(36 * s)), ry + int(round(15 * s)))
            lw = max(3, int(round(5 * s)))
            if checked_p < 0.55:
                frac = (checked_p - 0.15) / 0.40
                mid = (p1[0] + (p2[0] - p1[0]) * frac, p1[1] + (p2[1] - p1[1]) * frac)
                r_draw.line([p1, mid], fill=(12, 16, 24, 255), width=lw)
            else:
                frac = (checked_p - 0.55) / 0.45
                end = (p2[0] + (p3[0] - p2[0]) * frac, p2[1] + (p3[1] - p2[1]) * frac)
                r_draw.line([p1, p2, end], fill=(12, 16, 24, 255), width=lw, joint="curve")

        r_draw.text((rx + box_sz + int(round(22 * s)), ry + int(round(6 * s))), text, font=f_row, fill=(255, 255, 255, 255))
        img.alpha_composite(_apply_alpha(row_layer, r_alpha))

    return _apply_alpha(img, alpha)


def _render_comparison_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    """Split-screen Before/After (or Old Way vs. New Way) comparison card with VS badge."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _, global_alpha = _envelope(t, duration, enter_s=0.20, exit_s=0.28)
    if global_alpha <= 0.01:
        return img

    s = w / 1080.0
    left_label = str(cue.get("left_label") or "OLD WAY").upper()
    right_label = str(cue.get("right_label") or "NEW WAY").upper()
    left_items = [str(x).strip() for x in (cue.get("left_items") or ["Hours of cutting", "Flat phone audio", "Zero graphics"]) if str(x).strip()][:4]
    right_items = [str(x).strip() for x in (cue.get("right_items") or ["Auto jump-cuts", "Studio -14 LUFS", "Spring graphics"]) if str(x).strip()][:4]

    rows = max(len(left_items), len(right_items), 2)
    gap = int(round(22 * s))
    margin_x = int(round(56 * s))
    col_w = (w - 2 * margin_x - gap) // 2
    col_h = int(round((112 + rows * 68) * s))
    y0 = int(round(160 * s))

    f_head = _load_font(int(round(28 * s)), bold=True)
    f_item = _load_font(int(round(25 * s)), bold=True)
    f_vs = _load_font(int(round(24 * s)), bold=True)

    # Left card slides in from left
    l_prog = _ease_out_back(t / 0.34, overshoot=1.4)
    l_alpha = _ease_out_cubic(t / 0.22)
    lx0 = margin_x - int(round((1.0 - l_prog) * 110 * s))
    left_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_shadowed_rounded_rect(
        left_layer,
        (lx0, y0, lx0 + col_w, y0 + col_h),
        radius=int(round(24 * s)),
        fill=(24, 15, 22, 236),
        outline=(248, 113, 113, 215),
        outline_width=max(2, int(round(3 * s))),
        shadow_blur=int(round(18 * s)),
    )
    ld = ImageDraw.Draw(left_layer)
    ld.rounded_rectangle(
        [lx0 + int(round(22 * s)), y0 + int(round(22 * s)), lx0 + col_w - int(round(22 * s)), y0 + int(round(72 * s))],
        radius=int(round(14 * s)),
        fill=(248, 113, 113, 42),
    )
    ld.text((lx0 + int(round(38 * s)), y0 + int(round(31 * s))), left_label, font=f_head, fill=(252, 140, 140, 255))
    for i, txt in enumerate(left_items):
        iy = y0 + int(round((96 + i * 66) * s))
        ld.text((lx0 + int(round(28 * s)), iy), f"X  {txt}", font=f_item, fill=(235, 215, 218, 240))
    img.alpha_composite(_apply_alpha(left_layer, l_alpha))

    # Right card slides in from right 0.24s later
    t_r = t - 0.24
    if t_r >= 0.0:
        r_prog = _ease_out_back(t_r / 0.34, overshoot=1.5)
        r_alpha = _ease_out_cubic(t_r / 0.22)
        rx0 = margin_x + col_w + gap + int(round((1.0 - r_prog) * 110 * s))
        right_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        _draw_shadowed_rounded_rect(
            right_layer,
            (rx0, y0, rx0 + col_w, y0 + col_h),
            radius=int(round(24 * s)),
            fill=(13, 24, 24, 238),
            outline=(52, 211, 153, 225),
            outline_width=max(2, int(round(3 * s))),
            shadow_blur=int(round(18 * s)),
        )
        rd = ImageDraw.Draw(right_layer)
        rd.rounded_rectangle(
            [rx0 + int(round(22 * s)), y0 + int(round(22 * s)), rx0 + col_w - int(round(22 * s)), y0 + int(round(72 * s))],
            radius=int(round(14 * s)),
            fill=(52, 211, 153, 46),
        )
        rd.text((rx0 + int(round(38 * s)), y0 + int(round(31 * s))), right_label, font=f_head, fill=(82, 235, 178, 255))
        for i, txt in enumerate(right_items):
            iy = y0 + int(round((96 + i * 66) * s))
            rd.text((rx0 + int(round(28 * s)), iy), f"+  {txt}", font=f_item, fill=(235, 255, 245, 250))
        img.alpha_composite(_apply_alpha(right_layer, r_alpha))

    # Center VS badge pops in at t=0.35s
    t_vs = t - 0.35
    if t_vs >= 0.0:
        vs_p = _ease_out_back(t_vs / 0.24, overshoot=1.8)
        r = max(8, int(round(32 * s * min(1.15, vs_p))))
        cx = w // 2
        cy = y0 + int(round(48 * s))
        vs_draw = ImageDraw.Draw(img)
        vs_draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(245, 184, 46, 255), outline=(14, 18, 28, 255), width=max(2, int(round(4 * s))))
        vb = vs_draw.textbbox((0, 0), "VS", font=f_vs)
        vs_draw.text((cx - (vb[2] - vb[0]) // 2, cy - (vb[3] - vb[1]) // 2 - int(round(3 * s))), "VS", font=f_vs, fill=(14, 18, 28, 255))

    return _apply_alpha(img, global_alpha)


def _render_stat_counter_frame(
    t: float,
    duration: float,
    cue: Mapping[str, Any],
    w: int,
    h: int,
) -> Image.Image:
    """Giant animated rolling number / KPI spotlight card with lock-in bounce."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    prog, alpha = _envelope(t, duration, enter_s=0.32, exit_s=0.28)
    if alpha <= 0.01:
        return img

    s = w / 1080.0
    label = str(cue.get("title") or cue.get("label") or "TIME SAVED").upper()
    subtitle = str(cue.get("subtitle") or "")
    start_val = float(cue.get("start_value", 0.0))
    end_val = float(cue.get("value", 10.0))
    prefix = str(cue.get("prefix") or "")
    suffix = str(cue.get("suffix") or "x")
    decimals = int(cue.get("decimals", 1 if (end_val % 1 != 0 or start_val % 1 != 0) else 0))

    roll_dur = max(0.55, duration * 0.52)
    roll_p = _ease_out_cubic(min(1.0, max(0.0, (t - 0.14) / roll_dur)))
    cur_val = start_val + (end_val - start_val) * roll_p
    formatted_num = f"{cur_val:,.{decimals}f}" if decimals > 0 else f"{int(round(cur_val)):,}"
    metric_text = f"{prefix}{formatted_num}{suffix}"

    # Subtle bounce when counter locks onto final value
    lock_t = t - (0.14 + roll_dur)
    pop_scale = 1.0 + (0.08 * math.sin(min(1.0, lock_t / 0.25) * math.pi) if 0.0 <= lock_t <= 0.25 else 0.0)

    card_w = int(round(880 * s))
    card_h = int(round((285 if subtitle else 240) * s))
    x0 = (w - card_w) // 2
    y0 = int(round(160 * s + (1.0 - prog) * -80 * s))

    _draw_shadowed_rounded_rect(
        img,
        (x0, y0, x0 + card_w, y0 + card_h),
        radius=int(round(30 * s)),
        fill=(14, 18, 28, 238),
        outline=(245, 184, 46, 225),
        outline_width=max(2, int(round(3 * s))),
        shadow_blur=int(round(24 * s)),
    )

    draw = ImageDraw.Draw(img)
    f_label = _load_font(int(round(28 * s)), bold=True)
    f_metric = _load_font(int(round(104 * s * pop_scale)), bold=True)
    f_sub = _load_font(int(round(26 * s)), bold=False)

    lb = draw.textbbox((0, 0), label, font=f_label)
    draw.text(((w - (lb[2] - lb[0])) // 2, y0 + int(round(28 * s))), label, font=f_label, fill=(180, 195, 220, 235))

    mb = draw.textbbox((0, 0), metric_text, font=f_metric)
    mw = mb[2] - mb[0]
    mh = mb[3] - mb[1]
    metric_y = y0 + int(round(126 * s)) - mh // 2
    draw.text(((w - mw) // 2, metric_y), metric_text, font=f_metric, fill=(255, 204, 64, 255))

    if subtitle:
        sb = draw.textbbox((0, 0), subtitle, font=f_sub)
        draw.text(((w - (sb[2] - sb[0])) // 2, y0 + card_h - int(round(68 * s))), subtitle, font=f_sub, fill=(225, 232, 245, 235))

    # Bottom glowing progress accent bar tied to roll_p
    bar_pad = int(round(48 * s))
    bar_w = int(round((card_w - 2 * bar_pad) * max(0.06, roll_p)))
    bar_h = max(4, int(round(6 * s)))
    draw.rounded_rectangle(
        [x0 + bar_pad, y0 + card_h - int(round(20 * s)), x0 + bar_pad + bar_w, y0 + card_h - int(round(20 * s)) + bar_h],
        radius=bar_h,
        fill=(245, 184, 46, 240),
    )

    return _apply_alpha(img, alpha)


_RENDERERS = {
    "title_pill": _render_title_pill_frame,
    "callout_card": _render_title_pill_frame,
    "notification_stack": _render_notification_stack_frame,
    "overload_meter": _render_overload_meter_frame,
    "kinetic_impact": _render_kinetic_impact_frame,
    "cta_card": _render_cta_card_frame,
    "checklist": _render_checklist_frame,
    "comparison": _render_comparison_frame,
    "stat_counter": _render_stat_counter_frame,
}

AVAILABLE_MOTION_GRAPHIC_KINDS = tuple(_RENDERERS.keys())


def render_motion_graphic_mov(
    cue: Mapping[str, Any],
    output_mov: Path | str,
    *,
    width: int = 1080,
    height: int = 1920,
    fps: int = 24,
) -> Path:
    """Render a single spring-animated RGBA motion-graphic overlay to lossless PNG-in-MOV."""
    out = Path(output_mov).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    kind = str(cue.get("kind") or "title_pill").strip().casefold()
    renderer = _RENDERERS.get(kind, _render_title_pill_frame)
    duration = max(0.5, float(cue.get("duration", 3.0)))
    total_frames = max(1, int(round(duration * fps)))

    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{int(width)}x{int(height)}",
        "-r",
        str(int(fps)),
        "-i",
        "-",
        "-c:v",
        "png",
        "-pix_fmt",
        "rgba",
        str(out),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)  # nosec B603
    assert proc.stdin is not None
    try:
        for f_idx in range(total_frames):
            t_sec = f_idx / float(fps)
            frame = renderer(t_sec, duration, cue, int(width), int(height))
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        stderr_bytes = proc.stderr.read() if proc.stderr else b""
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(
                f"Motion graphic encode failed (exit {ret}): {stderr_bytes.decode('utf-8', errors='replace')}"
            )
    finally:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()

    return out


def render_cues_to_hyperframes_dir(
    cues: Sequence[Mapping[str, Any]],
    overlays_dir: Path | str,
    *,
    width: int = 1080,
    height: int = 1920,
    fps: int = 24,
    overwrite: bool = True,
) -> list[dict[str, Any]]:
    """Render all cues into ``overlays_dir`` as transparent ``.mov`` files + ``hyperframes_manifest.json``."""
    out_dir = Path(overlays_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_entries: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues):
        cid = str(cue.get("id") or f"cue_{idx + 1:02d}").strip()
        dest_mov = out_dir / f"{cid}.mov"
        if overwrite or not dest_mov.is_file():
            render_motion_graphic_mov(cue, dest_mov, width=width, height=height, fps=fps)
        manifest_entries.append(
            {
                "id": cid,
                "file": dest_mov.name,
                "kind": str(cue.get("kind") or "title_pill"),
                "start": float(cue.get("start", cue.get("at", 0.0))),
                "duration": float(cue.get("duration", 3.0)),
                "x": cue.get("x", 0),
                "y": cue.get("y", 0),
                "sfx": cue.get("sfx"),
            }
        )

    manifest_path = out_dir / "hyperframes_manifest.json"
    manifest_path.write_text(
        json.dumps({"schema_version": 1, "overlays": manifest_entries}, indent=2),
        encoding="utf-8",
    )
    return manifest_entries
