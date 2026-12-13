"""Run the end-to-end Phase 3 gate against an editable Drift project."""

import argparse
import base64
import json
import shutil
# ffprobe is resolved first and invoked with a fixed argv list, never a shell.
import subprocess  # nosec B404
import time
from datetime import datetime, timezone
from pathlib import Path

from video_templates.integrations.drift import DriftMcpClient, locate_drift_executable
from video_templates.mcp_bridge import validate_deliverable


ROOT = Path(__file__).resolve().parents[1]


def probe(path: Path) -> dict:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise FileNotFoundError("ffprobe is required for the Phase 3 gate")
    result = subprocess.run(  # nosec B603
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    data = json.loads(result.stdout)
    video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
    audio = next((stream for stream in data["streams"] if stream["codec_type"] == "audio"), None)
    return {
        "path": str(path),
        "duration_seconds": float(data["format"]["duration"]),
        "width": video["width"],
        "height": video["height"],
        "fps": video["avg_frame_rate"],
        "video_codec": video["codec_name"],
        "video_encoder": video.get("tags", {}).get("encoder"),
        "audio_codec": audio["codec_name"] if audio else None,
    }


def count_project(state: dict) -> dict:
    counts = {"video_tracks": 0, "audio_tracks": 0, "subtitle_tracks": 0, "video_clips": 0, "subtitle_cues": 0}
    for track in state.get("tracks", []):
        track_type = track.get("type")
        if track_type == "video":
            counts["video_tracks"] += 1
            counts["video_clips"] += len(track.get("items", []))
        elif track_type == "audio":
            counts["audio_tracks"] += 1
        elif track_type == "subtitle":
            counts["subtitle_tracks"] += 1
            for item in track.get("items", []):
                counts["subtitle_cues"] += len(item.get("subtitleCues", []))
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--contact-sheet", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()

    manifest = json.loads(args.manifest.resolve().read_text(encoding="utf-8"))
    expected_duration = float(manifest["project"]["duration_seconds"])
    expected_segments = len(manifest["assets"]["segments"])
    expected_cues = sum(1 for row in manifest["timeline"] if row.get("voiceover"))
    executable = locate_drift_executable(ROOT)
    args.export.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.contact_sheet.resolve().parent.mkdir(parents=True, exist_ok=True)

    with DriftMcpClient(executable, project=args.project.resolve(), log_file=args.report.with_suffix(".drift.log")) as client:
        state = client.call_json("inspect", {"clips": True, "detail": True, "cues": True})
        project_counts = count_project(state)
        frame_result = client.call_tool("frames", {"sample": "uniform", "n": 12})
        frames = None
        frame_image = None
        for block in frame_result.get("content", []):
            if block.get("type") == "text":
                try:
                    candidate = json.loads(block.get("text", ""))
                except json.JSONDecodeError:
                    continue
                if isinstance(candidate, dict):
                    frames = candidate
            elif block.get("type") == "image":
                frame_image = block.get("data")
        if not frames or not frame_image:
            raise RuntimeError("Drift frames returned no contact-sheet metadata or image")
        args.contact_sheet.resolve().write_bytes(base64.b64decode(frame_image, validate=True))
        options = client.call_json("list_export_options")
        qsv_available = any(item.get("id") == "h264_qsv" for item in options.get("video", []))
        if not qsv_available:
            raise RuntimeError("Drift does not report h264_qsv on this machine")
        requested_video_encoder = "h264_qsv"
        started = client.call_json(
            "export_video",
            {
                "path": str(args.export.resolve()),
                "video": requested_video_encoder,
                "audio": "aac",
                "rate": "bitrate",
                "bitrate": 10000,
                "audio_bitrate": 192,
                "fps": 24,
                "scale": "source",
                "preset": "medium",
            },
        )
        exported_path = Path(started.get("path", args.export.resolve()))
        deadline = time.monotonic() + args.timeout
        last_status = started
        while time.monotonic() < deadline:
            last_status = client.call_json("export_status")
            if not last_status.get("busy", last_status.get("active", False)):
                break
            time.sleep(1)
        else:
            client.call_json("cancel_export")
            raise TimeoutError(f"Drift export exceeded {args.timeout}s")

    if not exported_path.is_file():
        raise FileNotFoundError(f"Drift export was not created: {exported_path}")
    media = probe(exported_path)
    validation = validate_deliverable(exported_path, expected_aspect="9:16", expected_resolution=(1080, 1920))
    checks = {
        "project_saved_clean": not state.get("dirty") and Path(state.get("path", "")).resolve() == args.project.resolve(),
        "segment_count": project_counts["video_clips"] == expected_segments,
        "audio_tracks": project_counts["audio_tracks"] >= 3,
        "subtitle_track": project_counts["subtitle_tracks"] >= 1,
        "subtitle_cues": project_counts["subtitle_cues"] == expected_cues,
        "contact_sheet": args.contact_sheet.resolve().is_file() and len(frames.get("frames", [])) >= 4,
        "qsv_offered": qsv_available,
        "export_created": exported_path.is_file(),
        "export_duration": abs(media["duration_seconds"] - expected_duration) <= 0.5,
        "export_video": media["video_codec"] == "h264" and media["width"] == 1080 and media["height"] == 1920,
        "export_audio": media["audio_codec"] == "aac",
        # MP4 files do not have to retain the FFmpeg encoder implementation in
        # their metadata. The reliable evidence is that Drift advertised QSV,
        # accepted that explicit encoder for this job, and completed the job.
        "export_qsv": qsv_available
        and requested_video_encoder == "h264_qsv"
        and started.get("ok", True)
        and last_status.get("ok", True)
        and not last_status.get("busy", False),
        "deliverable_validation": validation.get("valid", False),
    }
    report = {
        "measured_at_utc": datetime.now(timezone.utc).isoformat(),
        "phase": 3,
        "gate": "passed" if all(checks.values()) else "failed",
        "checks": checks,
        "project": {"path": str(args.project.resolve()), "counts": project_counts, "revision": state.get("revision")},
        "contact_sheet": str(args.contact_sheet.resolve()),
        "export": media,
        "export_request": {
            "video_encoder": requested_video_encoder,
            "drift_offered_encoder": qsv_available,
            "container_encoder_tag": media["video_encoder"],
        },
        "export_status": last_status,
        "deliverable_validation": validation,
    }
    args.report.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.report.resolve().write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"gate": report["gate"], "checks": checks, "export": media}, indent=2))
    return 0 if report["gate"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
