#!/usr/bin/env python3
"""
generate_zuluk_portrait_slides.py - Generates bespoke 9:16 framed fine-art photo cards with small captions.
"""
from pathlib import Path
from PIL import Image, ImageOps, ImageDraw, ImageFilter, ImageFont
import numpy as np

def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    font_names = ['Segoe UI', 'Arial', 'DejaVuSans']
    for fn in font_names:
        try:
            suffix = 'b' if bold else ''
            p = f'C:/Windows/Fonts/{fn}{suffix}.ttf'
            if Path(p).exists():
                return ImageFont.truetype(p, size)
            p = f'C:/Windows/Fonts/{fn}.ttf'
            if Path(p).exists():
                return ImageFont.truetype(p, size)
        except Exception:
            pass
    return ImageFont.load_default()

def enhance_photo_toned(im: Image.Image) -> Image.Image:
    """Subtle balanced photo tone curve (gentle shadow lift, highlight recovery, vibrance)."""
    arr = np.asarray(im, dtype=np.float32) / 255.0
    
    # Shadow lift (midtones and darks gently lifted)
    luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    shadow_mask = np.power(1.0 - np.clip(luma, 0.0, 1.0), 2.2)[:, :, None]
    arr = arr + shadow_mask * 0.045
    
    # Gentle highlight roll-off (prevent blowout on snow/sky)
    hi_mask = np.power(np.clip(luma, 0.0, 1.0), 2.5)[:, :, None]
    arr = arr - hi_mask * 0.035
    
    # Selective vibrance (+12% saturation on unsaturated areas)
    mean_rgb = np.mean(arr, axis=2, keepdims=True)
    sat = np.maximum(np.abs(arr - mean_rgb), 0.001)
    sat_factor = 1.0 + (1.0 - np.clip(sat * 2.0, 0.0, 1.0)) * 0.12
    arr = np.clip(mean_rgb + (arr - mean_rgb) * sat_factor, 0.0, 1.0)
    
    return Image.fromarray((arr * 255.0 + 0.5).astype(np.uint8), mode='RGB')

def render_fine_art_slide(
    src_path: Path,
    dst_path: Path,
    *,
    tag: str,
    caption: str,
    counter: str,
    canvas_w: int = 1080,
    canvas_h: int = 1920,
) -> Path:
    with Image.open(src_path) as raw:
        photo = ImageOps.exif_transpose(raw).convert('RGB')
    
    photo = enhance_photo_toned(photo)
    
    # 1. Atmospheric ambient blurred background
    bg = ImageOps.fit(photo, (canvas_w, canvas_h), method=Image.Resampling.BILINEAR)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=48))
    # Dim to 28% so foreground pop is dramatic
    bg_np = (np.asarray(bg, dtype=np.float32) * 0.28).astype(np.uint8)
    canvas = Image.fromarray(bg_np, mode='RGB')
    
    pw, ph = photo.size
    box_w, box_h = 860, 1290
    scale = min(box_w / pw, box_h / ph)
    fg_w, fg_h = int(round(pw * scale)), int(round(ph * scale))
    fg = photo.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
    
    fx = (canvas_w - fg_w) // 2
    fy = 175
    border = 10
    
    # 2. Multi-stage realistic drop shadow
    shadow = Image.new('RGBA', (canvas_w, canvas_h), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    # Tight contact shadow
    sdraw.rectangle(
        [fx - border + 3, fy - border + 6, fx + fg_w + border + 3, fy + fg_h + border + 6],
        fill=(0, 0, 0, 180)
    )
    # Soft ambient drop shadow
    sdraw.rectangle(
        [fx - border + 6, fy - border + 18, fx + fg_w + border + 6, fy + fg_h + border + 18],
        fill=(0, 0, 0, 110)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=22))
    canvas = Image.alpha_composite(canvas.convert('RGBA'), shadow).convert('RGB')
    
    # 3. Pure white fine-art frame card
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([fx - border, fy - border, fx + fg_w + border, fy + fg_h + border], fill=(254, 254, 252))
    
    # 4. Paste sharp photograph
    canvas.paste(fg, (fx, fy))
    
    # 5. Clean, elegant typography
    draw = ImageDraw.Draw(canvas)
    f_tag = load_font(18, bold=True)
    f_cap = load_font(25, bold=False)
    f_cnt = load_font(18, bold=False)
    
    cap_y = fy + fg_h + 36
    # Gold series/location tag
    draw.text((fx + 2, cap_y), tag.upper(), fill=(235, 195, 110), font=f_tag)
    # White caption text
    draw.text((fx + 2, cap_y + 30), caption, fill=(245, 245, 242), font=f_cap)
    
    # Right-aligned counter
    bbox = draw.textbbox((0, 0), counter, font=f_cnt)
    cw = bbox[2] - bbox[0]
    draw.text((fx + fg_w - cw - 2, cap_y + 2), counter, fill=(160, 165, 175), font=f_cnt)
    
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dst_path, quality=96)
    return dst_path

SHOTS_SPEC = [
    {
        "file": "_MG_0157.JPG",
        "tag": "EAST SIKKIM • 4,600 FT",
        "caption": "Hillside Homestay & Pine Terraces",
        "voiceover": "We began our climb through East Sikkim as the morning mist lifted off the hillside cottages.",
        "duration": 5.2,
    },
    {
        "file": "_MG_0171.JPG",
        "tag": "THE LOWER VALLEYS",
        "caption": "The Mountain Road Ahead",
        "voiceover": None,
        "duration": 3.8,
    },
    {
        "file": "_MG_0196.JPG",
        "tag": "PASS CROSSING • 5,800 FT",
        "caption": "Towering Buddhist Prayer Flags",
        "voiceover": None,
        "duration": 4.0,
    },
    {
        "file": "_MG_0201.JPG",
        "tag": "MANKHI PASS",
        "caption": "Fluttering Silk & Mountain Ropes",
        "voiceover": None,
        "duration": 3.8,
    },
    {
        "file": "_MG_0244.JPG",
        "tag": "LAMPOKHARI LAKE • ARITAR",
        "caption": "Sacred Emerald Water Shoreline",
        "voiceover": "Past the emerald waters of Lampokhari Lake, the road narrowed and the alpine air turned crisp.",
        "duration": 5.4,
    },
    {
        "file": "_MG_0281.JPG",
        "tag": "ARITAR CANOPY",
        "caption": "Morning Sunbeams Through Pines",
        "voiceover": None,
        "duration": 3.8,
    },
    {
        "file": "_MG_0302.JPG",
        "tag": "ARITAR MONASTERY • 1893",
        "caption": "Ornamental Monastery Gateway",
        "voiceover": None,
        "duration": 4.0,
    },
    {
        "file": "_MG_0338.JPG",
        "tag": "HIGHWAY 710 • 7,500 FT",
        "caption": "Frozen Mountain Waterfall",
        "voiceover": None,
        "duration": 3.8,
    },
    {
        "file": "_MG_0351.JPG",
        "tag": "ALPINE TUNDRA",
        "caption": "Macro Winter Ice Crystals",
        "voiceover": "Climbing the thirty-two hairpin loops toward Zuluk, winter completely took over the ridges.",
        "duration": 5.4,
    },
    {
        "file": "_MG_0362.JPG",
        "tag": "THE SILK ROUTE • 9,400 FT",
        "caption": "Snow-Dusted Switchback Terraces",
        "voiceover": None,
        "duration": 4.0,
    },
    {
        "file": "_MG_0383.JPG",
        "tag": "ZULUK LOOPS • 10,100 FT",
        "caption": "The Legendary 32 Hairpin Curves",
        "voiceover": None,
        "duration": 4.2,
    },
    {
        "file": "_MG_0406.JPG",
        "tag": "THAMBI VIEWPOINT • 11,200 FT",
        "caption": "Red Pagoda in Fresh Himalayan Snow",
        "voiceover": "At eleven thousand feet, standing in the silence of Thambi, the entire mountain was ours.",
        "duration": 5.4,
    },
    {
        "file": "_MG_0417.JPG",
        "tag": "THAMBI SUMMIT • 11,200 FT",
        "caption": "Ringing the Sacred Prayer Bell",
        "voiceover": None,
        "duration": 4.2,
    },
]

def main():
    src_dir = Path("F:/Mobile photos/zuluk")
    out_dir = Path("F:/Mobile photos/zuluk/output/_framed_slides")
    out_dir.mkdir(parents=True, exist_ok=True)
    
    total = len(SHOTS_SPEC)
    print(f"Generating {total} bespoke 9:16 framed fine-art slides...")
    for idx, spec in enumerate(SHOTS_SPEC, 1):
        src_path = src_dir / spec["file"]
        dst_name = f"slide_{idx:02d}_{spec['file']}"
        dst_path = out_dir / dst_name
        counter_str = f"{idx:02d} / {total:02d}"
        render_fine_art_slide(
            src_path=src_path,
            dst_path=dst_path,
            tag=spec["tag"],
            caption=spec["caption"],
            counter=counter_str,
        )
        print(f"  [{idx:02d}/{total:02d}] Created: {dst_name} -> {spec['caption']}")
    print(f"\nAll {total} framed slides saved to: {out_dir}")

if __name__ == "__main__":
    main()

