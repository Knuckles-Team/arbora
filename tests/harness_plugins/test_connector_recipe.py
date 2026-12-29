"""Every bundle carries the full connector recipe (ARBORA-HARNESS-PLUGINS-R016.5)."""

from __future__ import annotations

from pathlib import Path

import pytest
from scion_sdk.connector import Connector, ConnectorContentDirs, ResolvedConnector

from arbora.core.harness_profiles import profile
from arbora.harness_plugins import connectors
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
    for harness in (
        "claude-code",
        "opencode",
        "codex",
        "grok",
        "devin",
        "google-antigravity",
    ):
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


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.4")
def test_a_content_only_package_is_not_a_connector_to_add(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def resolved(name: str, connector: Connector) -> ResolvedConnector:
        dirs = ConnectorContentDirs(*(tmp_path,) * 6)
        # "json" stands for any importable package that has no "tools" module.
        return ResolvedConnector(name, "json", name, "1.0.0", connector, dirs)

    serving = resolved("serving", Connector(inline_tools=(len,)))
    content = resolved("content", Connector())
    monkeypatch.setattr(connectors, "installed_connectors", lambda: [content, serving])
    assert [e.name for e in connectors.registered_connectors()] == ["serving"]
