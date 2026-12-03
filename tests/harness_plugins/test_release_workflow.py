"""The release publishes both plugin packages through the shared lane (ARBORA-HARNESS-PLUGINS-R018.2)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from arbora.harness_plugins.cli import PACKAGES

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"
LANE = "Knuckles-Team/pipelines/.github/workflows/npm_pipeline.yml@main"


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.2")
def test_release_builds_and_publishes_both_plugin_packages() -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    job = jobs["publish-plugin"]
    # One job, one matrix leg per published harness, through the shared lane.
    assert job["uses"] == LANE
    assert job["strategy"]["matrix"]["harness"] == sorted(PACKAGES)
    # The wheel is on PyPI first, and only a v* tag publishes.
    assert job["needs"] == ["publish-pypi"]
    assert "startsWith(github.ref_name, 'v')" in job["if"]
    assert job["permissions"]["id-token"] == "write"  # trusted publishing + provenance
    inputs = job["with"]
    assert inputs["publish"] is True and inputs["package-manager"] == "npm"
    assert inputs["working-directory"] == "dist/plugin-${{ matrix.harness }}"
    # The package is built by the repository's own command, which validates the
    # bundle and refuses before the lane installs anything.
    assert "arbora plugin package --harness ${{ matrix.harness }}" in inputs["prepare"]
    assert "--out dist/plugin-${{ matrix.harness }}" in inputs["prepare"]
    # No publish script lives here: the only npm publisher is the lane.
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "npm publish" not in text and "NODE_AUTH_TOKEN" not in text
    assert job["secrets"] == {"NPM_TOKEN": "${{ secrets.NPM_TOKEN }}"}
