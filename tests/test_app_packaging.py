"""Tests for Videofy reusable application packaging, config resolution, scaffolding, and CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

import render_template
import video_templates
from video_templates.app.cli import main as cli_main
from video_templates.app.scaffold import (
    init_workspace_config,
    scaffold_project_recipe,
    write_project_recipe,
)
from video_templates.config import load_config
from video_templates.core.project_validation import validate_recipe


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_package_version_matches_pyproject():
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{video_templates.__version__}"' in pyproject_text


def test_config_resolution_precedence(tmp_path):
    cfg_path = init_workspace_config(
        tmp_path / "videofy.toml",
        handle="@toml.creator",
        assets_dir="custom_assets",
        cache_dir="custom_cache",
        output_dir="custom_out",
        accel="cpu",
    )
    loaded = load_config(cwd=tmp_path, env={})
    assert loaded.config_file == cfg_path.resolve()
    assert loaded.default_handle == "@toml.creator"
    assert loaded.default_accel == "cpu"
    assert loaded.assets_dir == (tmp_path / "custom_assets").resolve()
    assert loaded.cache_dir == (tmp_path / "custom_cache").resolve()
    assert loaded.output_dir == (tmp_path / "custom_out").resolve()

    # Environment variables must override videofy.toml
    env_loaded = load_config(
        cwd=tmp_path,
        env={
            "VIDEOFY_HANDLE": "@env.creator",
            "VIDEOFY_ACCEL": "qsv",
            "VIDEOFY_CACHE_DIR": str(tmp_path / "env_cache"),
        },
    )
    assert env_loaded.default_handle == "@env.creator"
    assert env_loaded.default_accel == "qsv"
    assert env_loaded.cache_dir == (tmp_path / "env_cache").resolve()


def test_scaffold_recipe_passes_v2_validation(tmp_path):
    footage = tmp_path / "clips"
    footage.mkdir()
    (footage / "clip_01.mp4").write_bytes(b"0000")
    (footage / "photo_02.jpg").write_bytes(b"0000")

    recipe = scaffold_project_recipe(
        name="Kyoto Morning",
        footage_dir=footage,
        output_file=tmp_path / "out" / "kyoto.mp4",
        preset="cinematic_landscape",
        grade="clean_landscape",
        handle="@test.creator",
    )
    out_yaml = write_project_recipe(tmp_path / "kyoto.yaml", recipe)
    loaded = render_template.load_project_file(out_yaml)

    report = validate_recipe(loaded, render_template.PRESETS.keys(), render_template.resolve_project_path)
    assert report.valid, f"Expected valid scaffolded recipe, got errors: {report.errors}"
    assert loaded["recipe_version"] == 2
    assert loaded["handle"] == "@test.creator"
    assert len(loaded["shots"]) == 2
    assert loaded["shots"][0]["file"] == "clip_01.mp4"
    assert loaded["shots"][1]["file"] == "photo_02.jpg"
    assert loaded["shots"][1]["duration"] == 4.0


def test_write_project_recipe_protects_existing_file(tmp_path):
    recipe = scaffold_project_recipe(name="Demo", footage_dir=tmp_path)
    target = write_project_recipe(tmp_path / "demo.yaml", recipe)
    try:
        write_project_recipe(target, recipe, overwrite=False)
        raise AssertionError("Expected FileExistsError when overwrite=False")
    except FileExistsError:
        pass
    overwritten = write_project_recipe(target, recipe, overwrite=True)
    assert overwritten == target


def test_starter_templates_are_clean_and_portable():
    tpl_dir = REPO_ROOT / "projects" / "templates"
    templates = sorted(tpl_dir.glob("*.yaml"))
    assert len(templates) >= 3
    for tpl in templates:
        raw = tpl.read_text(encoding="utf-8")
        assert "@tamoghna" not in raw.lower()
        assert "d:/bali" not in raw.lower()
        assert "f:/darjeeling" not in raw.lower()
        data = yaml.safe_load(raw)
        assert isinstance(data, dict)
        assert data.get("recipe_version") == 2
        assert isinstance(data.get("editorial"), dict)


def test_modern_subcommands_cli(tmp_path, capsys):
    assert cli_main(["version"]) == 0
    assert video_templates.__version__ in capsys.readouterr().out

    assert cli_main(["list", "presets"]) == 0
    assert "cinematic_landscape" in capsys.readouterr().out

    assert cli_main(["list", "templates"]) == 0
    assert "travel_landscape_16x9.yaml" in capsys.readouterr().out

    assert cli_main(["config", "--json"]) == 0
    cfg_payload = json.loads(capsys.readouterr().out)
    assert "workspace_root" in cfg_payload
    assert "assets_dir" in cfg_payload

    footage = tmp_path / "raw"
    footage.mkdir()
    (footage / "shot1.mp4").write_bytes(b"1234")
    recipe_path = tmp_path / "my_trip.yaml"
    assert (
        cli_main(
            [
                "init",
                "--name",
                "Alps Sunrise",
                "--footage",
                str(footage),
                "--output",
                str(recipe_path),
                "--video-output",
                str(tmp_path / "out" / "alps.mp4"),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert recipe_path.is_file()
    assert cli_main(["validate", str(recipe_path)]) == 0
    assert "Validation PASSED" in capsys.readouterr().out
    assert cli_main(["plan", str(recipe_path)]) == 0
    assert "Story plan: Alps Sunrise" in capsys.readouterr().out


def test_module_entrypoint_and_render_template_shim():
    res = subprocess.run(
        [sys.executable, "-m", "video_templates", "version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert video_templates.__version__ in res.stdout

    # Backward-compatible render_template shim re-exports core helpers
    for attr in (
        "PRESETS",
        "load_project_file",
        "resolve_project_path",
        "expand_project_paths",
        "validate_project",
        "run_render_transaction",
        "preview_output_path",
        "render_project",
        "main",
    ):
        assert hasattr(render_template, attr), f"render_template missing {attr}"
