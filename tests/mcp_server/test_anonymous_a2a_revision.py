"""The anonymous A2A policy revision survives any release version (ARBORA-HARNESS-PLUGINS-R016.11)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

import arbora
from arbora.mcp_server import runtime
from arbora.security import anonymous

pytestmark = pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.11")


@pytest.mark.parametrize("version", ["0.1.11", "1.2.3+g4f5e6d7.dirty", "2.0.0rc1"])
def test_a_dotted_release_version_composes_the_anonymous_provider(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.setattr(arbora, "__version__", version)
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")

    provider = runtime._anonymous_a2a(
        SimpleNamespace(host="127.0.0.1", port=8000),
        SimpleNamespace(decision_graph="local"),
        cast(Any, SimpleNamespace(graph_service_endpoints=["tcp://127.0.0.1:47980"])),
    )

    assert provider is not None
