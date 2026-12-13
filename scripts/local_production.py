"""Run the personal local-production workflow through Intel Arc and Drift MCP."""

from __future__ import annotations

import argparse
import json
import shutil
# Subprocess calls use fixed argv lists; shell execution is never used.
import subprocess  # nosec B404
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

import yaml

from video_templates.integrations.drift import DriftMcpClient, create_drift_project, locate_drift_executable
from video_templates.mcp_bridge import validate_deliverable


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class ProductionPlan:
    project: str
    output_file: str
    aspect: str
    package_manifest: str | None
    drift_project: str | None
    export: str | None
    contact_sheet: str | None
    gate_report: str


def _workspace_path(value: str | Path, field: str) -> Path:
    path = Path(value)
    resolved = path.resolve() if path.is_absolute() else (ROOT / path).resolve()
    if resolved != ROOT and ROOT not in resolved.parents:
        raise ValueError(f"{field} must remain inside the workspace: {resolved}")
    return resolved


def build_plan(project_path: Path, *, drift_project: Path | None = None, run_id: str | None = None) -> ProductionPlan:
    project_path = _workspace_path(project_path, "project")
    if not project_path.is_file():
        raise FileNotFoundError(f"Project recipe does not exist: {project_path}")
    config = yaml.safe_load(project_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError(f"Project recipe must contain a YAML mapping: {project_path}")
    output_value = config.get("output_file") or config.get("output")
    if not output_value:
        raise ValueError("Project recipe must define output_file")
    output_file = _workspace_path(output_value, "output_file")
    drift = config.get("drift")
    identifier = run_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    stem = project_path.stem
    if not drift:
        if drift_project:
            raise ValueError("--drift-project requires drift.package_dir in the recipe")
        return ProductionPlan(
            project=str(project_path), output_file=str(output_file), aspect=config.get("aspect", "9:16"),
            package_manifest=None, drift_project=None, export=None, contact_sheet=None,
            gate_report=str(ROOT / "editorial" / "baselines" / f"{stem}_{identifier}_local_production.json"),
        )
    if not isinstance(drift, dict) or not drift.get("package_dir"):
        raise ValueError("drift.package_dir must be set when drift is configured")
    package_dir = _workspace_path(str(drift["package_dir"]), "drift.package_dir")
    project_output = (
        _workspace_path(drift_project, "drift project")
        if drift_project
        else package_dir.parent / f"{stem}_{identifier}.drift"
    )
    base = project_output.with_suffix("")
    return ProductionPlan(
        project=str(project_path),
        output_file=str(output_file),
        aspect=config.get("aspect", "9:16"),
        package_manifest=str(package_dir / "videofy-drift.json"),
        drift_project=str(project_output),
        export=str(base.with_name(base.name + "_export.mp4")),
        contact_sheet=str(base.with_name(base.name + "_contact.jpg")),
        gate_report=str(ROOT / "editorial" / "baselines" / f"{stem}_{identifier}_local_production.json"),
    )


def _run(command: list[str]) -> None:
    subprocess.run(command, cwd=ROOT, check=True)  # nosec B603


def probe_render(path: Path) -> dict:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise FileNotFoundError("ffprobe is required to gate the Intel Arc render")
    result = subprocess.run(  # nosec B603
        [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    streams = json.loads(result.stdout)["streams"]
    video = next(stream for stream in streams if stream["codec_type"] == "video")
    audio = next((stream for stream in streams if stream["codec_type"] == "audio"), None)
    return {"path": str(path), "video_codec": video["codec_name"],
            "video_encoder": video.get("tags", {}).get("encoder"),
            "audio_codec": audio["codec_name"] if audio else None}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--drift-project", type=Path)
    parser.add_argument("--run-id", help="Stable suffix for reproducible output names")
    parser.add_argument("--skip-render", action="store_true", help="Reuse the recipe's existing finishing package")
    parser.add_argument("--skip-export-gate", action="store_true", help="Create the editable project without exporting")
    parser.add_argument("--force", action="store_true", help="Allow replacement of explicitly named outputs")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    try:
        plan = build_plan(args.project, drift_project=args.drift_project, run_id=args.run_id)
        if args.dry_run:
            print(json.dumps(asdict(plan), indent=2))
            return 0

        if not plan.package_manifest and (args.skip_render or args.skip_export_gate):
            raise ValueError("--skip-render and --skip-export-gate require a Drift finishing package")
        protected_outputs = [Path(path) for path in (plan.drift_project, plan.export, plan.contact_sheet) if path]
        protected_outputs.append(Path(plan.gate_report))
        existing = [path for path in protected_outputs if path.exists()]
        if existing and not args.force:
            raise FileExistsError(
                "Refusing to replace existing local-production artifacts without --force: "
                + ", ".join(str(path) for path in existing)
            )

        _run([sys.executable, str(ROOT / "render_template.py"), "--project", plan.project, "--validate"])
        if not args.skip_render:
            powershell = shutil.which("powershell.exe") or shutil.which("powershell")
            if not powershell:
                raise FileNotFoundError("PowerShell is required for the Intel Arc production wrapper")
            _run(
                [
                    powershell,
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ROOT / "scripts" / "render_arc.ps1"),
                    "--project",
                    plan.project,
                ]
            )

        if not plan.package_manifest:
            media = probe_render(Path(plan.output_file))
            validation = validate_deliverable(plan.output_file, expected_aspect=plan.aspect)
            checks = {
                "deliverable": validation.get("valid", False),
                "h264_qsv": media["video_codec"] == "h264" and "h264_qsv" in (media["video_encoder"] or ""),
                "aac_audio": media["audio_codec"] == "aac",
            }
            report = {"gate": "passed" if all(checks.values()) else "failed", "recipe": plan.project,
                      "output": media, "checks": checks, "deliverable_validation": validation}
            Path(plan.gate_report).parent.mkdir(parents=True, exist_ok=True)
            Path(plan.gate_report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(report, indent=2))
            return 0 if report["gate"] == "passed" else 1

        manifest = Path(plan.package_manifest)
        if not manifest.is_file():
            raise FileNotFoundError(f"Finishing manifest does not exist: {manifest}")
        executable = locate_drift_executable(ROOT)
        drift_project = Path(plan.drift_project)
        drift_project.parent.mkdir(parents=True, exist_ok=True)
        with DriftMcpClient(executable, log_file=drift_project.with_suffix(".drift.log")) as client:
            drift_result = create_drift_project(client, manifest, drift_project)

        workflow_report = None
        if not args.skip_export_gate:
            _run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "gate_phase3.py"),
                    "--manifest",
                    plan.package_manifest,
                    "--project",
                    plan.drift_project,
                    "--export",
                    plan.export,
                    "--contact-sheet",
                    plan.contact_sheet,
                    "--report",
                    plan.gate_report,
                ]
            )
            gate_path = Path(plan.gate_report)
            technical_gate = json.loads(gate_path.read_text(encoding="utf-8"))
            workflow_report = {
                "schema_version": 1,
                "phase": 4,
                "gate": technical_gate["gate"],
                "deployment": "personal-local-production",
                "human_validation_required": False,
                "measured_at": datetime.now().astimezone().isoformat(),
                "recipe": plan.project,
                "drift_project": plan.drift_project,
                "checks": technical_gate["checks"],
                "project": technical_gate["project"],
                "export": technical_gate["export"],
                "export_request": technical_gate["export_request"],
                "deliverable_validation": technical_gate["deliverable_validation"],
            }
            gate_path.write_text(json.dumps(workflow_report, indent=2) + "\n", encoding="utf-8")

        print(
            json.dumps(
                {
                    "status": "ready",
                    "workflow": "personal-local-production",
                    "plan": asdict(plan),
                    "drift": drift_result,
                    "export_gate": "skipped" if args.skip_export_gate else "passed",
                    "workflow_report": workflow_report,
                },
                indent=2,
            )
        )
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, yaml.YAMLError) as error:
        print(f"Local production failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
