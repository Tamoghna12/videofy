"""
overlays.py - Kinetic Typography, Progress Bar & Overlays Engine
Supports 9:16 Portrait and 16:9 Landscape layouts with safe string escaping.
"""

import os
import re
from pathlib import Path

if os.name == "nt":
    FONT_BOLD = "C\\:/Windows/Fonts/arialbd.ttf"
    FONT_REG = "C\\:/Windows/Fonts/arial.ttf"
else:
    FONT_BOLD = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
    FONT_REG = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"

# Strip pictographic emojis, variation selectors, and ZWJ sequences that render as
# missing-glyph tofu boxes (`□`) in standard desktop TrueType drawtext fonts.
_UNSUPPORTED_GLYPHS_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE0E-\U0000FE0F"
    "\U0000200D"
    "\U0001F3FB-\U0001F3FF"
    "]+",
    flags=re.UNICODE,
)


def clean_text(s):
    """Sanitize strings for FFmpeg drawtext parameters without broken glyph boxes."""
    if not s:
        return ""
    cleaned = _UNSUPPORTED_GLYPHS_RE.sub("", str(s))
    cleaned = cleaned.replace("'", "’").replace(":", " -").replace("\\", "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def build_timeline_overlays(
    total_duration,
    shot_captions=None,
    intro_title="DISCOVER IRELAND",
    intro_subtitle="WILD ATLANTIC WAY",
    outro_title="TRAVEL MOMENTS",
    outro_subtitle="Save this for your next adventure 📍",
    handle="@travel.moments",
    aspect="9:16",
    black_bars=False,
    suppress_roles=None,
):
    """
    Build FFmpeg drawtext and drawbox filtergraph for 9:16 Portrait or 16:9 Landscape.
    Supports black_bars mode for top and bottom cinematic framing with dedicated text canvases.
    """
    suppressed = {str(r).strip().lower() for r in (suppress_roles or ())}
    filters = []
    is_portrait = (aspect == "9:16")

    if black_bars and is_portrait:
        # =========================================================================
        # CINEMATIC BLACK BARS LAYOUT (Top: h=200px, Bottom: h=240px)
        # =========================================================================
        # 1. Top black matte bar
        filters.append("drawbox=x=0:y=0:w=1080:h=200:color=black@1.0:t=fill")
        # Gold accent hairline at base of top frame
        filters.append("drawbox=x=0:y=198:w=1080:h=2:color=0xE5A93C@0.85:t=fill")
        # Animated top progress bar along the accent line
        filters.append(
            f"drawbox=x=0:y=196:w='1080*(t/{total_duration:.3f})':h=3:color=0xFFD700@1:t=fill"
        )

        # Top Text: Location / Context representing the video journey
        clean_in_title = clean_text(intro_title)
        clean_in_sub = clean_text(intro_subtitle)
        if clean_in_title and "intro" not in suppressed:
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_in_title}':fontsize=32:fontcolor=white:x=(w-text_w)/2:y=72"
            )
        if shot_captions and len(shot_captions) > 0 and "shot" not in suppressed:
            curr_t = 0.0
            for dur, cap in shot_captions:
                c_clean = clean_text(cap)
                c_start = curr_t + 0.3
                c_end = curr_t + dur - 0.3
                if c_end > c_start + 0.4:
                    c_alpha = f"if(between(t,{c_start:.2f},{c_end:.2f}),if(lt(t,{c_start+0.3:.2f}),(t-{c_start:.2f})/0.3,if(gt(t,{c_end-0.3:.2f}),({c_end:.2f}-t)/0.3,1)),0)"
                    filters.append(
                        f"drawtext=fontfile='{FONT_REG}':text='{c_clean}':fontsize=19:fontcolor=0xE5A93C:x=(w-text_w)/2:y=122:alpha='{c_alpha}'"
                    )
                curr_t += dur
        elif "intro" not in suppressed:
            if clean_in_sub:
                filters.append(
                    f"drawtext=fontfile='{FONT_REG}':text='{clean_in_sub}':fontsize=19:fontcolor=0xE5A93C:x=(w-text_w)/2:y=122"
                )

        # 2. Bottom black matte bar (dedicated canvas for kinetic highlighted subtitles)
        filters.append("drawbox=x=0:y=1660:w=1080:h=260:color=black@1.0:t=fill")
        # Gold accent hairline at top of bottom frame
        filters.append("drawbox=x=0:y=1660:w=1080:h=2:color=0xE5A93C@0.85:t=fill")

        # 3. Intro CTA Card (0.4s - 4.2s) centered in visual viewport
        intro_start = 0.4
        intro_end = min(4.5, max(1.0, total_duration - 5.0))
        intro_alpha = f"if(between(t,{intro_start:.2f},{intro_end:.2f}),if(lt(t,{intro_start+0.5:.2f}),(t-{intro_start:.2f})/0.5,if(gt(t,{intro_end-0.5:.2f}),({intro_end}-t)/0.5,1)),0)"
        if clean_in_title and "intro" not in suppressed:
            filters.append(
                f"drawbox=x=120:y=800:w=840:h=220:color=black@0.85:t=fill:enable='between(t,{intro_start:.2f},{intro_end:.2f})'"
            )
            filters.append(
                f"drawbox=x=120:y=800:w=840:h=4:color=0xE5A93C@0.95:t=fill:enable='between(t,{intro_start:.2f},{intro_end:.2f})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_in_title}':fontsize=46:fontcolor=white:x=(w-text_w)/2:y=840:alpha='{intro_alpha}'"
            )
            if clean_in_sub:
                filters.append(
                    f"drawtext=fontfile='{FONT_REG}':text='{clean_in_sub}':fontsize=22:fontcolor=0xE5A93C:x=(w-text_w)/2:y=915:alpha='{intro_alpha}'"
                )

        # 4. Outro CTA Card (final 4.5s) centered in visual viewport
        outro_start = max(0.0, total_duration - 4.5)
        outro_end = max(0.0, total_duration - 0.2)
        outro_alpha = f"if(between(t,{outro_start:.2f},{outro_end:.2f}),if(lt(t,{outro_start+0.5:.2f}),(t-{outro_start:.2f})/0.5,if(gt(t,{outro_end-0.5:.2f}),({outro_end}-t)/0.5,1)),0)"
        clean_out_title = clean_text(outro_title)
        clean_out_sub = clean_text(outro_subtitle)

        if clean_out_title and "outro" not in suppressed:
            filters.append(
                f"drawbox=x=120:y=800:w=840:h=220:color=black@0.85:t=fill:enable='between(t,{outro_start:.2f},{total_duration:.2f})'"
            )
            filters.append(
                f"drawbox=x=120:y=800:w=840:h=4:color=0xE5A93C@0.95:t=fill:enable='between(t,{outro_start:.2f},{total_duration:.2f})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_out_title}':fontsize=46:fontcolor=white:x=(w-text_w)/2:y=840:alpha='{outro_alpha}'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{clean_out_sub}':fontsize=22:fontcolor=0xE5A93C:x=(w-text_w)/2:y=915:alpha='{outro_alpha}'"
            )

        return ",".join(filters)

    if black_bars and not is_portrait:
        # =========================================================================
        # CINEMATIC 16:9 LANDSCAPE BLACK BARS LAYOUT (Top: h=120px, Bottom: h=140px)
        # =========================================================================
        # 1. Top black matte bar
        filters.append("drawbox=x=0:y=0:w=1920:h=120:color=black@1.0:t=fill")
        # Gold accent hairline at base of top frame
        filters.append("drawbox=x=0:y=118:w=1920:h=2:color=0xE5A93C@0.85:t=fill")
        # Animated top progress bar along the accent line
        filters.append(
            f"drawbox=x=0:y=116:w='1920*(t/{total_duration:.3f})':h=3:color=0xFFD700@1:t=fill"
        )

        # Top Text: Location / Context representing the video journey
        clean_in_title = clean_text(intro_title)
        clean_in_sub = clean_text(intro_subtitle)
        if clean_in_title and "intro" not in suppressed:
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_in_title}':fontsize=28:fontcolor=white:x=(w-text_w)/2:y=38"
            )
        if shot_captions and len(shot_captions) > 0 and "shot" not in suppressed:
            curr_t = 0.0
            for dur, cap in shot_captions:
                c_clean = clean_text(cap)
                c_start = curr_t + 0.3
                c_end = curr_t + dur - 0.3
                if c_end > c_start + 0.4:
                    c_alpha = f"if(between(t,{c_start:.2f},{c_end:.2f}),if(lt(t,{c_start+0.3:.2f}),(t-{c_start:.2f})/0.3,if(gt(t,{c_end-0.3:.2f}),({c_end:.2f}-t)/0.3,1)),0)"
                    filters.append(
                        f"drawtext=fontfile='{FONT_REG}':text='{c_clean}':fontsize=17:fontcolor=0xE5A93C:x=(w-text_w)/2:y=76:alpha='{c_alpha}'"
                    )
                curr_t += dur
        elif "intro" not in suppressed:
            if clean_in_sub:
                filters.append(
                    f"drawtext=fontfile='{FONT_REG}':text='{clean_in_sub}':fontsize=17:fontcolor=0xE5A93C:x=(w-text_w)/2:y=76"
                )

        # 2. Bottom black matte bar (dedicated canvas for kinetic highlighted subtitles)
        filters.append("drawbox=x=0:y=940:w=1920:h=140:color=black@1.0:t=fill")
        # Gold accent hairline at top of bottom frame
        filters.append("drawbox=x=0:y=940:w=1920:h=2:color=0xE5A93C@0.85:t=fill")

        # 3. Intro CTA Card (0.4s - 4.2s) centered in visual viewport
        intro_start = 0.4
        intro_end = min(4.5, max(1.0, total_duration - 5.0))
        intro_alpha = f"if(between(t,{intro_start:.2f},{intro_end:.2f}),if(lt(t,{intro_start+0.5:.2f}),(t-{intro_start:.2f})/0.5,if(gt(t,{intro_end-0.5:.2f}),({intro_end}-t)/0.5,1)),0)"
        if clean_in_title and "intro" not in suppressed:
            filters.append(
                f"drawbox=x=560:y=450:w=800:h=180:color=black@0.85:t=fill:enable='between(t,{intro_start:.2f},{intro_end:.2f})'"
            )
            filters.append(
                f"drawbox=x=560:y=450:w=800:h=4:color=0xE5A93C@0.95:t=fill:enable='between(t,{intro_start:.2f},{intro_end:.2f})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_in_title}':fontsize=38:fontcolor=white:x=(w-text_w)/2:y=488:alpha='{intro_alpha}'"
            )
            if clean_in_sub:
                filters.append(
                    f"drawtext=fontfile='{FONT_REG}':text='{clean_in_sub}':fontsize=19:fontcolor=0xE5A93C:x=(w-text_w)/2:y=548:alpha='{intro_alpha}'"
                )

        # 4. Outro CTA Card (final 4.5s) centered in visual viewport
        outro_start = max(0.0, total_duration - 4.5)
        outro_end = max(0.0, total_duration - 0.2)
        outro_alpha = f"if(between(t,{outro_start:.2f},{outro_end:.2f}),if(lt(t,{outro_start+0.5:.2f}),(t-{outro_start:.2f})/0.5,if(gt(t,{outro_end-0.5:.2f}),({outro_end}-t)/0.5,1)),0)"
        clean_out_title = clean_text(outro_title)
        clean_out_sub = clean_text(outro_subtitle)

        if clean_out_title and "outro" not in suppressed:
            filters.append(
                f"drawbox=x=560:y=450:w=800:h=180:color=black@0.85:t=fill:enable='between(t,{outro_start:.2f},{outro_end:.2f})'"
            )
            filters.append(
                f"drawbox=x=560:y=450:w=800:h=4:color=0xE5A93C@0.95:t=fill:enable='between(t,{outro_start:.2f},{outro_end:.2f})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_out_title}':fontsize=38:fontcolor=white:x=(w-text_w)/2:y=488:alpha='{outro_alpha}'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{clean_out_sub}':fontsize=19:fontcolor=0xE5A93C:x=(w-text_w)/2:y=548:alpha='{outro_alpha}'"
            )

        return ",".join(filters)

    # Standard full-bleed layout
    pw = 1080 if is_portrait else 1920
    ph = 8 if is_portrait else 6
    filters.append(
        f"drawbox=x=0:y=0:w='{pw}*(t/{total_duration:.3f})':h={ph}:color=0xE5A93C@1:t=fill"
    )

    # 2. Intro Card (0.4s - 4.0s)
    intro_start = 0.4
    intro_end = 4.0
    intro_alpha = f"if(between(t,{intro_start},{intro_end}),if(lt(t,{intro_start+0.4}),(t-{intro_start})/0.4,if(gt(t,{intro_end-0.4}),({intro_end}-t)/0.4,1)),0)"
    
    clean_in_title = clean_text(intro_title)
    clean_in_sub = clean_text(intro_subtitle)

    if "intro" not in suppressed:
        if is_portrait:
            filters.append(
                f"drawbox=x=120:y=360:w=840:h=180:color=black@0.65:t=fill:enable='between(t,{intro_start},{intro_end})'"
            )
            filters.append(
                f"drawbox=x=115:y=360:w=6:h=180:color=0xE5A93C@0.95:t=fill:enable='between(t,{intro_start},{intro_end})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_in_title}':fontsize=48:fontcolor=white:x=150:y=390:alpha='{intro_alpha}'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{clean_in_sub}':fontsize=22:fontcolor=0xE0E0E0:x=152:y=465:alpha='{intro_alpha}'"
            )
        else:
            # Landscape: Lower-left position
            filters.append(
                f"drawbox=x=100:y=720:w=720:h=150:color=black@0.65:t=fill:enable='between(t,{intro_start},{intro_end})'"
            )
            filters.append(
                f"drawbox=x=95:y=720:w=5:h=150:color=0xE5A93C@0.95:t=fill:enable='between(t,{intro_start},{intro_end})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_in_title}':fontsize=46:fontcolor=white:x=125:y=745:alpha='{intro_alpha}'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{clean_in_sub}':fontsize=24:fontcolor=0xE0E0E0:x=127:y=808:alpha='{intro_alpha}'"
            )

    # 3. Lower-third captions
    if shot_captions and "shot" not in suppressed:
        curr_time = 0.0
        for dur, caption in shot_captions:
            if caption:
                c_clean = clean_text(caption)
                cap_start = curr_time + 0.3
                cap_end = curr_time + dur - 0.3
                if cap_end > cap_start + 0.6:
                    cap_alpha = f"if(between(t,{cap_start:.2f},{cap_end:.2f}),if(lt(t,{cap_start+0.3:.2f}),(t-{cap_start:.2f})/0.3,if(gt(t,{cap_end-0.3:.2f}),({cap_end:.2f}-t)/0.3,1)),0)"
                    if is_portrait:
                        filters.append(
                            f"drawbox=x=80:y=1640:w=920:h=90:color=black@0.60:t=fill:enable='between(t,{cap_start:.2f},{cap_end:.2f})'"
                        )
                        filters.append(
                            f"drawtext=fontfile='{FONT_BOLD}':text='{c_clean}':fontsize=28:fontcolor=white:x=(w-text_w)/2:y=1672:alpha='{cap_alpha}'"
                        )
                    else:
                        filters.append(
                            f"drawbox=x=(w-1050)/2:y=950:w=1050:h=56:color=black@0.60:t=fill:enable='between(t,{cap_start:.2f},{cap_end:.2f})'"
                        )
                        filters.append(
                            f"drawtext=fontfile='{FONT_BOLD}':text='{c_clean}':fontsize=26:fontcolor=white:x=(w-text_w)/2:y=965:alpha='{cap_alpha}'"
                        )
            curr_time += dur

    # 4. Outro CTA Card (final 4.0s)
    outro_start = max(0.0, total_duration - 4.0)
    outro_alpha = f"if(between(t,{outro_start:.2f},{total_duration:.2f}),if(lt(t,{outro_start+0.4:.2f}),(t-{outro_start:.2f})/0.4,1),0)"
    clean_out_title = clean_text(outro_title)
    clean_out_sub = clean_text(outro_subtitle)

    if "outro" not in suppressed:
        if is_portrait:
            filters.append(
                f"drawbox=x=120:y=770:w=840:h=240:color=black@0.75:t=fill:enable='between(t,{outro_start:.2f},{total_duration:.2f})'"
            )
            filters.append(
                f"drawbox=x=120:y=770:w=840:h=4:color=0xE5A93C@0.95:t=fill:enable='between(t,{outro_start:.2f},{total_duration:.2f})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_out_title}':fontsize=50:fontcolor=white:x=(w-text_w)/2:y=805:alpha='{outro_alpha}'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{clean_out_sub}':fontsize=26:fontcolor=0xE5A93C:x=(w-text_w)/2:y=885:alpha='{outro_alpha}'"
            )
        else:
            filters.append(
                f"drawbox=x=(w-760)/2:y=(h-180)/2:w=760:h=180:color=black@0.75:t=fill:enable='between(t,{outro_start:.2f},{total_duration:.2f})'"
            )
            filters.append(
                f"drawbox=x=(w-760)/2:y=(h-180)/2:w=760:h=4:color=0xE5A93C@0.95:t=fill:enable='between(t,{outro_start:.2f},{total_duration:.2f})'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{clean_out_title}':fontsize=46:fontcolor=white:x=(w-text_w)/2:y=485:alpha='{outro_alpha}'"
            )
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{clean_out_sub}':fontsize=26:fontcolor=0xE5A93C:x=(w-text_w)/2:y=555:alpha='{outro_alpha}'"
            )

    # 5. Watermark Handle
    if handle:
        clean_h = clean_text(handle)
        hy = 1820 if is_portrait else 1030
        hx = 80 if is_portrait else 100
        filters.append(
            f"drawtext=fontfile='{FONT_REG}':text='{clean_h}':fontsize=22:fontcolor=white@0.6:x={hx}:y={hy}"
        )

    return ",".join(filters) if filters else "null"


if os.name == "nt":
    FONT_DIARY_TITLE = "C\\:/Windows/Fonts/georgiai.ttf"
    FONT_DIARY_TAG = "C\\:/Windows/Fonts/seguisb.ttf"
    FONT_DIARY_LIGHT = "C\\:/Windows/Fonts/segoeuil.ttf"
else:
    FONT_DIARY_TITLE = "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf"
    FONT_DIARY_TAG = FONT_BOLD
    FONT_DIARY_LIGHT = FONT_REG


def _fade_alpha(start, end, fade=0.5, peak=1.0):
    return (
        f"if(between(t,{start:.2f},{end:.2f}),"
        f"{peak:.2f}*min(1,min((t-{start:.2f})/{fade:.2f},({end:.2f}-t)/{fade:.2f})),0)"
    )


def build_diary_overlays(
    total_duration,
    shot_tags=None,
    title="",
    subtitle="",
    outro_title="",
    handle="",
    aspect="16:9",
    black_bars=False,
    suppress_roles=None,
):
    """Full-bleed or letterboxed "travel diary" overlay layer with contrast-safe scrims/pills.

    Draws:
      * optional sleek cinema scope letterbox bars when ``black_bars=True``,
      * an opening serif-italic title with a semi-bold subtitle over a soft feathered scrim,
      * a compact translucent-pill place + date tag in the top-left corner on location changes,
      * a darkened closing end-card with outro title + handle over the final seconds.

    ``shot_tags``: iterable of ``(timeline_start, duration, place, date_label)``.
    """
    suppressed = {str(r).strip().lower() for r in (suppress_roles or ())}
    is_portrait = aspect == "9:16"
    shadow = "shadowcolor=black@0.72:shadowx=2:shadowy=2"
    filters = []

    if black_bars:
        if is_portrait:
            # Sleek 9:16 top/bottom mattes leaving 1360px center frame (clear of 10%/17% layout margins)
            filters.append("drawbox=x=0:y=0:w=1080:h=160:color=black@1.0:t=fill")
            filters.append("drawbox=x=0:y=160:w=1080:h=1:color=0xE5A93C@0.45:t=fill")
            filters.append("drawbox=x=0:y=1640:w=1080:h=280:color=black@1.0:t=fill")
            filters.append("drawbox=x=0:y=1640:w=1080:h=1:color=0xE5A93C@0.45:t=fill")
        else:
            # 16:9 (~2.20:1) cinema scope mattes: top=92px, bottom=104px (never touches collage boxes y=113..902)
            filters.append("drawbox=x=0:y=0:w=1920:h=92:color=black@1.0:t=fill")
            filters.append("drawbox=x=0:y=92:w=1920:h=1:color=0xE5A93C@0.40:t=fill")
            filters.append("drawbox=x=0:y=976:w=1920:h=104:color=black@1.0:t=fill")
            filters.append("drawbox=x=0:y=976:w=1920:h=1:color=0xE5A93C@0.40:t=fill")

    t_title = clean_text(title)
    t_sub = clean_text(subtitle)
    t_outro = clean_text(outro_title) or t_title
    title_size, sub_size = (112, 36) if is_portrait else (104, 34)
    title_y = "(h/2)-150" if is_portrait else "(h/2)-112"
    sub_y = "(h/2)-6" if is_portrait else "(h/2)+20"
    if (t_title or t_sub) and "intro" not in suppressed:
        band_y = "(h/2)-215" if is_portrait else "(h/2)-170"
        band_h = 295 if is_portrait else 265
        outer_y = "(h/2)-255" if is_portrait else "(h/2)-210"
        outer_h = 375 if is_portrait else 345
        filters.append(
            f"drawbox=x=0:y={outer_y}:w=iw:h={outer_h}:color=black@0.15:t=fill:"
            f"enable='between(t,0.60,4.80)'"
        )
        filters.append(
            f"drawbox=x=0:y={band_y}:w=iw:h={band_h}:color=black@0.28:t=fill:"
            f"enable='between(t,0.60,4.80)'"
        )
    if t_title and "intro" not in suppressed:
        a = _fade_alpha(0.6, 4.8, 0.7)
        filters.append(
            f"drawtext=fontfile='{FONT_DIARY_TITLE}':text='{t_title}':fontsize={title_size}:"
            f"fontcolor=white:{shadow}:x=(w-text_w)/2:y={title_y}:alpha='{a}'"
        )
    if t_sub and "intro" not in suppressed:
        a = _fade_alpha(1.0, 4.8, 0.7, 0.96)
        filters.append(
            f"drawtext=fontfile='{FONT_DIARY_TAG}':text='{t_sub}':fontsize={sub_size}:"
            f"fontcolor=0xF3EAD8:{shadow}:x=(w-text_w)/2:y={sub_y}:alpha='{a}'"
        )

    tag_x = 72 if is_portrait else 96
    tag_y = (52 if black_bars else 140) if is_portrait else (18 if black_bars else 30)
    last_place = None
    for start, dur, place, date_label in (shot_tags or []) if "shot" not in suppressed else ():
        place_c = clean_text(place or "")
        if not place_c or place_c == last_place:
            continue
        last_place = place_c
        t0 = max(5.2, float(start) + 0.35) if float(start) < 5.0 else float(start) + 0.35
        t1 = min(float(start) + float(dur) - 0.3, t0 + 3.8)
        if t1 - t0 < 1.2:
            continue
        date_c = clean_text(date_label or "")
        max_chars = max(len(place_c), len(date_c))
        pill_w = max(240, min(860, max_chars * 15 + 48))
        pill_h = 66 if (black_bars and date_c) else (78 if date_c else 48)
        a = _fade_alpha(t0, t1, 0.40)
        if not black_bars:
            filters.append(
                f"drawbox=x={tag_x - 16}:y={tag_y - 10}:w={pill_w}:h={pill_h}:color=black@0.46:t=fill:"
                f"enable='between(t,{t0 + 0.05:.2f},{t1 - 0.05:.2f})'"
            )
        filters.append(
            f"drawbox=x={tag_x}:y={tag_y}:w=40:h=2:color=0xE5A93C@0.92:t=fill:"
            f"enable='between(t,{t0 + 0.1:.2f},{t1 - 0.1:.2f})'"
        )
        filters.append(
            f"drawtext=fontfile='{FONT_DIARY_TAG}':text='{place_c}':fontsize={22 if black_bars else 26}:fontcolor=white:{shadow}:"
            f"x={tag_x}:y={tag_y + 8}:alpha='{a}'"
        )
        if date_c:
            a2 = _fade_alpha(t0 + 0.15, t1, 0.40, 0.90)
            filters.append(
                f"drawtext=fontfile='{FONT_DIARY_LIGHT}':text='{date_c}':fontsize={18 if black_bars else 20}:fontcolor=white:{shadow}:"
                f"x={tag_x}:y={tag_y + (34 if black_bars else 42)}:alpha='{a2}'"
            )

    out_start = max(0.0, total_duration - 4.2)
    out_end = max(out_start + 0.5, total_duration - 0.6)
    if (t_outro or handle) and "outro" not in suppressed:
        filters.append(
            f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.56:t=fill:"
            f"enable='between(t,{out_start:.2f},{total_duration:.2f})'"
        )
    if t_outro and "outro" not in suppressed:
        a = _fade_alpha(out_start, out_end, 0.6)
        filters.append(
            f"drawtext=fontfile='{FONT_DIARY_TITLE}':text='{t_outro}':fontsize={int(title_size * 0.62)}:"
            f"fontcolor=white:{shadow}:x=(w-text_w)/2:y=(h/2)-60:alpha='{a}'"
        )
    if handle and "outro" not in suppressed:
        a = _fade_alpha(out_start + 0.3, out_end, 0.6, 0.95)
        filters.append(
            f"drawtext=fontfile='{FONT_DIARY_LIGHT}':text='{clean_text(handle)}':fontsize=28:"
            f"fontcolor=white:{shadow}:x=(w-text_w)/2:y=(h/2)+20:alpha='{a}'"
        )

    return ",".join(filters) if filters else "null"


# =============================================================================
# VIRAL TRAVEL-VLOG RETENTION MECHANICS:
# 1. Chapter Progress HUD (`slots` unlocking strip | `counter` telemetry bar)
# 2. Kinetic Callout Badges & Stat Pop-Ups (`callout` / `callouts`)
# =============================================================================

PROGRESS_HUD_STYLES = frozenset({"slots", "counter"})
CALLOUT_POSITIONS = frozenset({"top_right", "bottom_left", "bottom_right", "top_left"})
CALLOUT_ACCENT_HEX = {
    "gold": "0xF0B429",
    "emerald": "0x22C55E",
    "coral": "0xF97316",
    "cyan": "0x38BDF8",
}


def normalize_progress_hud_config(raw) -> dict | None:
    """Normalize recipe-level ``progress_hud`` into a canonical dict or ``None``."""
    if not raw:
        return None
    if raw is True:
        return {"enabled": True, "style": "slots", "label": "STOP"}
    if isinstance(raw, str):
        style = raw.strip().casefold()
        if style in {"off", "none", "false"}:
            return None
        if style not in PROGRESS_HUD_STYLES:
            raise ValueError(f"Unsupported progress_hud style '{style}'. Choose from {sorted(PROGRESS_HUD_STYLES)}")
        return {"enabled": True, "style": style, "label": "STOP"}
    if isinstance(raw, dict):
        if raw.get("enabled") is False:
            return None
        style = str(raw.get("style", "slots")).strip().casefold()
        if style not in PROGRESS_HUD_STYLES:
            raise ValueError(f"Unsupported progress_hud style '{style}'. Choose from {sorted(PROGRESS_HUD_STYLES)}")
        return {
            "enabled": True,
            "style": style,
            "label": clean_text(raw.get("label") or "STOP").upper() or "STOP",
        }
    raise ValueError("progress_hud must be a boolean, style string ('slots' | 'counter'), or mapping")


def _extract_hud_chapters(shot_tags, total_duration: float) -> list[tuple[float, float, str]]:
    """Group consecutive shots sharing the same place into ordered chapter intervals."""
    chapters: list[tuple[float, float, str]] = []
    for start, dur, place, _date in (shot_tags or []):
        st = max(0.0, float(start))
        en = min(float(total_duration), st + max(0.2, float(dur)))
        label = clean_text(place or "") or f"STOP {len(chapters) + 1:02d}"
        if chapters and chapters[-1][2] == label:
            prev_st, prev_en, prev_lbl = chapters[-1]
            chapters[-1] = (prev_st, max(prev_en, en), prev_lbl)
        else:
            chapters.append((st, en, label))
    return chapters


def build_progress_hud_overlay(
    total_duration: float,
    shot_tags=None,
    *,
    aspect: str = "16:9",
    black_bars: bool = False,
    config=None,
) -> str:
    """Build a top-right Chapter Progress HUD (``slots`` or ``counter``) without colliding with diary tags."""
    hud = normalize_progress_hud_config(config)
    if not hud or total_duration <= 0.5:
        return "null"

    chapters = _extract_hud_chapters(shot_tags, total_duration)
    if not chapters:
        return "null"

    is_portrait = aspect == "9:16"
    canvas_w = 1080 if is_portrait else 1920
    margin_r = 44 if is_portrait else 64
    hud_y = (34 if black_bars else 52) if is_portrait else (20 if black_bars else 34)
    total_n = len(chapters)
    hud_end = max(1.0, float(total_duration) - 4.3)
    shadow = "shadowcolor=black@0.75:shadowx=1:shadowy=1"
    filters: list[str] = []

    if hud["style"] == "counter":
        pill_w = 216 if is_portrait else 244
        pill_h = 52
        pill_x = canvas_w - margin_r - pill_w
        if not black_bars:
            filters.append(
                f"drawbox=x={pill_x}:y={hud_y}:w={pill_w}:h={pill_h}:color=0x0B0E16@0.74:t=fill:"
                f"enable='between(t,0.40,{hud_end:.2f})'"
            )
            filters.append(
                f"drawbox=x={pill_x}:y={hud_y}:w=3:h={pill_h}:color=0xF0B429@0.95:t=fill:"
                f"enable='between(t,0.40,{hud_end:.2f})'"
            )
        bar_x = pill_x + 14
        bar_y = hud_y + pill_h - 10
        bar_w = pill_w - 28
        filters.append(
            f"drawbox=x={bar_x}:y={bar_y}:w={bar_w}:h=4:color=white@0.20:t=fill:"
            f"enable='between(t,0.40,{hud_end:.2f})'"
        )
        filters.append(
            f"drawbox=x={bar_x}:y={bar_y}:w='{bar_w}*min(1,t/{max(0.5, total_duration):.3f})':h=4:"
            f"color=0xF0B429@0.98:t=fill:enable='between(t,0.40,{hud_end:.2f})'"
        )
        for idx, (st, en, _lbl) in enumerate(chapters):
            t0 = max(0.40, st)
            t1 = min(hud_end, en)
            if t1 <= t0 + 0.05:
                continue
            counter_txt = clean_text(f"{hud['label']} {idx + 1:02d}/{total_n:02d}")
            filters.append(
                f"drawtext=fontfile='{FONT_BOLD}':text='{counter_txt}':fontsize={18 if is_portrait else 20}:"
                f"fontcolor=0xF0B429:{shadow}:x={pill_x + 14}:y={hud_y + 10}:"
                f"enable='between(t,{t0:.2f},{t1:.2f})'"
            )
        return ",".join(filters) if filters else "null"

    # Default style: "slots" (unlocking chapter pills inspired by Top Challenger HUD)
    visible_n = min(total_n, 10)
    slot_w = 20 if is_portrait else 24
    slot_gap = 6
    slots_total_w = visible_n * slot_w + max(0, visible_n - 1) * slot_gap
    pill_w = max(176, slots_total_w + 28)
    pill_h = 48
    pill_x = canvas_w - margin_r - pill_w
    slots_x0 = pill_x + 14
    slots_y = hud_y + 30

    if not black_bars:
        filters.append(
            f"drawbox=x={pill_x}:y={hud_y}:w={pill_w}:h={pill_h}:color=0x0B0E16@0.72:t=fill:"
            f"enable='between(t,0.40,{hud_end:.2f})'"
        )
    # Render locked/active/completed state for each chapter slot
    for s_idx in range(visible_n):
        ch_idx = int(s_idx * total_n / visible_n)
        st, en, _lbl = chapters[ch_idx]
        sx = slots_x0 + s_idx * (slot_w + slot_gap)
        # Base locked slot
        filters.append(
            f"drawbox=x={sx}:y={slots_y}:w={slot_w}:h=7:color=white@0.22:t=fill:"
            f"enable='between(t,0.40,{hud_end:.2f})'"
        )
        # Active bright film-gold slot
        t0 = max(0.40, st)
        t1 = min(hud_end, en)
        if t1 > t0 + 0.05:
            filters.append(
                f"drawbox=x={sx}:y={slots_y - 1}:w={slot_w}:h=9:color=0xF0B429@1.0:t=fill:"
                f"enable='between(t,{t0:.2f},{t1:.2f})'"
            )
        # Completed emerald-tinted slot after active window
        if t1 < hud_end - 0.05:
            filters.append(
                f"drawbox=x={sx}:y={slots_y}:w={slot_w}:h=7:color=0x22C55E@0.85:t=fill:"
                f"enable='between(t,{t1:.2f},{hud_end:.2f})'"
            )

    for idx, (st, en, _lbl) in enumerate(chapters):
        t0 = max(0.40, st)
        t1 = min(hud_end, en)
        if t1 <= t0 + 0.05:
            continue
        counter_txt = clean_text(f"{hud['label']} {idx + 1:02d}/{total_n:02d}")
        filters.append(
            f"drawtext=fontfile='{FONT_BOLD}':text='{counter_txt}':fontsize={15 if is_portrait else 16}:"
            f"fontcolor=0xF3EAD8:{shadow}:x={slots_x0}:y={hud_y + 7}:"
            f"enable='between(t,{t0:.2f},{t1:.2f})'"
        )

    return ",".join(filters) if filters else "null"


def normalize_shot_callouts(shot) -> list[dict]:
    """Extract and validate kinetic ``callout`` / ``callouts`` entries from a shot dict."""
    if not isinstance(shot, dict):
        return []
    raw_items: list = []
    if shot.get("callout") is not None:
        raw_items.append(shot["callout"])
    if shot.get("callouts") is not None:
        raw_list = shot["callouts"]
        if not isinstance(raw_list, list):
            raise ValueError("shot.callouts must be a list of callout strings or mappings")
        raw_items.extend(raw_list)

    out: list[dict] = []
    for item in raw_items:
        if isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            out.append(
                {
                    "text": text,
                    "subtext": "",
                    "position": "bottom_right",
                    "accent": "gold",
                    "start_offset": 0.8,
                    "duration": 3.4,
                }
            )
        elif isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            if not text:
                raise ValueError("callout mapping requires non-empty 'text'")
            pos = str(item.get("position") or "bottom_right").strip().casefold()
            if pos not in CALLOUT_POSITIONS:
                raise ValueError(f"Unsupported callout position '{pos}'. Choose from {sorted(CALLOUT_POSITIONS)}")
            accent = str(item.get("accent") or "gold").strip().casefold()
            if accent not in CALLOUT_ACCENT_HEX:
                raise ValueError(f"Unsupported callout accent '{accent}'. Choose from {sorted(CALLOUT_ACCENT_HEX)}")
            start_off = max(0.0, float(item.get("start_offset", 0.8)))
            dur = max(0.8, float(item.get("duration", 3.4)))
            out.append(
                {
                    "text": text,
                    "subtext": str(item.get("subtext") or "").strip(),
                    "position": pos,
                    "accent": accent,
                    "start_offset": start_off,
                    "duration": dur,
                }
            )
        else:
            raise ValueError("Each callout must be a string or mapping")
    return out


def build_kinetic_callouts_overlay(
    callout_events: list[dict],
    *,
    aspect: str = "16:9",
    black_bars: bool = False,
) -> str:
    """Render sleek dark-obsidian stat/fact callout badges synced to shot timelines."""
    if not callout_events:
        return "null"

    is_portrait = aspect == "9:16"
    canvas_w = 1080 if is_portrait else 1920
    canvas_h = 1920 if is_portrait else 1080
    shadow = "shadowcolor=black@0.75:shadowx=2:shadowy=2"
    filters: list[str] = []

    for ev in callout_events:
        text_c = clean_text(ev.get("text") or "").upper()
        if not text_c:
            continue
        sub_c = clean_text(ev.get("subtext") or "")
        t0 = max(0.1, float(ev["start"]))
        t1 = max(t0 + 0.8, t0 + float(ev.get("duration", 3.4)))
        pos = str(ev.get("position") or "bottom_right")
        accent_hex = CALLOUT_ACCENT_HEX.get(str(ev.get("accent") or "gold"), "0xF0B429")

        title_fs = 24 if is_portrait else 26
        sub_fs = 16 if is_portrait else 18
        max_chars = max(len(text_c), int(len(sub_c) * 0.72))
        card_w = max(260, min(680 if not is_portrait else 560, max_chars * (15 if is_portrait else 16) + 56))
        card_h = 84 if sub_c else 56

        # Safe margins avoiding cinema bars, Progress HUD (top-right), and ASS subtitles (bottom center)
        margin_x = 48 if is_portrait else 76
        top_safe = (204 if black_bars else 130) if is_portrait else (120 if black_bars else 106)
        bot_safe = (360 if black_bars else 310) if is_portrait else (210 if black_bars else 186)

        if pos == "top_left":
            cx, cy = margin_x, top_safe
        elif pos == "top_right":
            cx, cy = canvas_w - margin_x - card_w, top_safe
        elif pos == "bottom_left":
            cx, cy = margin_x, canvas_h - bot_safe - card_h
        else:  # bottom_right
            cx, cy = canvas_w - margin_x - card_w, canvas_h - bot_safe - card_h

        a_main = _fade_alpha(t0, t1, 0.30, 1.0)
        filters.append(
            f"drawbox=x={cx}:y={cy}:w={card_w}:h={card_h}:color=0x0B0E16@0.78:t=fill:"
            f"enable='between(t,{t0 + 0.04:.2f},{t1 - 0.04:.2f})'"
        )
        filters.append(
            f"drawbox=x={cx}:y={cy}:w=5:h={card_h}:color={accent_hex}@0.98:t=fill:"
            f"enable='between(t,{t0 + 0.04:.2f},{t1 - 0.04:.2f})'"
        )
        filters.append(
            f"drawtext=fontfile='{FONT_BOLD}':text='{text_c}':fontsize={title_fs}:"
            f"fontcolor=white:{shadow}:x={cx + 20}:y={cy + (14 if sub_c else 15)}:alpha='{a_main}'"
        )
        if sub_c:
            a_sub = _fade_alpha(t0 + 0.12, t1, 0.30, 0.92)
            filters.append(
                f"drawtext=fontfile='{FONT_REG}':text='{sub_c}':fontsize={sub_fs}:"
                f"fontcolor={accent_hex}:{shadow}:x={cx + 20}:y={cy + 48}:alpha='{a_sub}'"
            )

    return ",".join(filters) if filters else "null"
