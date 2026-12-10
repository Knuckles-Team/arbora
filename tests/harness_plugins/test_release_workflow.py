"""The release publishes both plugin packages (ARBORA-HARNESS-PLUGINS-R018.2)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

RELEASE = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"

# The inputs `npm_pipeline.yml` declares (PIPE-RELEASE-R033, R033.8). A caller that
# passes any other input makes the whole release workflow invalid at tag time, so
# the PyPI publish would not run either.
NPM_PIPELINE_INPUTS = frozenset(
    {
        "node-version",
        "package-manager",
        "working-directory",
        "prepare",
        "typecheck",
        "lint",
        "test",
        "build",
        "pre-publish",
        "tag-prefix",
        "publish",
    }
)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.2")
def test_release_builds_and_publishes_both_plugin_packages() -> None:
    workflow = yaml.safe_load(RELEASE.read_text())
    publish = workflow["jobs"]["publish-plugin"]
    # The pipelines npm workflow publishes, with provenance (id-token), one call per package.
    assert publish["uses"].startswith(
        "Knuckles-Team/pipelines/.github/workflows/npm_pipeline.yml@"
    )
    assert publish["permissions"]["id-token"] == "write"
    assert set(publish["strategy"]["matrix"]["harness"]) == {"claude-code", "opencode"}
    # Only for a tag, and only after the wheel the plugins start is on the index.
    assert "ref_type == 'tag'" in publish["if"]
    assert publish["needs"] == ["publish-pypi"]
    assert "checks" in workflow["jobs"]["publish-pypi"]["needs"]
    inputs = publish["with"]
    assert set(inputs) <= NPM_PIPELINE_INPUTS, set(inputs) - NPM_PIPELINE_INPUTS
    assert inputs["publish"] is True
    assert inputs["package-manager"] == "npm"
    # The called workflow checks the tag out afresh: `prepare` writes the package
    # there with the package builder (which validates the bundle), and the
    # install, tag check and publish run in that directory.
    prepare = " ".join(inputs["prepare"].split())
    assert "https://astral.sh/uv/0.13.1/install.sh" in prepare
    assert '"$RUNNER_TEMP/uv/uv" run --frozen arbora plugin package' in prepare
    assert "--harness ${{ matrix.harness }}" in prepare
    assert "--out dist/plugins/${{ matrix.harness }}" in prepare
    assert inputs["working-directory"] == "dist/plugins/${{ matrix.harness }}"
    assert publish["secrets"] == "inherit"
    # No publish script or token of its own: nothing here runs npm publish.
    assert "npm publish" not in RELEASE.read_text()
