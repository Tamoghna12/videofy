#!/usr/bin/env python3
"""
generate_bali_day2_slides.py - Generates 16:9 fine-art gallery photo slides for Bali Day 2 (Nusa Penida) Hybrid Documentary.
Features:
- Tone-matched ambient blurred background (dimmed to 24% luminance)
- Pure white 10px fine-art card border
- Multi-stage realistic soft drop shadow
- Lower-third negative space clearance (170px) for kinetic gold ASS subtitles
- Subtle photo tone enhancement (gentle shadow lift, highlight recovery, selective vibrance)
- Zero duplicate photos across the entire story
"""

from pathlib import Path
from PIL import Image, ImageOps, ImageFilter
import numpy as np

PHOTO_DIR = Path("D:/Bali/day2/photos")
STAGED_DIR = Path("D:/Bali/day2/output/_staged_slides")

# Exactly 26 curated unique photos for the 5-act narrative
SLIDE_SPECS = [
    # Act I: Morning Departure & Fast Boat Crossing (07:08 - 09:11)
    {
        "file": "20261021_070830.jpg",
        "act": "Act I",
        "place": "SANUR // MORNING DEPARTURE",
        "caption": "Sanur Harbor Espresso & Early Light",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_084530.jpg",
        "act": "Act I",
        "place": "BADUNG STRAIT // FAST BOAT",
        "caption": "Speedboat Crossing the Sapphire Strait",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_084625.jpg",
        "act": "Act I",
        "place": "NUSA PENIDA // HARBOR ARRIVAL",
        "caption": "Parents on the Ocean Pier • Sunny Horizons",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_084707.jpg",
        "act": "Act I",
        "place": "NUSA PENIDA // HARBOR ARRIVAL",
        "caption": "Straw Hats & Coastal Breeze on the Pier",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_084810.jpg",
        "act": "Act I",
        "place": "NUSA PENIDA // YELLOW FAST BOATS",
        "caption": "Mother Smiling by the Island Ferry",
        "date": "21 OCT 2026",
    },

    # Act II: Angel's Billabong & Broken Beach (10:16 - 10:58)
    {
        "file": "20261021_102112.jpg",
        "act": "Act II",
        "place": "ANGEL'S BILLABONG // NATURAL POOL",
        "caption": "Family on the Ledge • Emerald Rock Infinity Pool",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_102149.jpg",
        "act": "Act II",
        "place": "ANGEL'S BILLABONG // LIMESTONE COVE",
        "caption": "Perched Above the Volcanic Tidal Pool",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_103331.jpg",
        "act": "Act II",
        "place": "PASIH UUG // CLIFF WALK",
        "caption": "Mother Overlooking the Roaring Ocean",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_103827.jpg",
        "act": "Act II",
        "place": "PASIH UUG // COASTAL SURF",
        "caption": "Ocean Swell Crashing on Jagged Cliffs",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_105111.jpg",
        "act": "Act II",
        "place": "BROKEN BEACH // OVERLOOK",
        "caption": "Family Portrait Above the Natural Cove",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_105349.jpg",
        "act": "Act II",
        "place": "BROKEN BEACH // PASIH UUG",
        "caption": "The Massive Natural Stone Arch Tunnel",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_105744.jpg",
        "act": "Act II",
        "place": "BROKEN BEACH // PANORAMA",
        "caption": "Turquoise Bay Surrounded by Sheer Cliffs",
        "date": "21 OCT 2026",
    },

    # Act III: Kelingking Beach T-Rex Cliff (12:00 - 12:14)
    {
        "file": "20261021_120115.jpg",
        "act": "Act III",
        "place": "KELINGKING // JURASSIC VISTA",
        "caption": "The Legendary T-Rex Cliff & Sapphire Cove",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_120502.jpg",
        "act": "Act III",
        "place": "KELINGKING // CLIFF EDGE",
        "caption": "Parents Looking Over the 400-Meter Drop",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_120741.jpg",
        "act": "Act III",
        "place": "KELINGKING // MEMORY RIDGE",
        "caption": "Mother & Creator Smiling with the T-Rex Head",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_120840.jpg",
        "act": "Act III",
        "place": "KELINGKING // HIGHLAND RIDGE",
        "caption": "Father Portrait Overlooking the Coastal Drop",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_120917.jpg",
        "act": "Act III",
        "place": "KELINGKING // HIGHLAND RIDGE",
        "caption": "Mother Portrait Above the Turquoise Surf",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_121446.jpg",
        "act": "Act III",
        "place": "KELINGKING // COASTAL SPINE",
        "caption": "Crashing White Waves on Pristine White Sand",
        "date": "21 OCT 2026",
    },

    # Act IV: Shrines, Crystal Bay & Mount Agung (14:06 - 15:27)
    {
        "file": "20261021_140647.jpg",
        "act": "Act IV",
        "place": "NUSA PENIDA // HINDU SHRINES",
        "caption": "Traditional Pelinggih Shrines Under the Tree",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_141712.jpg",
        "act": "Act IV",
        "place": "CRYSTAL BAY // WHITE SAND",
        "caption": "Father Walking on the Quiet Shoreline",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_141814.jpg",
        "act": "Act IV",
        "place": "CRYSTAL BAY // ISLAND SHORE",
        "caption": "Gentle Turquoise Surf Lapping on Sand",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_150852.jpg",
        "act": "Act IV",
        "place": "NUSA PENIDA // HARBOR SHORE",
        "caption": "Harbor Pier & Crystal Clear Water",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_151611.jpg",
        "act": "Act IV",
        "place": "NUSA PENIDA // VOLCANO HORIZON",
        "caption": "Moored Speedboats & Majestic Mount Agung",
        "date": "21 OCT 2026",
    },

    # Act V: Return, Sunset & Neon Downtown (16:30 - 20:19)
    {
        "file": "20261021_163009.jpg",
        "act": "Act V",
        "place": "SANUR // PIER RETURN",
        "caption": "Walking the Wooden Jetty to Mainland Bali",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_173102.jpg",
        "act": "Act V",
        "place": "KUTA // GATOTKACA MONUMENT",
        "caption": "White Marble Chariot & Warrior in Sunset Light",
        "date": "21 OCT 2026",
    },
    {
        "file": "20261021_201928.jpg",
        "act": "Act V",
        "place": "DOWNTOWN // NEON NIGHT",
        "caption": "I Love Bali Downtown • Glowing Purple Wings",
        "date": "21 OCT 2026",
    },
]


def enhance_photo_toned(im: Image.Image) -> Image.Image:
    """Balanced maritime photo tone curve (gentle shadow lift, highlight recovery, vibrance)."""
    arr = np.asarray(im, dtype=np.float32) / 255.0
    luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]

    # Lift shadows on volcanic rock and cliff faces (+5%)
    shadow_mask = np.power(1.0 - np.clip(luma, 0.0, 1.0), 2.0)[:, :, None]
    arr = arr + shadow_mask * 0.05

    # Gentle highlight roll-off (prevent blowout on white sea foam / clouds)
    hi_mask = np.power(np.clip(luma, 0.0, 1.0), 2.5)[:, :, None]
    arr = arr - hi_mask * 0.03

    # Selective vibrance (+10% on muted areas)
    mean_rgb = np.mean(arr, axis=2, keepdims=True)
    sat = np.maximum(np.abs(arr - mean_rgb), 0.001)
    sat_factor = 1.0 + (1.0 - np.clip(sat * 2.0, 0.0, 1.0)) * 0.10
    arr = np.clip(mean_rgb + (arr - mean_rgb) * sat_factor, 0.0, 1.0)

    return Image.fromarray((arr * 255.0 + 0.5).astype(np.uint8), mode="RGB")


def render_fine_art_slide(src_path: Path, dst_path: Path, W: int = 1920, H: int = 1080) -> Path:
    """Renders a single 16:9 fine-art gallery photo slide with drop shadow and lower-third clearance."""
    with Image.open(src_path) as raw:
        photo = ImageOps.exif_transpose(raw).convert("RGB")
    photo = enhance_photo_toned(photo)

    pw, ph = photo.size
    is_portrait = ph > pw

    # 1. Ambient blurred background
    bg = ImageOps.fit(photo, (W, H), method=Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(52))
    bg_np = (np.asarray(bg, dtype=np.float32) * 0.24).astype(np.uint8)
    canvas = Image.fromarray(bg_np, mode="RGB")

    border = 10
    if is_portrait:
        box_w, box_h = 520, 830
        scale = min(box_w / pw, box_h / ph)
        fg_w, fg_h = int(round(pw * scale)), int(round(ph * scale))
        fg = photo.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

        card_w = fg_w + 2 * border
        card_h = fg_h + 2 * border
        card = Image.new("RGBA", (card_w, card_h), (254, 254, 252, 255))
        card.paste(fg, (border, border))

        pad = 28
        sw, sh = card_w + 2 * pad, card_h + 2 * pad
        shadow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        smask = Image.new("L", (sw, sh), 0)
        smask.paste(card.split()[3], (pad + 4, pad + 10))
        sblur = smask.filter(ImageFilter.GaussianBlur(16))
        s_layer = Image.new("RGBA", (sw, sh), (6, 8, 12, 175))
        shadow.paste(s_layer, (0, 0), mask=sblur)
        shadow.alpha_composite(card, (pad, pad))

        fx = (W - card_w) // 2
        fy = 60  # Leaves 170px negative space below for kinetic subtitles
        canvas_rgba = canvas.convert("RGBA")
        canvas_rgba.alpha_composite(shadow, (fx - pad, fy - pad))
        canvas = canvas_rgba.convert("RGB")
    else:
        box_w, box_h = 1360, 750
        scale = min(box_w / pw, box_h / ph)
        fg_w, fg_h = int(round(pw * scale)), int(round(ph * scale))
        fg = photo.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

        card_w = fg_w + 2 * border
        card_h = fg_h + 2 * border
        card = Image.new("RGBA", (card_w, card_h), (254, 254, 252, 255))
        card.paste(fg, (border, border))

        pad = 28
        sw, sh = card_w + 2 * pad, card_h + 2 * pad
        shadow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        smask = Image.new("L", (sw, sh), 0)
        smask.paste(card.split()[3], (pad + 4, pad + 10))
        sblur = smask.filter(ImageFilter.GaussianBlur(16))
        s_layer = Image.new("RGBA", (sw, sh), (6, 8, 12, 175))
        shadow.paste(s_layer, (0, 0), mask=sblur)
        shadow.alpha_composite(card, (pad, pad))

        fx = (W - card_w) // 2
        fy = 80  # Leaves 210px negative space below
        canvas_rgba = canvas.convert("RGBA")
        canvas_rgba.alpha_composite(shadow, (fx - pad, fy - pad))
        canvas = canvas_rgba.convert("RGB")

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dst_path, quality=96)
    return dst_path


def main():
    STAGED_DIR.mkdir(parents=True, exist_ok=True)

    # Verify zero duplicates
    files = [s["file"] for s in SLIDE_SPECS]
    if len(files) != len(set(files)):
        dups = [f for f in files if files.count(f) > 1]
        raise ValueError(f"DUPLICATE PHOTOS DETECTED: {set(dups)}")

    print(f"Staging {len(SLIDE_SPECS)} 100% UNIQUE fine-art slides into {STAGED_DIR}...")
    rendered = []
    for idx, spec in enumerate(SLIDE_SPECS):
        src = PHOTO_DIR / spec["file"]
        if not src.is_file():
            raise FileNotFoundError(f"Missing photo: {src}")
        dst = STAGED_DIR / f"slide_{idx+1:02d}.jpg"
        render_fine_art_slide(src, dst)
        rendered.append(dst)
        print(f"  [{idx+1:02d}/{len(SLIDE_SPECS)}] Rendered {spec['file']} -> {dst.name} ({spec['place']})")

    # Generate visual contact sheet of all rendered slides
    print("\nGenerating visual contact sheet of all staged slides...")
    cols = 6
    rows = (len(rendered) + cols - 1) // cols
    cw = 1920 // cols
    ch = int(cw * 9 / 16)
    grid = Image.new("RGB", (cw * cols, ch * rows), (12, 14, 18))
    for i, p in enumerate(rendered):
        c = i % cols
        r = i // cols
        with Image.open(p) as img:
            thumb = img.resize((cw, ch), Image.Resampling.BILINEAR)
            grid.paste(thumb, (c * cw, r * ch))

    contact_path = Path("scratch/all_day2_slides_sheet.jpg")
    contact_path.parent.mkdir(parents=True, exist_ok=True)
    grid.save(contact_path, quality=92)
    print(f"Saved contact sheet to {contact_path}")


if __name__ == "__main__":
    main()
