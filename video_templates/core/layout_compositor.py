"""Declarative Layout & Staggered Collage Compositor.

Renders editorial photo/video layouts (`gallery_matte`, `diptych`, `triptych`)
directly inside the Videofy pipeline without external project-specific scripts.

Key invariants:
- Subtitle-Safe Lower Thirds: Reserves 170px bottom margin on 16:9 (1920x1080)
  and 320px bottom margin on 9:16 (1080x1920) so kinetic ASS subtitles never
  collide with photo card frames.
- Stationary Frame + 2x Supersampled Interior Motion: The ivory matte border
  remains crisp and stationary while the photo *inside* the frame pans/zooms
  with 2x supersampled sub-pixel precision.
- Beat-Staggered Card Entrances: Multi-card layouts (`diptych`, `triptych`)
  reveal cards sequentially on musical beats (or evenly spaced stagger times).
"""

from __future__ import annotations

import hashlib
import subprocess  # nosec B404
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .accel import get_encoder_args
from .overlays import FONT_BOLD, clean_text

SUPPORTED_LAYOUTS = frozenset({
    "gallery_matte",
    "diptych",
    "triptych",
    "polaroid_stack",
    "split_screen",
    "split_vertical",
})
SPLIT_SCREEN_LAYOUTS = frozenset({"split_screen", "split_vertical"})


def normalize_layout_config(shot: Mapping[str, Any]) -> dict[str, Any] | None:
    """Extract and validate a declarative layout configuration from a shot mapping."""
    raw_layout = shot.get("layout")
    cards_raw = shot.get("cards") or shot.get("photos")
    if raw_layout is None and not cards_raw:
        return None

    if isinstance(raw_layout, str):
        style = raw_layout.strip().casefold()
        spec: dict[str, Any] = {"style": style}
    elif isinstance(raw_layout, Mapping):
        style = str(raw_layout.get("style", "gallery_matte")).strip().casefold()
        spec = dict(raw_layout)
        spec["style"] = style
    else:
        style = "diptych" if cards_raw and len(cards_raw) == 2 else (
            "triptych" if cards_raw and len(cards_raw) >= 3 else "gallery_matte"
        )
        spec = {"style": style}

    if style not in SUPPORTED_LAYOUTS:
        raise ValueError(f"Unsupported layout style '{style}'. Supported: {sorted(SUPPORTED_LAYOUTS)}")

    files: list[str] = []
    clips_spec: list[dict[str, Any]] = []
    source_seq = (
        shot.get("clips")
        if (style in SPLIT_SCREEN_LAYOUTS and shot.get("clips"))
        else cards_raw
    )
    if source_seq and isinstance(source_seq, Sequence) and not isinstance(source_seq, (str, bytes)):
        for item in source_seq:
            if isinstance(item, Mapping):
                f_val = item.get("file") or item.get("filename")
                if f_val:
                    files.append(str(f_val))
                    clips_spec.append(
                        {
                            "file": str(f_val),
                            "start": float(item.get("start", 0.0)),
                            "end": float(item["end"]) if item.get("end") is not None else None,
                            "speed": float(item.get("speed", 1.0)),
                            "label": str(item.get("label") or item.get("caption") or "").strip(),
                        }
                    )
            elif item:
                files.append(str(item))
                clips_spec.append({"file": str(item), "start": 0.0, "end": None, "speed": 1.0, "label": ""})
    elif shot.get("file") or shot.get("filename"):
        f_single = str(shot.get("file") or shot.get("filename"))
        files.append(f_single)
        clips_spec.append({"file": f_single, "start": float(shot.get("start", 0.0)), "end": None, "speed": 1.0, "label": ""})

    if not files:
        raise ValueError("Layout shot requires at least one media file via 'file', 'cards', or 'clips'")
    if style in SPLIT_SCREEN_LAYOUTS and len(files) < 2:
        raise ValueError(f"Layout '{style}' requires at least 2 clips via 'clips' or 'cards'")

    return {
        "style": style,
        "files": files,
        "clips_spec": clips_spec,
        "stagger_beats": bool(spec.get("stagger_beats", True)),
        "stagger_interval": float(spec.get("stagger_interval", 0.75)),
        "stagger": float(spec.get("stagger", 0.0)),
        "divider_px": int(spec.get("divider_px", 6)),
        "plate_label": str(spec.get("plate_label", shot.get("plate_label", ""))).strip(),
        "zoom_rate": float(spec.get("zoom_rate", 0.05)),
        "border_style": str(spec.get("border_style", shot.get("border_style", "matte"))).strip().casefold(),
    }


def compute_safe_canvas_boxes(
    style: str,
    num_cards: int,
    width: int = 1920,
    height: int = 1080,
    card_aspects: Sequence[float] | None = None,
) -> list[tuple[int, int, int, int]]:
    """Compute header-safe and subtitle-safe `(x, y, w, h)` bounding boxes for each card slot.

    Guarantees:
    - 113px top margin on 16:9 (`y >= 113`) so top-left diary location/date stamps never overlap cards.
    - 178px lower-third negative space on 16:9 (`y + h <= 902`) and 326px on 9:16 (`y + h <= 1594`)
      so kinetic ASS subtitles never overlap frames.
    - Orientation-aware Bento grids when mixing portrait and landscape cards in diptychs/triptychs.
    """
    is_portrait = height > width
    if is_portrait:
        top_margin = int(height * 0.10)
        bottom_safe = int(height * 0.17)  # 326px on 1920h
        side_margin = int(width * 0.06)
    else:
        top_margin = int(height * 0.105)  # 113px on 1080h (clears top-left diary header at y=48..96)
        bottom_safe = int(height * 0.165)  # 178px on 1080h (keeps bottom <= 902, clearing subtitles)
        side_margin = int(width * 0.065)  # 124px on 1920w

    avail_w = width - 2 * side_margin
    avail_h = height - top_margin - bottom_safe
    gap = max(18, int(width * 0.016))

    effective_cards = max(1, min(num_cards, 3))
    aspects = list(card_aspects) if card_aspects else []

    if style == "gallery_matte" or effective_cards == 1:
        return [(side_margin, top_margin, avail_w, avail_h)]

    if style == "diptych" or effective_cards == 2:
        if len(aspects) == 2 and (aspects[0] < 0.95) != (aspects[1] < 0.95):
            # Asymmetric Magazine Diptych: 1 portrait (38% width) + 1 landscape (62% width), matching full height
            if aspects[0] < 0.95:
                w0 = int((avail_w - gap) * 0.38)
                w1 = avail_w - gap - w0
            else:
                w0 = int((avail_w - gap) * 0.62)
                w1 = avail_w - gap - w0
            return [
                (side_margin, top_margin, w0, avail_h),
                (side_margin + w0 + gap, top_margin, w1, avail_h),
            ]
        if len(aspects) == 2 and aspects[0] < 0.95 and aspects[1] < 0.95:
            # Dual Portrait Diptych: center two well-proportioned portrait cards
            card_w = min((avail_w - gap) // 2, int(avail_h * 0.72))
            total_row_w = card_w * 2 + gap
            start_x = side_margin + (avail_w - total_row_w) // 2
            return [
                (start_x, top_margin, card_w, avail_h),
                (start_x + card_w + gap, top_margin, card_w, avail_h),
            ]
        card_w = (avail_w - gap) // 2
        return [
            (side_margin, top_margin, card_w, avail_h),
            (side_margin + card_w + gap, top_margin, card_w, avail_h),
        ]

    # Triptych / 3-card editorial grid
    if len(aspects) == 3:
        portrait_flags = [a < 0.95 for a in aspects]
        num_portraits = sum(1 for p in portrait_flags if p)
        if num_portraits == 1 and not is_portrait:
            # Magazine Bento Grid: 1 tall Portrait column (40% width) + 2 stacked Landscape cards (60% width)
            p_idx = portrait_flags.index(True)
            l_indices = [idx for idx in range(3) if idx != p_idx]
            col_p_w = int((avail_w - gap) * 0.39)
            col_l_w = avail_w - gap - col_p_w
            row_h = (avail_h - gap) // 2
            boxes_map: dict[int, tuple[int, int, int, int]] = {}
            if p_idx == 0:
                boxes_map[p_idx] = (side_margin, top_margin, col_p_w, avail_h)
                lx = side_margin + col_p_w + gap
                boxes_map[l_indices[0]] = (lx, top_margin, col_l_w, row_h)
                boxes_map[l_indices[1]] = (lx, top_margin + row_h + gap, col_l_w, avail_h - row_h - gap)
            else:
                boxes_map[l_indices[0]] = (side_margin, top_margin, col_l_w, row_h)
                boxes_map[l_indices[1]] = (side_margin, top_margin + row_h + gap, col_l_w, avail_h - row_h - gap)
                px = side_margin + col_l_w + gap
                boxes_map[p_idx] = (px, top_margin, col_p_w, avail_h)
            return [boxes_map[0], boxes_map[1], boxes_map[2]]

    card_w = (avail_w - 2 * gap) // 3
    return [
        (side_margin + i * (card_w + gap), top_margin, card_w, avail_h)
        for i in range(3)
    ]


def compute_stagger_times(
    num_cards: int,
    duration: float,
    beat_offsets: Sequence[float] | None = None,
    default_interval: float = 0.75,
) -> list[float]:
    """Calculate entrance timestamps for each card in a multi-card layout.

    Card 0 always starts at `0.0s`. Subsequent cards snap to musical beats
    within the first 55% of the segment duration so all cards remain visible
    together for the second half of the shot.
    """
    if num_cards <= 1:
        return [0.0]

    max_reveal_window = max(0.6, duration * 0.55)
    step = min(default_interval, max_reveal_window / max(1, num_cards - 1))
    valid_beats = sorted(b for b in (beat_offsets or []) if 0.25 <= b <= max_reveal_window)

    entrances = [0.0]
    for idx in range(1, num_cards):
        target_t = idx * step
        candidates = [b for b in valid_beats if b > entrances[-1] + 0.22 and abs(b - target_t) <= 0.45]
        if candidates:
            chosen = min(candidates, key=lambda b: abs(b - target_t))
        else:
            chosen = min(max_reveal_window, max(entrances[-1] + 0.25, target_t))
        entrances.append(round(float(chosen), 3))
    return entrances


def _prepare_card_assets(
    image_path: Path,
    slot_box: tuple[int, int, int, int],
    canvas_size: tuple[int, int],
    work_dir: Path,
    card_idx: int,
    *,
    fill_slot: bool = False,
    border_style: str = "matte",
) -> dict[str, Any]:
    """Prepare the stationary shadow/border overlay PNG and 2x supersampled inner photo."""
    canvas_w, canvas_h = canvas_size
    slot_x, slot_y, slot_w, slot_h = slot_box
    b_style = str(border_style or "matte").strip().casefold()
    if b_style == "borderless":
        pad = 2
    elif b_style == "cinema":
        pad = max(4, int(min(canvas_w, canvas_h) * 0.004))
    else:
        pad = max(10, int(min(canvas_w, canvas_h) * 0.012))

    with Image.open(image_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img).convert("RGB")
        iw, ih = img.size
        aspect = iw / max(1, ih)

        max_inner_w = max(64, slot_w - 2 * pad)
        max_inner_h = max(64, slot_h - 2 * pad)

        if fill_slot:
            # In multi-card diptych/triptych Bento layouts, fill the allocated slot uniformly
            inner_w = max_inner_w
            inner_h = max_inner_h
        elif aspect >= (max_inner_w / max_inner_h):
            inner_w = max_inner_w
            inner_h = max(64, int(round(inner_w / aspect)))
        else:
            inner_h = max_inner_h
            inner_w = max(64, int(round(inner_h * aspect)))

        # Enforce even dimensions for FFmpeg sub-pixel filter compatibility
        inner_w = (inner_w // 2) * 2
        inner_h = (inner_h // 2) * 2

        card_w = inner_w + 2 * pad
        card_h = inner_h + 2 * pad
        card_x = slot_x + (slot_w - card_w) // 2
        card_y = slot_y + (slot_h - card_h) // 2
        inner_x = card_x + pad
        inner_y = card_y + pad

        # Save 2x supersampled inner image for smooth sub-pixel pan/zoom (with upper-third subject gravity)
        super_w, super_h = inner_w * 2, inner_h * 2
        inner_super = ImageOps.fit(
            img,
            (super_w, super_h),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.38),
        )
        inner_path = work_dir / f"layout_inner_{card_idx}.jpg"
        inner_super.save(inner_path, quality=96)

        # Build ambient blurred backdrop from the first card
        backdrop_path = work_dir / f"layout_backdrop_{card_idx}.jpg"
        if card_idx == 0:
            bg = ImageOps.fit(img, (canvas_w, canvas_h), method=Image.Resampling.BICUBIC)
            bg = bg.filter(ImageFilter.GaussianBlur(radius=42))
            dark_overlay = Image.new("RGB", (canvas_w, canvas_h), (12, 14, 18))
            bg = Image.blend(bg, dark_overlay, alpha=0.78 if b_style == "cinema" else 0.72)
            bg.save(backdrop_path, quality=95)

    # Create RGBA frame overlay with soft drop shadow and transparent inner window
    frame_rgba = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    shadow_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow_layer)
    s_draw.rectangle(
        [card_x + 6, card_y + 10, card_x + card_w + 6, card_y + card_h + 10],
        fill=(0, 0, 0, 175 if b_style == "cinema" else 155),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=16 if b_style == "cinema" else 14))
    frame_rgba = Image.alpha_composite(frame_rgba, shadow_layer)

    f_draw = ImageDraw.Draw(frame_rgba)
    if b_style == "borderless":
        f_draw.rectangle(
            [card_x, card_y, card_x + card_w, card_y + card_h],
            fill=(20, 22, 26, 220),
            outline=(70, 74, 82, 180),
            width=1,
        )
    elif b_style == "cinema":
        # Sleek cinema dark obsidian bezel with subtle muted warm hairline
        f_draw.rectangle(
            [card_x, card_y, card_x + card_w, card_y + card_h],
            fill=(26, 28, 34, 255),
            outline=(92, 86, 74, 210),
            width=1,
        )
    else:
        # Warm museum-ivory matte border (#F6F3EC)
        f_draw.rectangle(
            [card_x, card_y, card_x + card_w, card_y + card_h],
            fill=(246, 243, 236, 255),
            outline=(215, 208, 195, 255),
            width=2,
        )
    # Punch transparent window for the interior moving image
    f_draw.rectangle(
        [inner_x, inner_y, inner_x + inner_w - 1, inner_y + inner_h - 1],
        fill=(0, 0, 0, 0),
    )
    if b_style != "borderless":
        hairline = (110, 102, 84, 190) if b_style == "cinema" else (180, 174, 162, 220)
        f_draw.rectangle(
            [inner_x, inner_y, inner_x + inner_w - 1, inner_y + inner_h - 1],
            outline=hairline,
            width=1,
        )

    frame_path = work_dir / f"layout_frame_{card_idx}.png"
    frame_rgba.save(frame_path)

    return {
        "inner_path": inner_path,
        "frame_path": frame_path,
        "backdrop_path": backdrop_path if card_idx == 0 else None,
        "inner_x": inner_x,
        "inner_y": inner_y,
        "inner_w": inner_w,
        "inner_h": inner_h,
    }


def render_layout_segment(
    media_paths: Sequence[Path],
    output_path: Path,
    *,
    style: str = "gallery_matte",
    duration: float = 4.0,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
    grade_filter: str | None = None,
    beat_offsets: Sequence[float] | None = None,
    stagger_beats: bool = True,
    stagger_interval: float = 0.75,
    zoom_rate: float = 0.05,
    accel: str = "auto",
    crf: int = 14,
    border_style: str = "matte",
) -> Path:
    """Render a layout or multi-card collage clip with 2x supersampled interior motion."""
    if not media_paths:
        raise ValueError("render_layout_segment requires at least one media path")

    cards = list(media_paths)[:3]
    num_cards = len(cards)
    card_aspects: list[float] = []
    for p in cards:
        try:
            with Image.open(p) as im_probe:
                im_upright = ImageOps.exif_transpose(im_probe)
                card_aspects.append(im_upright.width / max(1, im_upright.height))
        except Exception:
            card_aspects.append(1.0)

    boxes = compute_safe_canvas_boxes(
        style, num_cards, width=width, height=height, card_aspects=card_aspects
    )
    entrances = (
        compute_stagger_times(num_cards, duration, beat_offsets=beat_offsets, default_interval=stagger_interval)
        if stagger_beats and num_cards > 1
        else [0.0] * num_cards
    )

    tag = hashlib.sha256(
        f"v3:{[str(p) for p in cards]}:{style}:{border_style}:{duration}:{width}x{height}:{entrances}".encode("utf-8")
    ).hexdigest()[:10]
    work_dir = output_path.parent / f"_layout_work_{tag}"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        prepared = [
            _prepare_card_assets(
                path,
                boxes[i],
                (width, height),
                work_dir,
                i,
                fill_slot=(num_cards > 1),
                border_style=border_style,
            )
            for i, path in enumerate(cards)
        ]

        backdrop_path = prepared[0]["backdrop_path"]
        inputs = ["-loop", "1", "-t", f"{duration:.3f}", "-r", str(fps), "-i", str(backdrop_path)]
        for item in prepared:
            inputs.extend(["-loop", "1", "-t", f"{duration:.3f}", "-r", str(fps), "-i", str(item["inner_path"])])
            inputs.extend(["-loop", "1", "-t", f"{duration:.3f}", "-r", str(fps), "-i", str(item["frame_path"])])

        chains: list[str] = [f"[0:v]scale={width}:{height},setsar=1,format=rgba[bg0]"]
        prev_bg = "[bg0]"

        for i, item in enumerate(prepared):
            inner_idx = 1 + i * 2
            frame_idx = 2 + i * 2
            iw, ih = item["inner_w"], item["inner_h"]
            ix, iy = item["inner_x"], item["inner_y"]
            t_enter = entrances[i]

            # 2x supersampled interior pan/zoom: input is already (iw*2 x ih*2).
            # We scale at 2x resolution per-frame, crop to (iw*2 x ih*2), and Lanczos-downscale to (iw x ih)
            # so every frame has smooth sub-pixel interpolation inside the stationary matte border.
            z_rate = max(0.015, min(float(zoom_rate), 0.12))
            super_iw, super_ih = iw * 2, ih * 2
            direction = 1 if i % 2 == 0 else -1
            if direction > 0:
                scale_w_expr = f"trunc({super_iw}*(1+{z_rate:.4f}*t/{max(0.1, duration):.3f})/2)*2"
                scale_h_expr = f"trunc({super_ih}*(1+{z_rate:.4f}*t/{max(0.1, duration):.3f})/2)*2"
            else:
                scale_w_expr = f"trunc({super_iw}*(1+{z_rate:.4f}*(1-t/{max(0.1, duration):.3f}))/2)*2"
                scale_h_expr = f"trunc({super_ih}*(1+{z_rate:.4f}*(1-t/{max(0.1, duration):.3f}))/2)*2"

            inner_chain = (
                f"[{inner_idx}:v]scale=eval=frame:w='{scale_w_expr}':h='{scale_h_expr}',"
                f"crop={super_iw}:{super_ih}:(iw-ow)/2:(ih-oh)/2,"
                f"scale={iw}:{ih}:flags=lanczos,setsar=1"
            )
            if grade_filter:
                inner_chain += f",{grade_filter}"
            inner_chain += ",format=rgba"
            if t_enter > 0:
                inner_chain += f",fade=t=in:st={t_enter:.3f}:d=0.22:alpha=1"
            inner_chain += f"[inner{i}]"
            chains.append(inner_chain)

            frame_chain = f"[{frame_idx}:v]format=rgba"
            if t_enter > 0:
                frame_chain += f",fade=t=in:st={t_enter:.3f}:d=0.22:alpha=1"
            frame_chain += f"[frame{i}]"
            chains.append(frame_chain)

            enable_expr = f":enable='gte(t,{t_enter:.3f})'" if t_enter > 0 else ""
            chains.append(
                f"{prev_bg}[inner{i}]overlay=x={ix}:y={iy}:format=auto{enable_expr}[tmp{i}]"
            )
            chains.append(
                f"[tmp{i}][frame{i}]overlay=x=0:y=0:format=auto{enable_expr}[bg{i + 1}]"
            )
            prev_bg = f"[bg{i + 1}]"

        chains.append(f"{prev_bg}fps={fps},format=yuv420p[vout]")
        filter_complex = ";".join(chains)

        cmd = [
            "ffmpeg", "-y", "-v", "error",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-t", f"{duration:.3f}",
            *get_encoder_args(accel, crf=crf, is_segment=True),
            "-an",
            str(output_path),
        ]
        subprocess.run(cmd, check=True)  # nosec B603
        return output_path
    finally:
        for child in work_dir.glob("*"):
            try:
                child.unlink()
            except OSError:
                pass
        try:
            work_dir.rmdir()
        except OSError:
            pass


def render_split_screen_segment(
    clip_specs: Sequence[Mapping[str, Any]],
    output_path: Path | str,
    *,
    orientation: str = "horizontal",
    duration: float = 5.0,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
    grade_filter: str | None = None,
    accel: str = "auto",
    crf: int = 18,
    divider_px: int = 6,
    stagger: float = 0.0,
    hdr_tonemap: str = "auto",
) -> Path:
    """Render a live dual-video (or still) split-screen comparison segment.

    - ``orientation="horizontal"``: side-by-side left/right panels (ideal for 16:9).
    - ``orientation="vertical"``: stacked top/bottom panels (ideal for 9:16 Reels).
    - Supports independent ``[start..end]``, ``speed``, HLG->BT.709 tone-mapping,
      optional staggered reveal on panel 2, and crisp uppercase label pills.
    """
    from .conformer import _IMAGE_EXTENSIONS, build_hdr_tonemap_filter, probe_clip_color_transfer

    if len(clip_specs) < 2:
        raise ValueError("render_split_screen_segment requires at least 2 clip specs")

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.0, float(duration))
    div = max(2, int(divider_px))
    if div % 2 != 0:
        div += 1
    is_vert = str(orientation).strip().casefold() in {"vertical", "split_vertical"}

    if is_vert:
        pane_w = width
        pane_h = (height - div) // 2
        pane_h -= pane_h % 2
        p1_x, p1_y = 0, 0
        p2_x, p2_y = 0, pane_h + div
        div_box = f"drawbox=x=0:y={pane_h}:w={width}:h={div}:color=0x0B0E16@1.0:t=fill,drawbox=x=0:y={pane_h + div // 2 - 1}:w={width}:h=2:color=0xE5A93C@0.90:t=fill"
    else:
        pane_w = (width - div) // 2
        pane_w -= pane_w % 2
        pane_h = height
        p1_x, p1_y = 0, 0
        p2_x, p2_y = pane_w + div, 0
        div_box = f"drawbox=x={pane_w}:y=0:w={div}:h={height}:color=0x0B0E16@1.0:t=fill,drawbox=x={pane_w + div // 2 - 1}:y=0:w=2:h={height}:color=0xE5A93C@0.90:t=fill"

    inputs: list[str] = []
    chains: list[str] = [f"color=c=0x0B0E16:s={width}x{height}:d={dur:.3f}:r={fps}[base]"]
    panel_coords = [(p1_x, p1_y), (p2_x, p2_y)]

    for idx in range(2):
        spec = clip_specs[idx]
        src = Path(spec["path"]).resolve()
        start_s = max(0.0, float(spec.get("start", 0.0)))
        speed = max(0.2, min(8.0, float(spec.get("speed", 1.0))))
        is_img = src.suffix.casefold() in _IMAGE_EXTENSIONS

        if is_img:
            inputs.extend(["-loop", "1", "-t", f"{dur:.3f}", "-i", str(src)])
        else:
            if start_s > 0.0:
                inputs.extend(["-ss", f"{start_s:.3f}"])
            inputs.extend(["-i", str(src)])

        vf_parts: list[str] = [f"fps={fps}"]
        if not is_img:
            color_transfer = probe_clip_color_transfer(src)
            hdr_vf = build_hdr_tonemap_filter(color_transfer, mode=hdr_tonemap)
            if hdr_vf:
                vf_parts.append(hdr_vf)
            if abs(speed - 1.0) > 1e-3:
                vf_parts.append(f"setpts=PTS/{speed:.4f}")
        vf_parts.append(f"scale={pane_w}:{pane_h}:force_original_aspect_ratio=increase,crop={pane_w}:{pane_h}")
        if grade_filter and grade_filter != "null":
            vf_parts.append(grade_filter)
        vf_parts.append(f"trim=duration={dur:.3f},setpts=PTS-STARTPTS,format=rgba")
        if idx == 1 and stagger > 0.05:
            vf_parts.append(f"fade=t=in:st={float(stagger):.2f}:d=0.30:alpha=1")
        chains.append(f"[{idx}:v]" + ",".join(vf_parts) + f"[p{idx}]")

    chains.append(f"[base][p0]overlay=x={panel_coords[0][0]}:y={panel_coords[0][1]}:shortest=1[s0]")
    en_p1 = f":enable='gte(t,{float(stagger):.2f})'" if stagger > 0.05 else ""
    chains.append(f"[s0][p1]overlay=x={panel_coords[1][0]}:y={panel_coords[1][1]}:shortest=1{en_p1}[s1]")

    # Draw crisp center divider + optional per-panel label badges
    post_parts: list[str] = [div_box]
    shadow = "shadowcolor=black@0.75:shadowx=1:shadowy=1"
    for idx in range(2):
        lbl = clean_text(clip_specs[idx].get("label") or "").upper()
        if not lbl:
            continue
        px, py = panel_coords[idx]
        fs = 24 if not is_vert else 26
        badge_w = max(140, min(pane_w - 48, len(lbl) * 16 + 38))
        badge_h = 44
        bx = px + 28
        by = py + (116 if idx == 0 and not is_vert else (32 if is_vert else 116))
        t_vis = float(stagger) if idx == 1 and stagger > 0.05 else 0.15
        en_lbl = f":enable='gte(t,{t_vis:.2f})'"
        post_parts.append(f"drawbox=x={bx}:y={by}:w={badge_w}:h={badge_h}:color=0x0B0E16@0.78:t=fill{en_lbl}")
        post_parts.append(f"drawbox=x={bx}:y={by}:w=4:h={badge_h}:color=0xF0B429@0.98:t=fill{en_lbl}")
        post_parts.append(
            f"drawtext=fontfile='{FONT_BOLD}':text='{lbl}':fontsize={fs}:fontcolor=white:{shadow}:"
            f"x={bx + 16}:y={by + 10}{en_lbl}"
        )

    chains.append(f"[s1]{','.join(post_parts)},fps={fps},format=yuv420p[vout]")
    filter_complex = ";".join(chains)

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        "-t", f"{dur:.3f}",
        *get_encoder_args(accel, crf=crf, is_segment=True),
        "-an",
        str(output_path),
    ]
    subprocess.run(cmd, check=True)  # nosec B603
    return output_path
