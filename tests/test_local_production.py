import json
from pathlib import Path

import pytest
import yaml

from scripts import local_production


def make_project(tmp_path: Path, *, with_drift: bool = True) -> Path:
    project = tmp_path / "projects" / "personal.yaml"
    project.parent.mkdir(parents=True)
    document = {"name": "Personal", "output_file": "edit/personal.mp4"}
    if with_drift:
        document["drift"] = {"package_dir": "workspaces/personal_package"}
    project.write_text(yaml.safe_dump(document), encoding="utf-8")
    return project


def test_build_plan_derives_unique_local_artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(local_production, "ROOT", tmp_path)
    project = make_project(tmp_path)
    plan = local_production.build_plan(project, run_id="test-run")
    assert plan.package_manifest == str(tmp_path / "workspaces" / "personal_package" / "videofy-drift.json")
    assert plan.drift_project == str(tmp_path / "workspaces" / "personal_test-run.drift")
    assert plan.export.endswith("personal_test-run_export.mp4")
    assert plan.gate_report.endswith("personal_test-run_local_production.json")


def test_build_plan_renders_without_drift_package(tmp_path, monkeypatch):
    monkeypatch.setattr(local_production, "ROOT", tmp_path)
    project = make_project(tmp_path, with_drift=False)
    plan = local_production.build_plan(project, run_id="test-run")
    assert plan.output_file == str(tmp_path / "edit" / "personal.mp4")
    assert plan.package_manifest is None
    assert plan.drift_project is None


def test_build_plan_rejects_workspace_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(local_production, "ROOT", tmp_path)
    project = make_project(tmp_path)
    document = yaml.safe_load(project.read_text(encoding="utf-8"))
    document["drift"]["package_dir"] = "../outside"
    project.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError, match="inside the workspace"):
        local_production.build_plan(project, run_id="test-run")


def test_build_plan_requires_output_file(tmp_path, monkeypatch):
    monkeypatch.setattr(local_production, "ROOT", tmp_path)
    project = make_project(tmp_path, with_drift=False)
    project.write_text("name: Personal\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must define output_file"):
        local_production.build_plan(project)


def test_dry_run_is_side_effect_free(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(local_production, "ROOT", tmp_path)
    project = make_project(tmp_path)
    result = local_production.main(["--project", str(project), "--run-id", "dry", "--dry-run"])
    assert result == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["drift_project"].endswith("personal_dry.drift")
    assert not (tmp_path / "workspaces").exists()


def test_arc_only_run_gates_encoder_and_audio(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(local_production, "ROOT", tmp_path)
    project = make_project(tmp_path, with_drift=False)
    monkeypatch.setattr(local_production, "_run", lambda command: None)
    monkeypatch.setattr(local_production.shutil, "which", lambda command: "powershell.exe")
    monkeypatch.setattr(local_production, "probe_render", lambda path: {
        "path": str(path), "video_codec": "h264", "video_encoder": "Lavc h264_qsv", "audio_codec": "aac",
    })
    monkeypatch.setattr(local_production, "validate_deliverable", lambda *args, **kwargs: {"valid": True})
    code = local_production.main(["--project", str(project), "--run-id", "arc"])
    assert code == 0
    report = json.loads((tmp_path / "editorial" / "baselines" / "personal_arc_local_production.json")
                        .read_text(encoding="utf-8"))
    assert report["gate"] == "passed"
    assert all(report["checks"].values())
    assert "passed" in capsys.readouterr().out


def test_arc_only_run_rejects_non_arc_encoder(tmp_path, monkeypatch):
    monkeypatch.setattr(local_production, "ROOT", tmp_path)
    project = make_project(tmp_path, with_drift=False)
    monkeypatch.setattr(local_production, "_run", lambda command: None)
    monkeypatch.setattr(local_production.shutil, "which", lambda command: "powershell.exe")
    monkeypatch.setattr(local_production, "probe_render", lambda path: {
        "path": str(path), "video_codec": "h264", "video_encoder": "Lavc libx264", "audio_codec": "aac",
    })
    monkeypatch.setattr(local_production, "validate_deliverable", lambda *args, **kwargs: {"valid": True})
    assert local_production.main(["--project", str(project), "--run-id", "cpu"]) == 1
    report = json.loads((tmp_path / "editorial" / "baselines" / "personal_cpu_local_production.json")
                        .read_text(encoding="utf-8"))
    assert report["gate"] == "failed"
    assert report["checks"]["h264_qsv"] is False
