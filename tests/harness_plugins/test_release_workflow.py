"""The release publishes both plugin packages through the shared lane (ARBORA-HARNESS-PLUGINS-R018.2)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from arbora.harness_plugins.cli import PACKAGES

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"
INSTALL = Path(__file__).resolve().parents[2] / ".github/workflows/harness-install.yml"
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


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.4")
def test_harness_install_workflow_runs_both_harnesses_and_fails_on_skip() -> None:
    document = yaml.safe_load(INSTALL.read_text(encoding="utf-8"))
    triggers = document[True]  # YAML reads the bare key `on` as a boolean
    assert triggers["push"]["branches"] == ["main"]
    assert "workflow_dispatch" in triggers and "workflow_call" in triggers
    assert document["permissions"] == {"contents": "read"}
    job = document["jobs"]["install"]
    legs = job["strategy"]["matrix"]["include"]
    assert sorted(leg["harness"] for leg in legs) == sorted(PACKAGES)
    # The command lines are pinned to a version, never a floating tag.
    env = job["env"]
    assert (
        env["CLAUDE_CODE_VERSION"][0].isdigit() and env["OPENCODE_VERSION"][0].isdigit()
    )
    text = INSTALL.read_text(encoding="utf-8")
    assert "tests/harness_plugins/test_harness_install_served.py" in text
    assert "npm publish" not in text and "NODE_AUTH_TOKEN" not in text
    # A skipped or missing test fails the job rather than passing as green.
    last = job["steps"][-1]
    assert "Fail on a skipped" in last["name"] and "skipped" in last["run"]
    assert "raise SystemExit" in last["run"]
