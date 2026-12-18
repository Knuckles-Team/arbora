"""Every engine tool action the manifest lists is a method of the installed client (ARBORA-FLEET-R130)."""

from __future__ import annotations

import pytest

from arbora.mcp_server.backing._arbora_action_engine import ENGINE_ACTIONS
from arbora.mcp_server.backing.tools.engine_tools import ENGINE_DOMAINS


@pytest.mark.spec("ARBORA-FLEET-R130")
def test_every_manifest_action_is_a_client_method() -> None:
    unresolved = sorted(
        entry["name"]
        for entry in ENGINE_ACTIONS
        if entry["action"]
        not in ENGINE_DOMAINS.get(entry["tool"].removeprefix("engine_"), ())
    )
    assert unresolved == []
    assert "engine_rdf_sparql_result" not in {entry["name"] for entry in ENGINE_ACTIONS}
