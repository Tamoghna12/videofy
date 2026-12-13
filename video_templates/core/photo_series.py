"""
photo_series.py - Location & Photo-Type Caption Intelligence and Instagram Series Builder

Maps upgraded photographs to human-readable Location + Photo Type captions (without exposing
raw camera EXIF strings on the visual slides), filters out non-Instagram utility/document/receipt/screen
snapshots, synchronizes scene categories with real-world subjects, and assembles cohesive
multi-slide Instagram Carousel Series.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

# Non-Instagram utility snapshots (receipts, bus tickets, barcode stickers, ID cards,
# pharmacy boxes, laptop/monitor/phone text screens, whiteboards, private mirror checks)
_UTILITY_DOC_STEM_PREFIXES: tuple[str, ...] = (
    "20241210_1555",  # Residence permit ID card
    "20241212_1250",  # Whiteboard diagram
    "20241214_1941",  # Board game map close-up
    "20241217_2056",  # Close-up indoor face/beard check
    "20241217_2057",  # Close-up indoor face/beard check
    "20241218_0953",  # Postal envelope address
    "20241218_0954",  # Postal envelope address
    "20250101_1931",  # Pharmacy medicine box
    "20250109_1643",  # "Staff Required" window sign
    "20250114_1144",  # Desk webcam test
    "20250117_1802",  # Hospital tray reference shot
    "20250118_0908",  # Medical IV cannula
    "20250118_0909",  # Medical IV cannula
    "20250118_1549",  # "We're Hiring" flyer
    "20250124_165606",  # Book text page close-up
    "20250124_165712",  # Book text page close-up
    "20250124_165753",  # Book text page close-up
    "20250124_165806",  # Book text page close-up
    "20250124_170049",  # Book text page close-up
    "20250130_1020",  # Indoor desk webcam/selfie test
    "20250130_2018",  # Pharmacy cream box
    "20250131_1427",  # Close-up indoor face check
    "20250131_1428",  # Close-up indoor face check
    "20250201_2011",  # Board game hex tiles close-up
    "20250202_1442",  # Dark pocket/test frame
    "20250202_1747",  # Dark pocket/test frame
    "20250207_1739",  # PowerShell monitor screen
    "20250210_1742",  # Dark office desk/monitor test
    "20250210_1802",  # Dark keyboard/monitor test
    "20250214_1807",  # Coasters on desk
    "20250214_1808",  # Coasters on desk
    "20250217_1338",  # Laptop PDF screen
    "20250217_1620",  # Laptop code screen
    "20250226_2234",  # Textbook contents page in front of laptop
    "20250309_1950",  # Raw packaged meat on counter
    "20250311_1251",  # Whiteboard gene arrow diagram
    "20250317_1106",  # Sketch on monitor screen
    "20250317_1514",  # Email on monitor screen
    "20250324_1035",  # Plastic container in fridge
    "20250324_1122",  # Error message on screen
    "20250324_1304",  # Recipe text on phone screen
    "20250326_1515",  # Barcode label sticker
    "20250326_1516",  # Barcode label sticker
    "20250326_1519",  # Barcode label sticker
    "20250402_0631",  # Headless suit mirror check
    "20250402_0735",  # Paper receipt
    "20250402_0858",  # Paper receipt
    "20250402_1129",  # Bus ticket
    "20250402_1655",  # Bus ticket
    "20250402_2101",  # Train ticket
    "20250409_1729",  # Lecture projector slide
    "20250410_1855",  # Dual office monitors
    "20250414_1700",  # Flyers on table
    "20250415_1437",  # Laptop on desk
    "20250416_1553",  # Appliance serial sticker close-up
    "20250423_105333",  # Coin macro test
    "20250423_105353",  # Desk figurine test
    "20250423_1054",  # Desk figurine test
    "20250424_0745",  # Paper receipt
    "20250425_0901",  # Paper receipt
    "20250425_1738",  # Paper receipt
    "20250425_2039",  # Laptop screen
    "20250508_1645",  # Monitor chart screen
    "20250524_1101",  # Handwritten notebook page
    "20250527_0801",  # Private bathroom mirror check
    "20250601_1034",  # Private bathroom mirror check
    "20250601_2305",  # Tupperware in sink
    "20250607_1533",  # Laptop screen glare
    "20250613_2226",  # Printed cartoon diagram
    "20250617_1740",  # Eye-tracker screen close-up
    "20250619_1505",  # Banknote close-up
    "20250619_1526",  # Empty mug on desk
    "20250620_1102",  # Empty mug on desk
    "20250620_1908",  # Magenta LED test light
    "20250620_2004",  # Magenta LED test light
)

# Capture dates where all keeper photos are culinary/kitchen/baking/cafe shots
_PURE_CULINARY_DATES: frozenset[str] = frozenset(
    {
        "20241205",
        "20241208",
        "20241210",
        "20241211",
        "20241230",
        "20250113",
        "20250126",
        "20250127",
        "20250129",
        "20250205",
        "20250209",
        "20250210",
        "20250211",
        "20250213",
        "20250215",
        "20250218",
        "20250221",
        "20250222",
        "20250226",
        "20250227",
        "20250228",
        "20250303",
        "20250310",
        "20250313",
        "20250319",
        "20250322",
        "20250403",
        "20250406",
        "20250412",
        "20250413",
        "20250416",
        "20250423",
        "20250506",
        "20250510",
        "20250511",
        "20250515",
        "20250518",
        "20250521",
        "20250524",
        "20250525",
        "20250526",
        "20250528",
        "20250531",
        "20250602",
        "20250605",
        "20250607",
        "20250608",
    }
)


def is_culinary_capture(date_part: str, hhmm: int) -> bool:
    """Return True if a capture timestamp belongs to a kitchen, baking, brunch, or café meal session."""
    if date_part in _PURE_CULINARY_DATES:
        return True
    if date_part == "20241207" and hhmm < 1500:
        return True
    if date_part == "20241216" and hhmm >= 1200:
        return True
    if date_part == "20250116" and 1350 <= hhmm <= 1400:
        return True
    if date_part == "20250223" and hhmm >= 1800:
        return True
    if date_part == "20250312" and (hhmm < 1200 or hhmm > 1330):
        return True
    if date_part == "20250316" and hhmm >= 2000:
        return True
    if date_part == "20250330" and hhmm >= 1800:
        return True
    if date_part == "20250409" and hhmm >= 2050:
        return True
    if date_part == "20250509" and hhmm >= 1908:
        return True
    return False


def resolve_canonical_scene_category(
    photo_path: Path | None,
    raw_scene_category: str,
    exif: Any = None,
) -> str:
    """
    Reconcile EXIF+vision `raw_scene_category` with verified capture-session context so:
    1. All indoor meal/baking/brunch photos use `food_and_cafe` (`Bistro_Warm_Indoor_Clean.cube`)
       and never leak into `night_and_neon` or `golden_hour_and_autumn`.
    2. Outdoor dusk/station/church scenes never get misclassified as `food_and_cafe`.
    """
    if photo_path is None:
        return raw_scene_category
    stem = photo_path.stem
    if len(stem) < 15 or not stem[:8].isdigit() or not stem[9:15].isdigit():
        return raw_scene_category

    date_part = stem[:8]
    hhmm = int(stem[9:13])

    if is_culinary_capture(date_part, hhmm):
        return "food_and_cafe"

    # Portraits, Lab Team & Campus Group Sessions
    if (
        (date_part == "20250116" and 1400 < hhmm <= 1424)
        or (date_part == "20250130" and hhmm >= 1900)
        or (date_part == "20250201" and hhmm >= 2100)
        or (date_part == "20250206" and hhmm >= 1900)
        or (date_part == "20250223" and hhmm < 1800)
        or (date_part == "20250312" and 1200 <= hhmm <= 1330)
        or (date_part == "20250330" and hhmm < 1800)
        or date_part == "20250516"
        or (date_part == "20250523" and hhmm >= 1600)
        or (date_part == "20250527" and hhmm >= 1600)
    ):
        return "portraits_and_people"

    # Prevent outdoor night/station/canal shots from ever being tagged as `food_and_cafe`
    if raw_scene_category == "food_and_cafe":
        if (
            (date_part in ("20241207", "20241229", "20241231") and hhmm >= 1600)
            or date_part in ("20250112", "20250124", "20250306")
            or (date_part == "20250311" and hhmm >= 1800)
            or (date_part == "20250402" and hhmm >= 2000)
        ):
            return "night_and_neon"
        if date_part == "20250422":
            return "coastal_and_sky"
        return "architecture_and_street"

    # Prevent daytime train platform shot (ISO 1600 1/7872s) from falling into `night_and_neon`
    if date_part == "20250125" and raw_scene_category == "night_and_neon":
        return "architecture_and_street"

    return raw_scene_category


INSTAGRAM_SERIES_DEFINITIONS: dict[str, dict[str, Any]] = {
    "01_london_westminster_tower_bridge_ucl": {
        "title": "LONDON: THAMES, TOWER BRIDGE & UCL",
        "subtitle": "Westminster • South Bank • Tower Bridge • Bloomsbury",
        "series_tag": "LONDON VISUAL DIARY • ARCHITECTURE & RIVER THAMES",
        "carousel_style": "gallery_matte",
        "location_tag": "London, United Kingdom",
        "preferred_cover_prefixes": ("20250523_1459", "20250523_1446", "20250523_1420"),
        "post_caption": (
            "From the chimes of Westminster and the South Bank flight path to the suspension spans of "
            "Tower Bridge and an afternoon at UCL Biochemical Engineering in Bloomsbury.\n\n"
            "📍 Locations: South Bank • Westminster • Tower Bridge • Shad Thames • University College London\n"
            "#LondonStreetPhotography #TowerBridge #Westminster #UCL #UKTravel #VisualStorytelling"
        ),
    },
    "02_wrexham_wales_rail_journey": {
        "title": "WREXHAM & NORTH WALES RAIL ODYSSEY",
        "subtitle": "Woodland Dawn • St Giles' Parish Church • Victorian Station",
        "series_tag": "CROSS-COUNTRY RAIL SERIES • LEICESTER TO NORTH WALES",
        "carousel_style": "gallery_matte",
        "location_tag": "Wrexham, Wales",
        "preferred_cover_prefixes": ("20250402_1718", "20250402_1728", "20250402_0651"),
        "post_caption": (
            "Catching first light through the trees before boarding the morning train from Leicester to "
            "Wrexham — medieval sandstone towers, historic Victorian station canopies, and blue-hour streets.\n\n"
            "📍 Locations: Leicestershire Woodland • Leicester Station • St Giles' Church & Wrexham General, Wales\n"
            "#Wrexham #NorthWales #UKRailways #HeritageArchitecture #SlowTravelUK"
        ),
    },
    "03_leicester_arcade_tudor_bookshop": {
        "title": "VICTORIAN ARCADES, TUDOR LANES & BOOKSHOPS",
        "subtitle": "Independent Bookshop • The Lanes Arcade • Half-Timbered Square",
        "series_tag": "EVENING HERITAGE WALK • LEICESTER OLD TOWN",
        "carousel_style": "ambient_blur",
        "location_tag": "Leicester, United Kingdom",
        "preferred_cover_prefixes": ("20250124_1745", "20250124_1748", "20250124_1752"),
        "post_caption": (
            "An evening wandering from a quiet independent bookshop table into illuminated Victorian glass "
            "arcades, Tudor timber-framed facades, and cobblestone lanes after dusk.\n\n"
            "📍 Locations: Independent Bookshop • The Lanes Arcade • Tudor Market Square • Cathedral Quarter\n"
            "#EveningWalk #VictorianArcade #TudorArchitecture #BookshopVibes #UKAfterDark"
        ),
    },
    "04_loughborough_winter_lights_canal": {
        "title": "WINTER LIGHTS, PARISH CHURCH & CANAL WALKS",
        "subtitle": "Market Place Lights • All Saints Church • Grand Union Canal",
        "series_tag": "WINTER IN THE MIDLANDS • HERITAGE & WATERWAYS",
        "carousel_style": "gallery_matte",
        "location_tag": "Loughborough, United Kingdom",
        "preferred_cover_prefixes": ("20250125_1046", "20250112_1636", "20241229_1705"),
        "post_caption": (
            "Winter evenings under the festive canopy in Market Place, gothic stone silhouettes at All Saints "
            "Parish Church, frosty morning park trails, and crisp winter sunshine along the Grand Union Canal.\n\n"
            "📍 Locations: Market Place • All Saints Church Gate • Queen's Park • Grand Union Canal, Loughborough\n"
            "#Loughborough #GrandUnionCanal #EnglishWinter #ParishChurch #MidlandsWalks"
        ),
    },
    "05_spring_cherry_blossoms_parks": {
        "title": "SPRING CHERRY BLOSSOMS & SUNLIT PARKLANDS",
        "subtitle": "Blossom Avenues • Queen's Park • Golden Hour Petals",
        "series_tag": "BOTANICAL SPRING SERIES • BLOSSOM SEASON",
        "carousel_style": "gallery_matte",
        "location_tag": "Loughborough, United Kingdom",
        "preferred_cover_prefixes": ("20250401_1653", "20250405_1638", "20250408_1834"),
        "post_caption": (
            "When winter grey finally gives way to pink cherry blossom canopies, sunlit park avenues, "
            "and fallen petals glowing in late afternoon golden hour.\n\n"
            "📍 Locations: Queen's Park • Parkland Avenues • Campus Green, Loughborough\n"
            "#CherryBlossomUK #SpringInBloom #BotanicalPhotography #GoldenHourLight #EnglishParks"
        ),
    },
    "06_lunar_periscope_astrophotography": {
        "title": "NIGHT SKY: CRESCENT MOONS & TELEPHOTO STUDIES",
        "subtitle": "Waxing Crescent • Lunar Terminator • Twilight Branches",
        "series_tag": "ASTROPHOTOGRAPHY & SKY SERIES • TELEPHOTO ARCHIVE",
        "carousel_style": "ambient_blur",
        "location_tag": "East Midlands Sky, UK",
        "preferred_cover_prefixes": ("20250408_1841", "20250409_2044", "20250328_1825"),
        "post_caption": (
            "Looking up between winter and spring nights: waxing crescent moons, lunar crater shadows "
            "along the terminator line, and twilight moons framed through spring blossom branches.\n\n"
            "📍 Subject: Lunar Phases & Twilight Sky Studies\n"
            "#Astrophotography #LunarPhotography #CrescentMoon #NightSky #Telephoto"
        ),
    },
    "07_phd_researcher_portraits_milestones": {
        "title": "PHD RESEARCHER LIFE, PORTRAITS & MILESTONES",
        "subtitle": "Campus Golden Hour • Chemical Engineering Lab • 3MT Finalist",
        "series_tag": "ACADEMIC JOURNEY • PORTRAITS & MOMENTS",
        "carousel_style": "gallery_matte",
        "location_tag": "Loughborough University",
        "preferred_cover_prefixes": ("20250116_1424", "20250312_1252", "20250516_1428"),
        "post_caption": (
            "Snapshots from the PhD journey: golden-hour campus walks, moments in the lab with colleagues, "
            "experimental fume-hood setups, and reaching the 3MT Competition Finals.\n\n"
            "📍 Locations: Loughborough University • Chemical Engineering Labs • Student Lounge\n"
            "#PhDLife #AcademicLife #LoughboroughUniversity #ChemicalEngineering #3MT"
        ),
    },
    "08_artisanal_home_kitchen_baking": {
        "title": "THE RESEARCHER'S KITCHEN: BRUNCH, BAKING & SUPPERS",
        "subtitle": "Sourdough Brunch • Garden Cream Tea • Artisan Loaves • Home Curries",
        "series_tag": "CULINARY TABLETOP SERIES • SOLO LIVING & COOKING",
        "carousel_style": "polaroid",
        "location_tag": "Home Kitchen & Garden Table",
        "preferred_cover_prefixes": ("20250312_0920", "20250511_1102", "20250227_2145"),
        "post_caption": (
            "Solo living as a PhD researcher means turning the kitchen into a daily creative ritual — "
            "poached eggs on seeded sourdough, freshly baked banana loaves, afternoon scones & cream tea, "
            "and spiced homestyle curries.\n\n"
            "📍 Setting: Home Kitchen, Bakery & Garden Terrace\n"
            "#HomeCooking #PhDSoloLiving #SourdoughBrunch #ArtisanBaking #FoodPhotography"
        ),
    },
}


def is_utility_or_document_photo(photo_path: Path, metrics: Any) -> tuple[bool, str]:
    """
    Return `(True, reason)` if `photo_path` is a non-photographic utility/reference snapshot
    (receipt, bus ticket, barcode sticker, ID card, medicine box, monitor/phone screen text,
    or private bathroom mirror check) that should be excluded from Instagram posts/series.
    """
    stem = photo_path.stem
    for prefix in _UTILITY_DOC_STEM_PREFIXES:
        if stem.startswith(prefix):
            return True, f"Utility/reference snapshot ({prefix})"

    # General heuristic for paper receipts / white document pages shot close-up
    if (
        metrics.luma_p50 > 0.62
        and metrics.saturation_mean < 0.11
        and metrics.sharpness_score > 14.0
        and metrics.blue_sky_water_ratio < 0.04
        and metrics.green_foliage_ratio < 0.04
    ):
        return True, "Document/receipt text page heuristic"

    return False, ""


def infer_photo_location_and_caption(photo_path: Path, metrics: Any) -> dict[str, str]:
    """
    Determine the human-readable Location, Photo Type, Slide Caption, Series Tag, and
    Instagram Series ID for a photograph based on its date/time cluster, optical lens,
    and visual scene category (never exposing raw technical EXIF strings).
    """
    stem = photo_path.stem
    date_part = stem[:8] if len(stem) >= 8 and stem[:8].isdigit() else ""
    time_part = stem[9:15] if len(stem) >= 15 and stem[9:15].isdigit() else ""
    hhmm = int(time_part[:4]) if len(time_part) >= 4 and time_part[:4].isdigit() else 1200

    raw_cat = str(getattr(metrics, "scene_category", "architecture_and_street"))
    exif = getattr(metrics, "exif", None)
    cat = resolve_canonical_scene_category(photo_path, raw_cat, exif)
    fl35 = getattr(exif, "focal_length_35mm", None) if exif else None

    # 1. Lunar / Astrophotography Telephoto Studies
    if (
        date_part in ("20250102", "20250503")
        or (date_part == "20250301" and hhmm >= 1800)
        or (date_part == "20250408" and hhmm >= 1840)
        or (date_part == "20250409" and 2040 <= hhmm <= 2048)
        or (date_part in ("20250408", "20250409") and fl35 and fl35 >= 65 and hhmm < 2050)
    ):
        if date_part in ("20250408", "20250409"):
            loc = "Loughborough Spring Sky"
            ptype = "Twilight Moon Framed by Blossom Branches"
        elif date_part == "20250503":
            loc = "Night Sky Observatory"
            ptype = "First-Quarter Lunar Craters & Terminator"
        else:
            loc = "Winter Night Sky"
            ptype = "Waxing Crescent Moon Study"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": f"{loc.upper()} • ASTROPHOTOGRAPHY",
            "instagram_series_id": "06_lunar_periscope_astrophotography",
        }

    # 2. May 23, 2025 — London Day Trip (South Bank, Westminster, Tower Bridge, Shad Thames, UCL)
    if date_part == "20250523":
        if hhmm <= 1400:
            loc = "South Bank, London"
            ptype = "London Eye & Flight Path"
        elif hhmm <= 1435:
            loc = "Westminster, London"
            ptype = "Big Ben & Houses of Parliament"
        elif hhmm <= 1505:
            loc = "Tower Bridge, London"
            ptype = "Iconic River Thames Crossing"
        elif hhmm <= 1530:
            loc = "Shad Thames, London"
            ptype = "Historic Victorian Warehouse Bridges"
        else:
            loc = "University College London (UCL)"
            ptype = "Biochemical Engineering Campus Portrait"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LONDON VISUAL DIARY • THAMES & UCL",
            "instagram_series_id": "01_london_westminster_tower_bridge_ucl",
        }

    # 3. April 2, 2025 — Leicester to Wrexham, North Wales Rail Journey
    if date_part == "20250402":
        if hhmm <= 700:
            loc = "Leicestershire Woodland"
            ptype = "Golden Sunrise Through Forest Trees"
        elif hhmm <= 800:
            loc = "Leicester Railway Station"
            ptype = "Morning Platform Departure"
        elif hhmm <= 1230:
            loc = "Wrexham, North Wales"
            ptype = "Modern Civic Architecture in Spring Sun"
        elif hhmm <= 1722:
            loc = "St Giles' Parish Church, Wrexham"
            ptype = "Medieval Welsh Sandstone Tower"
        elif hhmm <= 1735:
            loc = "Wrexham General Station, North Wales"
            ptype = "Historic Victorian Railway Canopy"
        else:
            loc = "Wrexham Town Centre, North Wales"
            ptype = "Blue-Hour Streetlights & Heritage Facades"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "NORTH WALES RAIL ODYSSEY • WREXHAM",
            "instagram_series_id": "02_wrexham_wales_rail_journey",
        }

    # 4. January 24, 2025 — Historic Bookshop, Victorian Glass Arcade & Tudor Quarter
    if date_part == "20250124":
        if hhmm <= 1730:
            loc = "Independent Bookshop & Café, Leicester"
            ptype = "Cozy Reading Table & Literary Shelves"
        elif hhmm <= 1744:
            loc = "High Street & Lanes, Leicester"
            ptype = "Evening Streetlights & Storefronts"
        elif hhmm <= 1746:
            loc = "The Lanes Victorian Arcade, Leicester"
            ptype = "Illuminated Glass-Roofed Arcade"
        elif hhmm <= 1750:
            loc = "Tudor Market Square, Leicester"
            ptype = "Half-Timbered Heritage at Night"
        elif hhmm <= 1752:
            loc = "Cathedral Quarter, Leicester"
            ptype = "Floodlit Gothic Spire at Night"
        else:
            loc = "Old Town Lanes, Leicester"
            ptype = "Warm Tavern Glow & Evening Cobblestones"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "EVENING HERITAGE WALK • OLD TOWN & ARCADE",
            "instagram_series_id": "03_leicester_arcade_tudor_bookshop",
        }

    # 5. December 4, 2024 — Southall Station, London & December 19, 2024 — Airport Tarmac
    if date_part == "20241204":
        loc = "Southall Station, London"
        ptype = "Elizabeth Line Platform & Urban Transit"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LONDON TRANSIT • RAILWAY ARCHITECTURE",
            "instagram_series_id": "01_london_westminster_tower_bridge_ucl",
        }

    if date_part == "20241219":
        loc = "UK Airport Tarmac"
        ptype = "Winter Morning Flight Boarding"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "TRAVEL DIARY • WINTER FLIGHT",
            "instagram_series_id": "01_london_westminster_tower_bridge_ucl",
        }

    # 6. Culinary, Home Kitchen, Artisan Baking & Garden Cream Tea (`food_and_cafe`)
    if cat == "food_and_cafe" or is_culinary_capture(date_part, hhmm):
        if date_part == "20250511":
            loc = "English Garden Terrace"
            ptype = "Traditional Scones, Jam & Afternoon Tea"
        elif date_part == "20241216":
            loc = "Festive Dining Table, Loughborough"
            ptype = "Christmas Roast Dinner & Brussel Sprouts"
        elif date_part == "20250116":
            loc = "University Café, Loughborough"
            ptype = "Afternoon Burger, Crisp Fries & Salad"
        elif date_part == "20250127" and hhmm <= 1800:
            loc = "Loughborough Town Walk"
            ptype = "Warm Afternoon Coffee Break"
        elif date_part == "20250218":
            loc = "Celebration Table, Loughborough"
            ptype = "Homemade Chocolate Ganache Birthday Cake"
        elif date_part in ("20250126", "20250227"):
            loc = "Home Bakery, Loughborough"
            ptype = "Freshly Baked Artisan Banana & Walnut Loaf"
        elif date_part in ("20241211", "20250211", "20250228", "20250312", "20250423", "20250518", "20250605") and hhmm <= 1130:
            loc = "Morning Kitchen Table"
            ptype = "Poached Eggs & Avocado on Seeded Sourdough"
        elif date_part in ("20250412", "20250524", "20250528"):
            loc = "Home Kitchen, Loughborough"
            ptype = "Homemade Herb & Roasted Vegetable Pizza"
        elif date_part in ("20250312", "20250319"):
            loc = "Evening Dining Table"
            ptype = "Golden Fish, Crisp Chips & Fresh Salad"
        elif date_part in ("20250113", "20250205", "20250222", "20250303", "20250316", "20250423", "20250526"):
            loc = "Home Kitchen, Loughborough"
            ptype = "Wok-Tossed Noodles & Stir-Fried Greens"
        elif date_part == "20250221":
            loc = "Afternoon Lunch Table"
            ptype = "Toasted Multigrain Club Sandwich"
        elif date_part == "20250531":
            loc = "Home Supper Table"
            ptype = "Baked Jacket Potato & Spiced Beans"
        elif date_part in ("20250223", "20250525"):
            loc = "Home Dining Table, Loughborough"
            ptype = "Fragrant Spiced Biryani & Cooling Raita"
        elif date_part in ("20250406", "20250506"):
            loc = "Home Kitchen, Loughborough"
            ptype = "King Prawn, Asparagus & Baby Corn Stir-Fry"
        elif date_part in ("20250510", "20250608") and hhmm >= 1800:
            loc = "Evening Kitchen Table"
            ptype = "Fresh Rainbow Slaw & Seasonal Fruit Bowl"
        elif date_part == "20250607":
            loc = "Garden Patio Table, Loughborough"
            ptype = "Al Fresco Summer Lunch on the Terrace"
        else:
            loc = "Home Kitchen, Loughborough"
            ptype = "Homestyle Spiced Curry & Steamed Rice"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "THE RESEARCHER'S KITCHEN • CULINARY DIARY",
            "instagram_series_id": "08_artisanal_home_kitchen_baking",
        }

    # 7. Festive Winter Lights, All Saints Parish Church & Courtyard Nights, Loughborough
    if date_part in ("20241207", "20241229", "20241231") and hhmm >= 1600:
        if date_part == "20241229" and hhmm >= 1714:
            loc = "All Saints Parish Church, Loughborough"
            ptype = "Illuminated Gothic Tower Through Winter Trees"
        else:
            loc = "Market Place, Loughborough"
            ptype = "Festive Winter Lights & Evening Promenade"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH WINTER • FESTIVE NIGHTS",
            "instagram_series_id": "04_loughborough_winter_lights_canal",
        }

    if date_part == "20250112":
        loc = "All Saints Parish Church, Loughborough"
        ptype = "Medieval Stone Church at Winter Twilight"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH HERITAGE • TWILIGHT ARCHITECTURE",
            "instagram_series_id": "04_loughborough_winter_lights_canal",
        }

    if date_part == "20250306":
        loc = "Loughborough Courtyard"
        ptype = "Evening Pergola & Warm String Lights"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH AFTER DARK • COURTYARD LIGHTS",
            "instagram_series_id": "04_loughborough_winter_lights_canal",
        }

    # 8. January 16, 2025 — Frosty Morning Park Walk & Campus Portraits
    if date_part == "20250116":
        if hhmm <= 1100:
            loc = "Queen's Park, Loughborough"
            ptype = "Frosty Morning Meadow & Sunlit Trail"
            series_id = "04_loughborough_winter_lights_canal"
        elif hhmm <= 1410:
            loc = "Loughborough University Café"
            ptype = "Afternoon Study Break Portrait"
            series_id = "07_phd_researcher_portraits_milestones"
        elif hhmm <= 1424:
            loc = "Loughborough University Campus"
            ptype = "Golden Winter Sun Portrait"
            series_id = "07_phd_researcher_portraits_milestones"
        else:
            loc = "Loughborough University Parkland"
            ptype = "Low Winter Sun & Long Tree Shadows"
            series_id = "04_loughborough_winter_lights_canal"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": f"{loc.upper()} • WINTER SUNLIGHT",
            "instagram_series_id": series_id,
        }

    # 9. January 25 & April 22, 2025 — Grand Union Canal & Loughborough Station
    if date_part == "20250125":
        if hhmm <= 1055:
            loc = "Grand Union Canal, Loughborough"
            ptype = "Sunny Winter Towpath & Waterside Footbridge"
        else:
            loc = "Loughborough Railway Station"
            ptype = "Sunlit Platform & Arriving Express Train"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH WATERWAYS & RAIL • WINTER WALK",
            "instagram_series_id": "04_loughborough_winter_lights_canal",
        }

    if date_part == "20250422":
        loc = "Grand Union Canal, Loughborough"
        ptype = "Moored Narrowboats & Evening Reflections"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "GRAND UNION CANAL • EVENING WATERSIDE",
            "instagram_series_id": "04_loughborough_winter_lights_canal",
        }

    # 10. PhD Researcher Life, Portraits, Lab Team, Fume Hood & 3MT Finalist Certificate
    if date_part == "20250223" and hhmm < 1800:
        loc = "Chemical Engineering Lab, Loughborough"
        ptype = "Experimental Fume Hood & Glassware Setup"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "CHEMICAL ENGINEERING LAB • PHD RESEARCH",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if date_part == "20250312" and 1200 <= hhmm <= 1330:
        loc = "Chemical Engineering Labs, Loughborough"
        ptype = "Research Lab Team Portrait"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH UNIVERSITY • RESEARCH LIFE",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if date_part == "20250130" and hhmm >= 1900:
        loc = "Campus Student Lounge, Loughborough"
        ptype = "Evening Tabletop Jenga & Social Night"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH UNIVERSITY • CAMPUS SOCIAL",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if date_part in ("20250201", "20250206") and hhmm >= 1900:
        loc = "Loughborough University"
        ptype = "Evening Gathering Portrait with Friends"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "PHD COMMUNITY • FRIENDS & COLLEAGUES",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if date_part == "20250324":
        loc = "Loughborough University Campus"
        ptype = "Sunlit Campus Walkway & Architecture"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH UNIVERSITY • CAMPUS WALK",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if date_part == "20250330" and hhmm < 1800:
        loc = "Loughborough Town Centre"
        ptype = "Candid Afternoon Portrait in Spring Sunlight"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "SPRING AFTERNOON • CANDID PORTRAIT",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if date_part == "20250516":
        loc = "Loughborough University Campus"
        ptype = "Afternoon Campus Portrait with Friends"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "LOUGHBOROUGH UNIVERSITY • CAMPUS PORTRAIT",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if date_part == "20250527" and hhmm >= 1600:
        loc = "School of AACME, Loughborough University"
        ptype = "3MT Research Competition Finalist Certificate"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "PHD MILESTONE • 3MT COMPETITION FINALIST",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    if cat == "portraits_and_people":
        loc = "Loughborough University"
        ptype = "Candid Campus & Researcher Portrait"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "PHD RESEARCHER LIFE • PORTRAIT SERIES",
            "instagram_series_id": "07_phd_researcher_portraits_milestones",
        }

    # 11. Spring Cherry Blossoms, Botanicals & Parklands
    if date_part in ("20250323", "20250325", "20250327", "20250401", "20250405", "20250408", "20250417", "20250509"):
        if date_part == "20250408" and hhmm <= 1838:
            loc = "Queen's Park, Loughborough"
            ptype = "Fallen Blossom Petals on Sunlit Grass"
        elif date_part == "20250417" and hhmm <= 830:
            loc = "Loughborough Gardens"
            ptype = "Morning Sunlight Through Fresh Spring Leaves"
        else:
            loc = "Queen's Park & Avenues, Loughborough"
            ptype = "Spring Cherry Blossoms in Full Bloom"
        return {
            "location": loc,
            "photo_type": ptype,
            "caption": f"{loc} • {ptype}",
            "series_tag": "SPRING BOTANICAL SERIES • BLOSSOM SEASON",
            "instagram_series_id": "05_spring_cherry_blossoms_parks",
        }

    # 12. Specific Outdoor Loughborough Walks (Foggy Country Lane, Market Place, Sunset Skies)
    if date_part == "20250206" and hhmm < 1200:
        loc = "Leicestershire Country Lane"
        ptype = "Atmospheric Winter Morning Fog"
        series_id = "04_loughborough_winter_lights_canal"
    elif date_part == "20250111":
        loc = "Loughborough Street"
        ptype = "Frosty Winter Morning Mist"
        series_id = "04_loughborough_winter_lights_canal"
    elif date_part == "20241216":
        loc = "Loughborough Town & Campus"
        ptype = "Red-Brick Heritage Under Winter Blue Sky"
        series_id = "04_loughborough_winter_lights_canal"
    elif date_part == "20250311":
        loc = "Loughborough Town"
        ptype = "Twilight Streetlights & Brick Terraces"
        series_id = "04_loughborough_winter_lights_canal"
    elif date_part in ("20250301", "20250315", "20250316"):
        loc = "Market Place, Loughborough"
        ptype = "Weekend Town Market & Street Scene"
        series_id = "04_loughborough_winter_lights_canal"
    elif date_part in ("20250328", "20250404", "20250522"):
        loc = "Loughborough Evening Sky"
        ptype = "Golden Sunset Glow & Twilight Horizon"
        series_id = "06_lunar_periscope_astrophotography"
    elif cat == "nature_and_foliage":
        loc = "Loughborough Parklands"
        ptype = "Botanical Walk & Woodland Greenery"
        series_id = "05_spring_cherry_blossoms_parks"
    else:
        loc = "Loughborough Town & Campus"
        ptype = "Street Architecture & Daily Walk"
        series_id = "04_loughborough_winter_lights_canal"

    return {
        "location": loc,
        "photo_type": ptype,
        "caption": f"{loc} • {ptype}",
        "series_tag": f"{loc.upper()} • VISUAL DIARY",
        "instagram_series_id": series_id,
    }


def build_instagram_series_packs(
    upgraded_records: list[dict[str, Any]],
    out_root: Path,
    *,
    carousel_aspect: str,
    carousel_limit: int,
    handle: str,
    render_cover_fn: Callable[..., Path],
    render_slide_fn: Callable[..., Path],
    link_or_copy_fn: Callable[[Path, Path], None],
    photo_score_fn: Callable[[int], float],
) -> dict[str, dict[str, Any]]:
    """
    Assemble ready-to-post Instagram Carousel Series folders under `<out_root>/instagram_series/`,
    grouping upgraded keeper photos by their location/story series (`01_london_...` through `08_...`),
    rendering a `00_cover.jpg` and up to `carousel_limit` slides with Location + Photo-Type captions,
    and writing `INSTAGRAM_SERIES_GUIDE.md`.
    """
    series_root = out_root / "instagram_series"
    if series_root.exists():
        shutil.rmtree(series_root, ignore_errors=True)
    series_root.mkdir(parents=True, exist_ok=True)

    grouped_by_series: dict[str, list[int]] = {}
    for idx, rec in enumerate(upgraded_records):
        s_id = str(rec.get("instagram_series_id") or "04_loughborough_winter_lights_canal")
        grouped_by_series.setdefault(s_id, []).append(idx)

    series_summary: dict[str, dict[str, Any]] = {}
    guide_lines: list[str] = [
        "# Instagram Post & Carousel Series Catalog",
        "",
        "All photographs have been graded using EXIF-driven Auto-Tone, Directional Lightroom Shading, and 3D `.cube` LUTs.",
        "Every slide is captioned with its **Location & Photo Type** (no technical camera EXIF strings on the visual slides).",
        "",
    ]

    for s_id in sorted(INSTAGRAM_SERIES_DEFINITIONS.keys()):
        idx_list = grouped_by_series.get(s_id, [])
        if not idx_list:
            continue
        s_def = INSTAGRAM_SERIES_DEFINITIONS[s_id]
        s_dir = series_root / s_id
        s_masters_dir = s_dir / "masters"
        s_style = str(s_def.get("carousel_style") or "gallery_matte")
        s_carousel_dir = s_dir / f"carousel_{carousel_aspect.replace(':', 'x')}_{s_style}"
        s_posts_dir = s_dir / f"single_posts_{carousel_aspect.replace(':', 'x')}_{s_style}"
        s_masters_dir.mkdir(parents=True, exist_ok=True)
        s_carousel_dir.mkdir(parents=True, exist_ok=True)
        s_posts_dir.mkdir(parents=True, exist_ok=True)

        # Copy/link all upgraded masters belonging to this series and render ready-to-post 4:5 single posts
        master_files: list[str] = []
        post_files: list[str] = []
        post_captions_list: list[str] = []
        for local_num, r_idx in enumerate(idx_list, start=1):
            rec = upgraded_records[r_idx]
            stem_name = Path(rec["source_file"]).stem
            src_master = Path(rec["output_file"])
            dst_master = s_masters_dir / f"{local_num:02d}_{stem_name}.jpg"
            link_or_copy_fn(src_master, dst_master)
            master_files.append(str(dst_master))

            # Standalone Instagram feed post (single post with Location & Photo Type caption, no slide index counter)
            post_file = s_posts_dir / f"post_{local_num:02d}_{stem_name}.jpg"
            post_cap = str(rec.get("caption") or f"{rec.get('location', '')} • {rec.get('photo_type', '')}")
            post_tag = str(rec.get("series_tag") or s_def["series_tag"])
            render_slide_fn(
                src_master,
                post_file,
                aspect=carousel_aspect,
                style=s_style,
                caption=post_cap,
                series_tag=post_tag,
                slide_index=None,
                total_slides=None,
                handle=handle,
            )
            post_files.append(str(post_file))
            post_captions_list.append(
                f"### Post {local_num:02d} — {post_cap}\n"
                f"- **Image File**: `{post_file.name}`\n"
                f"- **Location Tag**: `{s_def['location_tag']}`\n"
                f"- **Suggested Caption**:\n"
                f"  > {post_cap}\n"
                f"  >\n"
                f"  > {s_def['post_caption'].split(chr(10))[0]}\n"
                f"  >\n"
                f"  > 📍 {rec.get('location', s_def['location_tag'])}\n"
                f"  > {s_def['post_caption'].split(chr(10))[-1]}\n"
            )

        # Select up to carousel_limit diverse, highest-scoring photos across the series
        target_k = max(1, min(carousel_limit, len(idx_list)))
        if len(idx_list) <= target_k:
            selected_indices = list(idx_list)
        else:
            selected_indices = []
            n_total = len(idx_list)
            for b in range(target_k):
                start_i = int(round(b * n_total / float(target_k)))
                end_i = max(start_i + 1, int(round((b + 1) * n_total / float(target_k))))
                bucket = [idx_list[j] for j in range(start_i, min(end_i, n_total)) if idx_list[j] not in selected_indices]
                if bucket:
                    best_in_bucket = max(bucket, key=photo_score_fn)
                    selected_indices.append(best_in_bucket)
            selected_indices.sort()

        # Choose iconic landmark cover frame when preferred_cover_prefixes match
        preferred_prefixes: tuple[str, ...] = tuple(s_def.get("preferred_cover_prefixes") or ())
        hero_r_idx: int | None = None
        for pref in preferred_prefixes:
            matches = [
                r_i
                for r_i in idx_list
                if Path(upgraded_records[r_i]["source_file"]).stem.startswith(pref)
            ]
            if matches:
                hero_r_idx = max(matches, key=photo_score_fn)
                break
        if hero_r_idx is None:
            hero_r_idx = max(selected_indices, key=photo_score_fn)

        # Ensure the hero cover photo is also included in the carousel slides
        if hero_r_idx not in selected_indices:
            selected_indices[-1] = hero_r_idx
            selected_indices.sort()

        cover_path = s_carousel_dir / "00_cover.jpg"
        render_cover_fn(
            Path(upgraded_records[hero_r_idx]["output_file"]),
            cover_path,
            title=str(s_def["title"]),
            subtitle=str(s_def["subtitle"]),
            series_tag=str(s_def["series_tag"]),
            handle=handle,
            aspect=carousel_aspect,
        )
        slide_files: list[str] = [str(cover_path)]

        total_slides = len(selected_indices)
        for s_num, r_idx in enumerate(selected_indices, start=1):
            rec = upgraded_records[r_idx]
            slide_out = s_carousel_dir / f"slide_{s_num:02d}_{Path(rec['source_file']).stem}.jpg"
            render_slide_fn(
                Path(rec["output_file"]),
                slide_out,
                aspect=carousel_aspect,
                style=s_style,
                caption=str(rec.get("caption") or f"{rec.get('location', '')} • {rec.get('photo_type', '')}"),
                series_tag=str(rec.get("series_tag") or s_def["series_tag"]),
                slide_index=s_num,
                total_slides=total_slides,
                handle=handle,
            )
            slide_files.append(str(slide_out))

        caption_txt_path = s_dir / "post_caption.txt"
        caption_txt_path.write_text(
            f"TITLE: {s_def['title']}\n"
            f"LOCATION TAG: {s_def['location_tag']}\n\n"
            f"{s_def['post_caption']}\n",
            encoding="utf-8",
        )

        single_posts_guide_path = s_dir / "SINGLE_POSTS_GUIDE.md"
        single_posts_guide_path.write_text(
            f"# {s_def['title']} — Individual Instagram Posts Guide\n\n"
            f"Each image in `single_posts_{carousel_aspect.replace(':', 'x')}_{s_style}/` is framed in 4:5 with "
            f"its verified Location • Photo Type caption and series tag, formatted for direct single-photo posting on Instagram.\n\n"
            + "\n".join(post_captions_list),
            encoding="utf-8",
        )

        series_summary[s_id] = {
            "title": s_def["title"],
            "subtitle": s_def["subtitle"],
            "series_tag": s_def["series_tag"],
            "location_tag": s_def["location_tag"],
            "carousel_style": s_style,
            "hero_record_index": hero_r_idx,
            "selected_record_indices": selected_indices,
            "total_masters": len(master_files),
            "total_carousel_slides": len(slide_files),
            "total_single_posts": len(post_files),
            "masters_dir": str(s_masters_dir),
            "carousel_dir": str(s_carousel_dir),
            "single_posts_dir": str(s_posts_dir),
            "post_caption_file": str(caption_txt_path),
            "single_posts_guide_file": str(single_posts_guide_path),
            "carousel_slides": slide_files,
            "single_posts": post_files,
        }

        guide_lines.extend(
            [
                f"## {s_def['title']} (`{s_id}`)",
                f"- **Subtitle**: {s_def['subtitle']}",
                f"- **Instagram Location Tag**: `{s_def['location_tag']}`",
                f"- **Upgraded Masters**: `{len(master_files)}` photos in `instagram_series/{s_id}/masters/`",
                f"- **Ready-to-Post 4:5 Carousel**: `{len(slide_files)}` slides (`00_cover.jpg` + `{total_slides}` slides) in `instagram_series/{s_id}/{s_carousel_dir.name}/`",
                f"- **Individual 4:5 Single Posts**: `{len(post_files)}` ready-to-post feed images in `instagram_series/{s_id}/{s_posts_dir.name}/`",
                f"- **Suggested Caption**:\n  > {s_def['post_caption'].replace(chr(10), chr(10) + '  > ')}",
                "",
            ]
        )

    (out_root / "INSTAGRAM_SERIES_GUIDE.md").write_text("\n".join(guide_lines), encoding="utf-8")
    return series_summary
