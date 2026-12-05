"""A model profile names an inventory role instead of an address (ARBORA-DEPLOY-R604.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.core.service_endpoints import InventoryRefused
from arbora.core.settings import ArboraConfig
from tests.api._inventory_support import write_inventory


def _config(path: Path | None, models: str) -> ArboraConfig:
    values: dict[str, object] = {"EMBEDDING_MODELS": models}
    if path is not None:
        values["INFRA_INVENTORY_PATH"] = str(path)
    return ArboraConfig(**values)


@pytest.mark.spec("ARBORA-DEPLOY-R604.5")
def test_role_ref_resolves_to_the_serving_primary_and_unresolved_refuses(
    tmp_path: Path,
) -> None:
    path = write_inventory(tmp_path)
    models = (
        '[{"name": "m", "base_url": "inventory://embedder/primary", '
        '"fallback": {"name": "f", "base_url": "http://literal.invalid/v1"}}]'
    )
    config = _config(path, models)
    assert config.embedding_models[0]["base_url"] == "http://embed-main.invalid/v1"
    assert (
        config.embedding_models[0]["fallback"]["base_url"]
        == "http://literal.invalid/v1"
    )

    # A planned entry is not serving, so the fallback role has no endpoint.
    with pytest.raises(InventoryRefused) as unresolved:
        _config(path, '[{"base_url": "inventory://embedder/fallback"}]')
    assert unresolved.value.code == "INVENTORY_ROLE_UNRESOLVED"
    assert unresolved.value.details == {"kind": "embedder", "role": "fallback"}

    with pytest.raises(InventoryRefused) as unconfigured:
        _config(None, '[{"base_url": "inventory://embedder/primary"}]')
    assert unconfigured.value.code == "INVENTORY_UNCONFIGURED"

    literal = _config(None, '[{"base_url": "http://literal.invalid/v1"}]')
    assert literal.embedding_models[0]["base_url"] == "http://literal.invalid/v1"
