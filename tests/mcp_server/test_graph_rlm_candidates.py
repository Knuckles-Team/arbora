"""The retained AU operation is not a granular routing candidate (ARBORA-HARNESS-PLUGINS-R016.10)."""

from __future__ import annotations

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.backing.tools import intent_candidates
from arbora.mcp_server.host_caches import build_host_caches

pytestmark = pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.10")


def test_registering_graph_rlm_leaves_candidate_building_whole() -> None:
    caches = build_host_caches(RuntimeConfig())
    caches.tools["graph_rlm"] = lambda *args, **kwargs: None

    candidates = intent_candidates._build_candidates(caches, force=True)

    assert candidates
    assert "graph_rlm" not in {candidate.tool for candidate in candidates}
