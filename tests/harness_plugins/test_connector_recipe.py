"""Every bundle carries the connector recipe (ARBORA-HARNESS-PLUGINS-R016.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.core.harness_profiles import profile
from arbora.fleet.coverage import RegisteredConnector, registered_connectors
from arbora.harness_plugins import cli
from arbora.harness_plugins.compose import compose_bundle
from arbora.harness_plugins.render import TreeRefused, connector_recipe, render
from tests.harness_plugins.conftest import write_registry


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.5")
def test_recipe_lists_every_registered_connector_with_names_only(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_registry(home)
    assert cli.main(["bundle", "--harness", "opencode", "--print-path"]) == 0
    text = (Path(capsys.readouterr().out.strip()) / "connectors.md").read_text()
    registry = registered_connectors()
    headings = [line[3:] for line in text.splitlines() if line.startswith("## ")]
    assert headings == sorted(c.server for c in registry) == ["alpha", "beta-mcp"]
    assert "arbora plugin connector add alpha" in text
    assert "`ALPHA_TOKEN`, `ALPHA_URL`" in text
    assert "--endpoint <arbora-url>" in text
    assert 'op="fleet.catalog.search"' in text and '"query": "alpha"' in text
    assert "none declared" in text.split("## beta-mcp")[1]
    # The same recipe in every non-hosted bundle.
    assert cli.main(["bundle", "--harness", "claude-code", "--print-path"]) == 0
    claude = Path(capsys.readouterr().out.strip()) / "connectors.md"
    assert claude.read_text() == text


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.5")
def test_a_value_pattern_in_a_recipe_line_refuses_the_bundle(
    skill_root: Path, tmp_path: Path
) -> None:
    leaked = RegisteredConnector("leak-mcp", "leak", ('"access_token":',))
    assert "none declared" in connector_recipe([RegisteredConnector("a", "a")])
    with pytest.raises(TreeRefused, match="SECRET_IN_BUNDLE"):
        connector_recipe([leaked])
    spec = compose_bundle(profile("claude-code"), skill_roots=[skill_root])
    with pytest.raises(TreeRefused, match="SECRET_IN_BUNDLE"):
        render(type(spec)(**{**spec.__dict__, "connectors": (leaked,)}), tmp_path / "x")
