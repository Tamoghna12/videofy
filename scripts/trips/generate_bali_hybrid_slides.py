#!/usr/bin/env python3
"""
generate_bali_hybrid_slides.py - Generates 16:9 fine-art gallery photo slides for Bali Day 1 Hybrid Documentary.
Features:
- Tone-matched ambient blurred background (dimmed to 24% luminance)
- Pure white 10px fine-art card border
- Multi-stage realistic soft drop shadow
- Subtle photo tone enhancement (gentle shadow lift, highlight recovery, selective vibrance)
- Zero duplicate photos across the entire story
"""

from pathlib import Path
from PIL import Image, ImageOps, ImageFilter
import numpy as np

PHOTO_DIR = Path("D:/Bali/day1/photos")
STAGED_DIR = Path("D:/Bali/day1/output/_staged_slides")

# Exactly 24 curated unique photos for the 5-act narrative
SLIDE_SPECS = [
    # Act I: Morning Departure & Resort Sanctuary
    {
        "file": "20261020_083544.jpg",
        "act": "Act I",
        "place": "DENPASAR // RESORT SANCTUARY",
        "caption": "Morning Pool & Stone Waterfall",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_113630.jpg",
        "act": "Act I",
        "place": "DENPASAR // TROPICAL ARRIVAL",
        "caption": "Bougainvillea Blossoms & Island Warmth",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_124253.jpg",
        "act": "Act I",
        "place": "BATUBULAN // SACRED THRESHOLD",
        "caption": "Candi Bentar • The Ancient Split Stone Gate",
        "date": "20 OCT 2026",
    },

    # Act II: Traditional Balinese Royal Heritage
    {
        "file": "20261020_125104.jpg",
        "act": "Act II",
        "place": "BATUBULAN // ROYAL HERITAGE",
        "caption": "Royal Gold Thrones & Barong Dancers",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_125146.jpg",
        "act": "Act II",
        "place": "BATUBULAN // ROYAL HERITAGE",
        "caption": "Golden Gelungan Crowns & Royal Batik",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_125210.jpg",
        "act": "Act II",
        "place": "BATUBULAN // BARONG CEREMONY",
        "caption": "Sacred Lion Mask & Gilded Headband",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_125229.jpg",
        "act": "Act II",
        "place": "BATUBULAN // SACRED TRADITION",
        "caption": "Generations in Balinese Royal Regalia",
        "date": "20 OCT 2026",
    },

    # Act III: Ulun Danu Beratan Water Temple & Lake Beratan
    {
        "file": "20261020_125912.jpg",
        "act": "Act III",
        "place": "BEDUGUL // LAKE BERATAN",
        "caption": "Stone Embankment & Mountain Horizons",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_130032.jpg",
        "act": "Act III",
        "place": "BEDUGUL // PURA ULUN DANU",
        "caption": "Iconic Water Pagoda Rising Over Lake",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_130143.jpg",
        "act": "Act III",
        "place": "BEDUGUL // PURA ULUN DANU",
        "caption": "Eleven-Tiered Meru Tower Above Water",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_130241.jpg",
        "act": "Act III",
        "place": "BEDUGUL // SACRED PAGODAS",
        "caption": "Meru Rooflines in Mountain Air",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_130309.jpg",
        "act": "Act III",
        "place": "BEDUGUL // ANCIENT ARCHITECTURE",
        "caption": "Black Palm Fiber Thatch & Carved Timber",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_131218.jpg",
        "act": "Act III",
        "place": "BEDUGUL // BOTANICAL TERRACE",
        "caption": "Ulun Danu Beratan Floral Garden",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_131550.jpg",
        "act": "Act III",
        "place": "BEDUGUL // TEMPLE PORTAL",
        "caption": "Circular Stone Gateway Over the Lake",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_131623.jpg",
        "act": "Act III",
        "place": "BEDUGUL // LAKE BERATAN",
        "caption": "Solitary Vista Inside the Stone Portal",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_131905.jpg",
        "act": "Act III",
        "place": "BEDUGUL // HIGHLAND VISTA",
        "caption": "Orange Cannas & Sacred Water Temple",
        "date": "20 OCT 2026",
    },

    # Act IV: Balinese Culture & Banyumala Twin Waterfalls
    {
        "file": "20261020_132328.jpg",
        "act": "Act IV",
        "place": "BEDUGUL // SACRED OFFERINGS",
        "caption": "Mossy Ganesha & Canang Sari Floral Offering",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_132744.jpg",
        "act": "Act IV",
        "place": "HIGHLAND TABLE // LOCAL CUISINE",
        "caption": "Balinese Lunch • Ayam Goreng & Sambal",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_140334.jpg",
        "act": "Act IV",
        "place": "WANAGIRI // JUNGLE TRAIL",
        "caption": "Wild Purple Orchids Clinging to Rain Canopy",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_151441.jpg",
        "act": "Act IV",
        "place": "WANAGIRI // JUNGLE OVERLOOK",
        "caption": "Woven Teardrop Nest Above the Valley",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_151526.jpg",
        "act": "Act IV",
        "place": "WANAGIRI // BANYUMALA WATERFALLS",
        "caption": "Twin Cascades Falling Over Emerald Cliffs",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_161413.jpg",
        "act": "Act IV",
        "place": "WANAGIRI // BANYUMALA POOL",
        "caption": "Standing at the Base of the Roaring Falls",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_161456.jpg",
        "act": "Act IV",
        "place": "WANAGIRI // BOTANICAL DETAILS",
        "caption": "Vibrant Heliconia Lobster Claw in Afternoon Sun",
        "date": "20 OCT 2026",
    },

    # Act V: Night Pilgrimage & Tanah Lot Payoff
    {
        "file": "20261020_190803.jpg",
        "act": "Act V",
        "place": "TABANAN // PURA LUHUR TANAH LOT",
        "caption": "Illuminated Temple Gates Under Night Sky",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_190829.jpg",
        "act": "Act V",
        "place": "TABANAN // PURA LUHUR TANAH LOT",
        "caption": "Carved Stone Plaque • Pura Luhur Tanah Lot",
        "date": "20 OCT 2026",
    },
    {
        "file": "20261020_211203.jpg",
        "act": "Act V",
        "place": "KUTA // EVENING RESET",
        "caption": "Steaming Indonesian Spiced Dinner",
        "date": "20 OCT 2026",
    },
]


def enhance_photo_toned(im: Image.Image) -> Image.Image:
    """Subtle balanced photo tone curve (gentle shadow lift, highlight recovery, vibrance)."""
    arr = np.asarray(im, dtype=np.float32) / 255.0
    luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    
    # Shadow lift (recover volcanic rock and foliage shadows by +5%)
    shadow_mask = np.power(1.0 - np.clip(luma, 0.0, 1.0), 2.0)[:, :, None]
    arr = arr + shadow_mask * 0.05
    
    # Gentle highlight roll-off (prevent blowout on sky/clouds)
    hi_mask = np.power(np.clip(luma, 0.0, 1.0), 2.5)[:, :, None]
    arr = arr - hi_mask * 0.03
    
    # Selective vibrance (+10% saturation on muted areas)
    mean_rgb = np.mean(arr, axis=2, keepdims=True)
    sat = np.maximum(np.abs(arr - mean_rgb), 0.001)
    sat_factor = 1.0 + (1.0 - np.clip(sat * 2.0, 0.0, 1.0)) * 0.10
    arr = np.clip(mean_rgb + (arr - mean_rgb) * sat_factor, 0.0, 1.0)
    
    return Image.fromarray((arr * 255.0 + 0.5).astype(np.uint8), mode="RGB")


def render_fine_art_slide(src_path: Path, dst_path: Path, W: int = 1920, H: int = 1080) -> Path:
    """Renders a single 16:9 fine-art gallery photo slide with drop shadow and ambient backdrop."""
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
        fy = 60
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
        fy = 80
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
    sheet_w, sheet_h = 1920, 1080 * 2  # 2 vertical blocks
    # 26 slides in 6 columns x 5 rows grid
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
    
    contact_path = Path("scratch/all_bali_slides_sheet.jpg")
    contact_path.parent.mkdir(parents=True, exist_ok=True)
    grid.save(contact_path, quality=92)
    print(f"Saved contact sheet to {contact_path}")


if __name__ == "__main__":
    main()
