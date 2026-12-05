"""Every bundle carries the full connector recipe (ARBORA-HARNESS-PLUGINS-R016.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.core.harness_profiles import profile
from arbora.harness_plugins.compose import compose_bundle
from arbora.harness_plugins.connectors import ConnectorEntry
from arbora.harness_plugins.render import TreeRefused, connector_recipe, render

REGISTRY = (
    ConnectorEntry("zeta", "zeta-mcp", "2.0.0", ("ZETA_URL", "ZETA_TOKEN")),
    ConnectorEntry("alpha", "alpha-mcp", "1.0.0"),
)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.5")
def test_recipe_lists_every_registered_connector_with_names_only(
    skill_root: Path, tmp_path: Path
) -> None:
    recipe = connector_recipe(REGISTRY)
    assert recipe.index("## alpha") < recipe.index("## zeta")
    assert "arbora plugin connector add zeta" in recipe
    assert "`ZETA_URL`, `ZETA_TOKEN`" in recipe
    assert "--endpoint" in recipe and 'find` with `intent="zeta tools"' in recipe
    for harness in ("claude-code", "opencode", "codex", "grok"):
        tree = tmp_path / harness
        render(
            compose_bundle(profile(harness), skill_roots=[skill_root]),
            tree,
            registry=REGISTRY,
        )
        assert (tree / "connectors.md").read_text().startswith(recipe.rstrip())
    leaky = (ConnectorEntry("leak", "leak-mcp", "1", ("sk-" + "a" * 24,)),)
    with pytest.raises(TreeRefused):
        connector_recipe(leaky)
