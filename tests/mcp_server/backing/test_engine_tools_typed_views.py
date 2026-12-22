"""A typed result of the engine client reaches the caller as JSON fields."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from medulla.generated.models import CommunityDetectionView, ShortestPathView

from arbora.core.settings import RuntimeConfig
from arbora.mcp_server import runtime
from arbora.mcp_server.backing.tools import engine_tools
from arbora.mcp_server.host_caches import build_host_caches
from tests.mcp_server.backing.test_engine_tools_graph_narrowing import (
    READER_ACTOR,
    _session,
    use_actor,
    use_session,
)

pytestmark = pytest.mark.spec("ARBORA-HOST-R001.8")


@pytest.mark.parametrize(
    ("action", "params", "view", "fields"),
    [
        (
            "shortest_path",
            {"source_id": "a", "target_id": "b"},
            ShortestPathView(path=["a", "b"]),
            {"path": ["a", "b"], "scope": None},
        ),
        (
            "community_detection",
            {},
            CommunityDetectionView(communities=[["a"], ["b"]]),
            {"communities": [["a"], ["b"]], "scope": None},
        ),
    ],
)
def test_a_typed_view_is_answered_with_its_fields(
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    params: dict[str, Any],
    view: Any,
    fields: dict[str, Any],
) -> None:
    def answer(*_args: Any, **_kwargs: Any) -> Any:
        return view

    client = SimpleNamespace(graph=SimpleNamespace(**{action: answer}))
    monkeypatch.setattr(engine_tools, "_client_for", lambda graph: client)
    caches = build_host_caches(RuntimeConfig())
    runtime.ensure_tools_registered(caches)
    with (
        use_actor(READER_ACTOR),
        use_session(_session(READER_ACTOR, "tenant-acme-graph", "kg:read", "kg:write")),
    ):
        said = asyncio.run(
            runtime._execute_tool(
                caches.tools,
                "engine_graph",
                action=action,
                params_json=json.dumps(params),
                graph="tenant-acme-graph",
            )
        )
    assert json.loads(said) == fields
