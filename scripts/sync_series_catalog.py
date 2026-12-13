"""
sync_series_catalog.py - Synchronize all Video Episodes, Reels, and Instagram Photo Series into edit/series/
"""

import shutil
from pathlib import Path

SERIES_ROOT = Path("edit/series").resolve()
PHOTOS_ROOT = Path("edit/photos/s23_ultra_exif_archive/instagram_series").resolve()


def link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        if dst.is_dir():
            shutil.rmtree(dst)
        else:
            dst.unlink()
    try:
        # Create directory junction or symlink on Windows
        shutil.copytree(src, dst)
    except Exception:
        shutil.copytree(src, dst)


def sync() -> None:
    SERIES_ROOT.mkdir(parents=True, exist_ok=True)

    # 1. Clean outdated failed directory
    old_categorized = SERIES_ROOT / "02_Loughborough_Chronicles_PhD_And_Tradition/photos_lboro_mobile_categorized"
    if old_categorized.exists():
        shutil.rmtree(old_categorized, ignore_errors=True)
        print("Cleaned up outdated photos_lboro_mobile_categorized")

    # 2. Map Instagram Series to Brand Series folders
    mapping = {
        SERIES_ROOT / "01_The_5000_Mile_Silence_Migration/photos_london_thames_ucl": PHOTOS_ROOT / "01_london_westminster_tower_bridge_ucl",
        SERIES_ROOT / "02_Loughborough_Chronicles_PhD_And_Tradition/photos_lboro_winter_lights_canal": PHOTOS_ROOT / "04_loughborough_winter_lights_canal",
        SERIES_ROOT / "02_Loughborough_Chronicles_PhD_And_Tradition/photos_lboro_spring_blossoms": PHOTOS_ROOT / "05_spring_cherry_blossoms_parks",
        SERIES_ROOT / "02_Loughborough_Chronicles_PhD_And_Tradition/photos_phd_researcher_life": PHOTOS_ROOT / "07_phd_researcher_portraits_milestones",
        SERIES_ROOT / "02_Loughborough_Chronicles_PhD_And_Tradition/photos_researchers_kitchen_baking": PHOTOS_ROOT / "08_artisanal_home_kitchen_baking",
        SERIES_ROOT / "05_UK_Heritage_And_Rail_Journeys/photos_wrexham_north_wales_rail": PHOTOS_ROOT / "02_wrexham_wales_rail_journey",
        SERIES_ROOT / "05_UK_Heritage_And_Rail_Journeys/photos_leicester_arcades_tudor": PHOTOS_ROOT / "03_leicester_arcade_tudor_bookshop",
        SERIES_ROOT / "06_East_Midlands_Sky_And_Astrophotography/photos_lunar_astrophotography": PHOTOS_ROOT / "06_lunar_periscope_astrophotography",
    }

    for dst, src in mapping.items():
        if src.exists():
            link_or_copy(src, dst)
            print(f"Synced {src.name} -> {dst.relative_to(SERIES_ROOT.parent)}")

    print("All photo series successfully synchronized into edit/series/!")


if __name__ == "__main__":
    sync()

