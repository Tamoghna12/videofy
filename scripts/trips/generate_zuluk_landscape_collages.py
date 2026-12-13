#!/usr/bin/env python3
"""
generate_zuluk_landscape_collages.py
Generates 18 bespoke 16:9 landscape collage spreads featuring 70 curated portrait photographs.
Each photo card is styled with an authentic fine-art picture border, realistic drop shadow,
and individual caption, arranged over an atmospheric ambient blurred backdrop.
"""
from pathlib import Path
from PIL import Image, ImageOps, ImageDraw, ImageFilter, ImageFont
import numpy as np

def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    font_names = ['Segoe UI', 'Arial', 'DejaVuSans']
    for fn in font_names:
        for suffix in (['b'] if bold else ['']):
            p = f'C:/Windows/Fonts/{fn}{suffix}.ttf'
            if Path(p).exists():
                try:
                    return ImageFont.truetype(p, size)
                except Exception:
                    pass
    return ImageFont.load_default()

def enhance_photo_toned(im: Image.Image) -> Image.Image:
    """Subtle balanced photo tone curve (gentle shadow lift, highlight recovery, vibrance)."""
    arr = np.asarray(im, dtype=np.float32) / 255.0
    luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    
    # Shadow recovery
    shadow_mask = np.power(1.0 - np.clip(luma, 0.0, 1.0), 2.2)[:, :, None]
    arr = arr + shadow_mask * 0.045
    
    # Highlight roll-off
    hi_mask = np.power(np.clip(luma, 0.0, 1.0), 2.5)[:, :, None]
    arr = arr - hi_mask * 0.035
    
    # Vibrance boost (+10%)
    mean_rgb = np.mean(arr, axis=2, keepdims=True)
    sat = np.maximum(np.abs(arr - mean_rgb), 0.001)
    sat_factor = 1.0 + (1.0 - np.clip(sat * 2.0, 0.0, 1.0)) * 0.10
    arr = np.clip(mean_rgb + (arr - mean_rgb) * sat_factor, 0.0, 1.0)
    
    return Image.fromarray((arr * 255.0 + 0.5).astype(np.uint8), mode='RGB')

def create_card_with_shadow(
    photo_path: Path,
    box_w: int,
    box_h: int,
    caption: str = '',
    border: int = 8,
    angle: float = 0.0
) -> tuple[Image.Image, tuple[int, int]]:
    with Image.open(photo_path) as raw:
        photo = ImageOps.exif_transpose(raw).convert('RGB')
    photo = enhance_photo_toned(photo)
    
    pw, ph = photo.size
    scale = min(box_w / pw, box_h / ph)
    fg_w, fg_h = int(round(pw * scale)), int(round(ph * scale))
    fg = photo.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
    
    cap_space = 28 if caption else 0
    card_w = fg_w + 2 * border
    card_h = fg_h + 2 * border + cap_space
    
    card = Image.new('RGBA', (card_w, card_h), (254, 254, 252, 255))
    card.paste(fg, (border, border))
    
    if caption:
        draw = ImageDraw.Draw(card)
        f_cap = load_font(max(11, int(box_w * 0.035)), bold=True)
        bbox = draw.textbbox((0, 0), caption, font=f_cap)
        tw = bbox[2] - bbox[0]
        tx = max(border, (card_w - tw) // 2)
        draw.text((tx, fg_h + border + 6), caption, fill=(30, 32, 36, 255), font=f_cap)
    
    if abs(angle) > 0.01:
        rot_card = card.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    else:
        rot_card = card
        
    pad = 28
    sw = rot_card.width + 2 * pad
    sh = rot_card.height + 2 * pad
    shadow = Image.new('RGBA', (sw, sh), (0, 0, 0, 0))
    smask = Image.new('L', (sw, sh), 0)
    smask.paste(rot_card.split()[3], (pad + 4, pad + 8))
    sblur = smask.filter(ImageFilter.GaussianBlur(14))
    
    s_layer = Image.new('RGBA', (sw, sh), (8, 10, 14, 155))
    shadow.paste(s_layer, (0, 0), mask=sblur)
    shadow.alpha_composite(rot_card, (pad, pad))
    return shadow, (pad, pad)

def build_ambient_canvas(bg_photo_path: Path, title: str, subtitle: str, counter: str, W: int = 1920, H: int = 1080) -> Image.Image:
    with Image.open(bg_photo_path) as raw:
        bg = ImageOps.exif_transpose(raw).convert('RGB')
    bg = ImageOps.fit(bg, (W, H), method=Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(55))
    bg_np = (np.asarray(bg, dtype=np.float32) * 0.22).astype(np.uint8)
    canvas = Image.fromarray(bg_np, mode='RGB')
    
    draw = ImageDraw.Draw(canvas)
    f_sub = load_font(14, bold=True)
    f_title = load_font(23, bold=True)
    f_cnt = load_font(16, bold=False)
    
    draw.text((90, 48), subtitle.upper(), fill=(165, 175, 192), font=f_sub)
    draw.text((90, 72), title.upper(), fill=(235, 195, 110), font=f_title)
    
    bbox = draw.textbbox((0, 0), counter, font=f_cnt)
    cw = bbox[2] - bbox[0]
    draw.text((W - 90 - cw, 60), counter, fill=(165, 175, 192), font=f_cnt)
    
    return canvas

def render_spread_triptych(src_dir: Path, spec: dict, counter: str) -> Image.Image:
    photos = [src_dir / f for f in spec['files']]
    caps = spec['captions']
    canvas = build_ambient_canvas(photos[1], spec['title'], spec.get('subtitle', 'THE OLD SILK ROUTE'), counter)
    canvas_rgba = canvas.convert('RGBA')
    
    c1, o1 = create_card_with_shadow(photos[0], 460, 690, caps[0], border=9, angle=-2.2)
    c2, o2 = create_card_with_shadow(photos[1], 490, 735, caps[1], border=10, angle=0.0)
    c3, o3 = create_card_with_shadow(photos[2], 460, 690, caps[2], border=9, angle=2.2)
    
    canvas_rgba.alpha_composite(c1, (120 - o1[0], 175 - o1[1]))
    canvas_rgba.alpha_composite(c3, (1310 - o3[0], 175 - o3[1]))
    canvas_rgba.alpha_composite(c2, (715 - o2[0], 145 - o2[1]))
    return canvas_rgba.convert('RGB')

def render_spread_quad(src_dir: Path, spec: dict, counter: str) -> Image.Image:
    photos = [src_dir / f for f in spec['files']]
    caps = spec['captions']
    canvas = build_ambient_canvas(photos[2], spec['title'], spec.get('subtitle', 'THE OLD SILK ROUTE'), counter)
    canvas_rgba = canvas.convert('RGBA')
    
    angles = [-2.5, 2.0, -1.5, 2.5]
    xs = [80, 520, 970, 1420]
    ys = [190, 150, 195, 155]
    
    for p, c, ang, x, y in zip(photos, caps, angles, xs, ys):
        card, off = create_card_with_shadow(p, 380, 570, c, border=8, angle=ang)
        canvas_rgba.alpha_composite(card, (x - off[0], y - off[1]))
    return canvas_rgba.convert('RGB')

def render_spread_quintet(src_dir: Path, spec: dict, counter: str) -> Image.Image:
    photos = [src_dir / f for f in spec['files']]
    caps = spec['captions']
    canvas = build_ambient_canvas(photos[2], spec['title'], spec.get('subtitle', 'THE OLD SILK ROUTE'), counter)
    canvas_rgba = canvas.convert('RGBA')
    
    angles = [-2.8, 2.0, 0.0, -2.0, 2.8]
    xs = [60, 420, 785, 1150, 1515]
    ys = [215, 175, 145, 180, 220]
    
    for p, c, ang, x, y in zip(photos, caps, angles, xs, ys):
        card, off = create_card_with_shadow(p, 330, 495, c, border=7, angle=ang)
        canvas_rgba.alpha_composite(card, (x - off[0], y - off[1]))
    return canvas_rgba.convert('RGB')

def render_spread_diptych(src_dir: Path, spec: dict, counter: str) -> Image.Image:
    photos = [src_dir / f for f in spec['files']]
    caps = spec['captions']
    canvas = build_ambient_canvas(photos[0], spec['title'], spec.get('subtitle', 'THE OLD SILK ROUTE'), counter)
    canvas_rgba = canvas.convert('RGBA')
    
    c1, o1 = create_card_with_shadow(photos[0], 580, 870, caps[0], border=11, angle=-1.5)
    c2, o2 = create_card_with_shadow(photos[1], 580, 870, caps[1], border=11, angle=1.5)
    
    canvas_rgba.alpha_composite(c1, (280 - o1[0], 130 - o1[1]))
    canvas_rgba.alpha_composite(c2, (1060 - o2[0], 130 - o2[1]))
    return canvas_rgba.convert('RGB')

COLLAGE_SPREADS = [
    {
        "layout": "triptych",
        "title": "VALLEY FOOTHILLS // ARITAR & HOMESTAY",
        "subtitle": "EAST SIKKIM • 4,600 FT",
        "files": ["_MG_0139.JPG", "_MG_0147.JPG", "_MG_0157.JPG"],
        "captions": ["Valley Sunrise", "Wooden Cottage Porch", "Hillside Cottages & Pines"],
    },
    {
        "layout": "quad",
        "title": "MORNING DEPARTURE // WINDING FOOTHILL ROADS",
        "subtitle": "HEADING TOWARD THE PASS",
        "files": ["_MG_0163.JPG", "_MG_0165.JPG", "_MG_0168.JPG", "_MG_0171.JPG"],
        "captions": ["Curving Hillside Turn", "Mountain Flora", "Valley Pavement", "Mountain Road Ahead"],
    },
    {
        "layout": "triptych",
        "title": "PRAYER FLAGS // THE MOUNTAIN PASS",
        "subtitle": "MANKHI PASS • 5,800 FT",
        "files": ["_MG_0186.JPG", "_MG_0189.JPG", "_MG_0196.JPG"],
        "captions": ["Fluttering Ridge Flags", "Sacred Wind Streamers", "Towering Prayer Poles"],
    },
    {
        "layout": "quad",
        "title": "MANKHI PASS // HIGHWAY 710",
        "subtitle": "ASCENDING THROUGH THE MIST",
        "files": ["_MG_0197.JPG", "_MG_0201.JPG", "_MG_0203.JPG", "_MG_0207.JPG"],
        "captions": ["Prayer Flag Ropes", "Silk Banners in Wind", "Mountain Pass Railing", "Cloud Shadows on Ridge"],
    },
    {
        "layout": "triptych",
        "title": "HIGHWAY TEXTURES // CLIMBING ELEVATION",
        "subtitle": "ROAD TO LAMPOKHARI",
        "files": ["_MG_0210.JPG", "_MG_0214.JPG", "_MG_0216.JPG"],
        "captions": ["Mountain Road Curves", "Hillside Terracing", "Road into the Mist"],
    },
    {
        "layout": "quintet",
        "title": "LAMPOKHARI // ARITAR SACRED LAKE",
        "subtitle": "ALPINE SANCTUARY • 4,600 FT",
        "files": ["_MG_0241.JPG", "_MG_0242.JPG", "_MG_0244.JPG", "_MG_0253.JPG", "_MG_0255.JPG"],
        "captions": ["Emerald Shoreline", "Lake Pathway", "Emerald Water Railing", "Shoreline Pines", "Forest Prayer Ropes"],
    },
    {
        "layout": "quad",
        "title": "ARITAR CANOPY // MORNING SUNLIGHT",
        "subtitle": "ALPINE PINE FOREST",
        "files": ["_MG_0276.JPG", "_MG_0281.JPG", "_MG_0287.JPG", "_MG_0288.JPG"],
        "captions": ["Alpine Pine Tops", "Sunbeams Through Canopy", "Streaming Forest Light", "Misty Trail"],
    },
    {
        "layout": "quintet",
        "title": "ARITAR MONASTERY // 1893 HISTORIC HERITAGE",
        "subtitle": "SACRED BUDDHIST MONASTERY",
        "files": ["_MG_0299.JPG", "_MG_0300.JPG", "_MG_0302.JPG", "_MG_0303.JPG", "_MG_0308.JPG"],
        "captions": ["Monastery Approach", "Tibetan Gateway", "Ornamental Gateway", "Golden Temple Spire", "Courtyard Wind Ropes"],
    },
    {
        "layout": "triptych",
        "title": "MONASTERY SACRED RELICS // ARITAR",
        "subtitle": "ANCIENT SCRIPTURES & BELLS",
        "files": ["_MG_0309.JPG", "_MG_0316.JPG", "_MG_0331.JPG"],
        "captions": ["Prayer Wheels", "Sacred Altar Carvings", "Temple Architecture"],
    },
    {
        "layout": "quad",
        "title": "FROZEN WATERFALL // WINTER CASCADE",
        "subtitle": "HIGHWAY 710 • 7,500 FT",
        "files": ["_MG_0334.JPG", "_MG_0335.JPG", "_MG_0337.JPG", "_MG_0338.JPG"],
        "captions": ["Cascading Mist", "Ice Sheets on Rocks", "Mountain Torrent", "Frozen Waterfall"],
    },
    {
        "layout": "quad",
        "title": "WINTER FROST // MACRO ICE CRYSTALS",
        "subtitle": "ALPINE TUNDRA TEXTURES",
        "files": ["_MG_0341.JPG", "_MG_0351.JPG", "_MG_0356.JPG", "_MG_0360.JPG"],
        "captions": ["Frost on Pine Needles", "Macro Ice Droplets", "Frosted Alpine Ferns", "Snow Dusting on Road"],
    },
    {
        "layout": "quad",
        "title": "THE SNOW ASCENT // 9,400 FT",
        "subtitle": "ENTERING THE HIGH SILK ROUTE",
        "files": ["_MG_0361.JPG", "_MG_0362.JPG", "_MG_0363.JPG", "_MG_0365.JPG"],
        "captions": ["Switchback Terraces", "Expedition SUV on Snow", "Pass Snowbank", "Climbing Snow Terraces"],
    },
    {
        "layout": "quintet",
        "title": "THE OLD SILK ROUTE // HIGHWAY 710",
        "subtitle": "ANCIENT TRADING CORRIDOR",
        "files": ["_MG_0366.JPG", "_MG_0367.JPG", "_MG_0368.JPG", "_MG_0369.JPG", "_MG_0371.JPG"],
        "captions": ["Snow Hairpin Turn", "Terraced Hillside", "Winding Curves", "Mountain Pass Ridge", "Winter Cloud Inversion"],
    },
    {
        "layout": "quad",
        "title": "ZULUK RIDGE // 10,100 FT",
        "subtitle": "HIGH PASS PANORAMA",
        "files": ["_MG_0372.JPG", "_MG_0373.JPG", "_MG_0381.JPG", "_MG_0382.JPG"],
        "captions": ["Zuluk Village Below", "Hairpin Ridge", "32 Zig-Zag Loops", "Himalayan Ridge Curves"],
    },
    {
        "layout": "quintet",
        "title": "THE LEGENDARY 32 HAIRPIN LOOPS",
        "subtitle": "ZULUK SWITCHBACKS UNDER DEEP BLUE SKY",
        "files": ["_MG_0383.JPG", "_MG_0384.JPG", "_MG_0385.JPG", "_MG_0386.JPG", "_MG_0387.JPG"],
        "captions": ["32 Hairpin Curves", "Sweeping Switchbacks", "Climbing to Thambi", "Endless S-Curves", "Zig-Zag Vista"],
    },
    {
        "layout": "quad",
        "title": "THAMBI RIDGE // 11,200 FT",
        "subtitle": "SUMMIT SNOWFIELDS",
        "files": ["_MG_0388.JPG", "_MG_0389.JPG", "_MG_0390.JPG", "_MG_0391.JPG"],
        "captions": ["Mountain Crest Snow", "Snowdrifts on Guardrail", "High Altitude Silence", "Kanchenjunga Vista"],
    },
    {
        "layout": "quad",
        "title": "THAMBI EXPEDITION // 11,200 FT",
        "subtitle": "THE HIGHEST PASS",
        "files": ["_MG_0392.JPG", "_MG_0393.JPG", "_MG_0394.JPG", "_MG_0395.JPG"],
        "captions": ["Snow Road Summit", "High Pass Horizon", "Family in the Snow", "Snow Ridge Panorama"],
    },
    {
        "layout": "diptych",
        "title": "THAMBI SUMMIT // SACRED CLOSURE",
        "subtitle": "PEACE AT ELEVEN THOUSAND FEET",
        "files": ["_MG_0406.JPG", "_MG_0417.JPG"],
        "captions": ["Red Pagoda in Fresh Himalayan Snow", "Ringing the Sacred Prayer Bell"],
    },
]

def main():
    src_dir = Path("F:/Mobile photos/zuluk")
    out_dir = Path("F:/Mobile photos/zuluk/output/_collage_slides")
    out_dir.mkdir(parents=True, exist_ok=True)
    
    total = len(COLLAGE_SPREADS)
    print(f"Generating {total} bespoke 16:9 landscape collage spreads (showcasing 70 portrait photos)...")
    
    total_photos = 0
    for idx, spec in enumerate(COLLAGE_SPREADS, 1):
        counter = f"{idx:02d} / {total:02d}"
        layout = spec['layout']
        if layout == 'triptych':
            im = render_spread_triptych(src_dir, spec, counter)
        elif layout == 'quad':
            im = render_spread_quad(src_dir, spec, counter)
        elif layout == 'quintet':
            im = render_spread_quintet(src_dir, spec, counter)
        elif layout == 'diptych':
            im = render_spread_diptych(src_dir, spec, counter)
        else:
            raise ValueError(f"Unknown layout: {layout}")
            
        dst_path = out_dir / f"collage_{idx:02d}.jpg"
        im.save(dst_path, quality=96)
        total_photos += len(spec['files'])
        print(f"  [{idx:02d}/{total:02d}] {spec['title']} ({len(spec['files'])} photos, layout: {layout}) -> {dst_path.name}")
        
    print(f"\nSuccessfully generated {total} collage spreads featuring {total_photos} portrait photos!")
    print(f"Saved to: {out_dir}")

if __name__ == "__main__":
    main()

