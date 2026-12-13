"""Compare existing baseline renders with Phase 2 candidates without changing scores."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from video_templates.core.story_planner import build_story_plan  # noqa: E402

STEMS = (
    "lboro_town_walks_solo_sunday",
    "canterbury_ancient_stone_vs_modern_pressure",
    "kolkata_to_lboro_5000_mile_silence",
)


def measure(path):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    data = json.loads(probe.stdout)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    run = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
         "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, check=True, timeout=180,
    )
    summary = run.stderr.rsplit("Summary:", 1)[-1]
    def reading(pattern):
        match = re.search(pattern, summary)
        return float(match[1]) if match else None
    with path.open("rb") as stream:
        hasher = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
        digest = hasher.hexdigest()
    return {
        "path": str(path.relative_to(ROOT)).replace("\\", "/"),
        "sha256": digest,
        "duration_seconds": float(data["format"]["duration"]),
        "width": video["width"], "height": video["height"],
        "fps": video["avg_frame_rate"], "video_codec": video["codec_name"],
        "video_encoder": video.get("tags", {}).get("encoder"),
        "audio_codec": audio["codec_name"] if audio else None,
        "integrated_lufs": reading(r"I:\s*(-?[\d.]+)\s*LUFS"),
        "true_peak_dbtp": reading(r"Peak:\s*(-?[\d.]+)\s*dBFS"),
    }


def compare(stem):
    result = {"project": stem}
    for label, folder in (("baseline", ROOT / "projects"), ("candidate", ROOT / "projects/phase2")):
        recipe = folder / f"{stem}.yaml"
        cfg = yaml.safe_load(recipe.read_text(encoding="utf-8"))
        plan = build_story_plan(cfg)
        output = ROOT / cfg["output_file"]
        result[label] = {
            "recipe": str(recipe.relative_to(ROOT)).replace("\\", "/"),
            "recipe_sha256": hashlib.sha256(recipe.read_bytes()).hexdigest(),
            "plan": plan.as_dict(),
            "render": measure(output) if output.is_file() else None,
        }
    old, new = result["baseline"], result["candidate"]
    if old["render"] and new["render"]:
        before, after = old["render"]["duration_seconds"], new["render"]["duration_seconds"]
        result["comparison"] = {
            "duration_reduction_seconds": round(before - after, 2),
            "duration_reduction_percent": round((before - after) / before * 100, 1),
            "candidate_within_55_seconds": after <= 55,
            "word_reduction": old["plan"]["actual_word_count"] - new["plan"]["actual_word_count"],
            "candidate_plan_warnings": new["plan"]["warnings"],
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--transcribe", action="store_true", help="Independently transcribe finished candidate mixes")
    args = parser.parse_args()
    rows = [compare(stem) for stem in STEMS]
    if args.transcribe:
        from faster_whisper import WhisperModel
        model = WhisperModel("base", device="cpu", compute_type="int8")
        for row in rows:
            candidate = row["candidate"]
            if candidate["render"]:
                segments, _ = model.transcribe(
                    str(ROOT / candidate["render"]["path"]), language="en", beam_size=5,
                )
                candidate["independent_transcription"] = [
                    {"start": segment.start, "end": segment.end, "text": segment.text.strip()}
                    for segment in segments
                ]
    report = {
        "measured_at_utc": datetime.now(timezone.utc).isoformat(),
        "method": "Paired local render measurement plus deterministic script diagnostics",
        "limitations": [
            "Hook/payoff alignment is word overlap, not semantic or audience validation.",
            "Baseline MP4s may predate their current recipes; hashes identify both independently.",
            "Runtime and loudness do not establish a viewer-quality score or retention improvement.",
            "No audience ratings are generated or altered by this tool.",
        ],
        "projects": rows,
        "complete": all(row["candidate"]["render"] is not None for row in rows),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    for row in rows:
        print(row["project"], json.dumps(row.get("comparison", {"candidate": "not rendered"})))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
