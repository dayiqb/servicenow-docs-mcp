"""The plugin as a zip for Claude Desktop's Plugins → Add → Upload plugin, attached to each
release: on Windows the Plugins page offered no way to add a marketplace (2026-12-17)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from snow_docs_mcp import config

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_plugin_zip.sh"


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> zipfile.ZipFile:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout")
    if sys.platform == "win32":
        # "bash" from Python on Windows starts System32's WSL launcher before Git Bash, and
        # the release zip is built on a Mac or Linux anyway.
        pytest.skip("the zip is built with bash on macOS or Linux")
    out = tmp_path_factory.mktemp("zip") / "plugin.zip"
    run = subprocess.run(
        ["bash", str(SCRIPT), str(out)], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert run.returncode == 0, run.stderr or run.stdout
    return zipfile.ZipFile(out)


def test_the_manifest_is_at_the_root_of_the_zip(built) -> None:
    names = built.namelist()
    assert ".claude-plugin/plugin.json" in names
    plugin = json.loads(built.read(".claude-plugin/plugin.json"))
    assert plugin["name"] == "servicenow-docs" and plugin["version"] == config.VERSION


def test_the_zip_has_what_the_hooks_and_panes_need(built) -> None:
    names = set(built.namelist())
    for need in (
        "hooks/hooks.json",
        "hooks/register.tsx",
        "hooks/servicenow_prompt.py",
        "panes/figures/pane.tsx",
        "panes/sdk-panel/pane.tsx",
        "skills/servicenow-docs/SKILL.md",
        "agents/servicenow-docs-researcher.md",
        "pyproject.toml",
        "uv.lock",
    ):
        assert need in names, need


def test_the_zip_is_one_plugin_without_the_marketplace_or_the_tests(built) -> None:
    names = built.namelist()
    assert ".claude-plugin/marketplace.json" not in names
    assert not any(n.startswith("tests/") for n in names)
    assert not any(n.startswith(("dist/", ".venv/")) or "__pycache__" in n for n in names)
