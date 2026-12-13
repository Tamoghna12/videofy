"""Create an editable Drift project from a Videofy finishing package."""

import argparse
import json
from pathlib import Path

from video_templates.integrations.drift import DriftMcpClient, create_drift_project, locate_drift_executable


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--drift", type=Path, default=None, help="Optional drift.exe override")
    args = parser.parse_args()
    executable = args.drift.resolve() if args.drift else locate_drift_executable(ROOT)
    log_path = args.output.resolve().with_suffix(".drift.log")
    with DriftMcpClient(executable, log_file=log_path) as client:
        result = create_drift_project(client, args.manifest, args.output)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
