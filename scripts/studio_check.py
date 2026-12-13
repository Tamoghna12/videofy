"""Unified Videofy studio preflight CLI (Intel Arc QSV, FFmpeg HDR, TTS/Whisper, Cavalry, OpenReel MCP)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from video_templates.integrations.studio import format_studio_check, run_studio_check


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Videofy local hardware and studio app integrations.")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output.")
    parser.add_argument("--cavalry-url", type=str, default="http://127.0.0.1:8787")
    parser.add_argument("--openreel-endpoint", type=str, default=None)
    args = parser.parse_args()

    report = run_studio_check(
        workspace_root=ROOT,
        cavalry_url=args.cavalry_url,
        openreel_endpoint=args.openreel_endpoint,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_studio_check(report))
    return 0 if report.get("core_ready") else 1


if __name__ == "__main__":
    raise SystemExit(main())
