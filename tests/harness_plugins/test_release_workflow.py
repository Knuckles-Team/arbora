"""The release publishes both plugin packages (ARBORA-HARNESS-PLUGINS-R018.2)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

RELEASE = Path(__file__).resolve().parents[2] / ".github/workflows/release.yml"


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.2")
def test_release_builds_and_publishes_both_plugin_packages() -> None:
    jobs = yaml.safe_load(RELEASE.read_text())["jobs"]
    build = jobs["plugin-packages"]
    command = "\n".join(s.get("run", "") for s in build["steps"])
    assert "arbora plugin package" in command
    assert "claude-code" in command and "opencode" in command
    # The packages build only after the pre-publish checks and only for a tag.
    assert "checks" in build["needs"] and "refs/tags" not in str(build["if"])
    assert "ref_type == 'tag'" in build["if"]
    publish = jobs["publish-plugin"]
    # The pipelines npm workflow publishes, with provenance (id-token), one call per package.
    assert publish["uses"].startswith(
        "Knuckles-Team/pipelines/.github/workflows/npm_pipeline.yml@"
    )
    assert publish["permissions"]["id-token"] == "write"
    assert set(publish["strategy"]["matrix"]["harness"]) == {"claude-code", "opencode"}
    assert "plugin-packages" in publish["needs"]
    assert publish["with"]["package-name"].startswith("@knuckles-team/arbora-plugin-")
    assert publish["with"]["package-dir"].startswith("dist/plugins/")
    # No publish script or token of its own: nothing here runs npm publish.
    assert "npm publish" not in RELEASE.read_text()
