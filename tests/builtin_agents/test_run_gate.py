"""The run gate ensures the named built-in agent (ARBORA-BUILTIN-R003)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.domain.agent_host.builtin_agent import BuiltinAgentRegistrar
from arbora.api.domain.agent_host.default_agent import (
    DefaultAgentDefinition,
    DefaultAgentRegistrar,
    run_agent_name,
)
from arbora.api.ops import agent_library
from arbora.builtin_agents import ALLOWED_REQUIRES
from arbora.core.agent_names import FLEET_AGENT_NAME
from tests.api.test_agent_library_ops import FakeLibrary, _context
from tests.builtin_agents.providers import declarations_providing

pytestmark = pytest.mark.spec("ARBORA-BUILTIN-R003")


def _library(monkeypatch: pytest.MonkeyPatch) -> FakeLibrary:
    fake = FakeLibrary()
    monkeypatch.setattr(agent_library, "engine_send", fake.send)
    monkeypatch.setattr(agent_library, "_list_op_served", lambda: True)
    return fake


def _context_with(monkeypatch: pytest.MonkeyPatch, services: dict[str, Any]) -> Any:
    context = _context()
    context.services = {
        "fleet_declarations": declarations_providing(ALLOWED_REQUIRES),
        **services,
    }
    return context


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_a_named_builtin_agent_is_ensured_before_attestation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = _library(monkeypatch)
    context = _context_with(monkeypatch, {"builtin_agents": BuiltinAgentRegistrar()})
    message = {"metadata": {"agent_name": "fleet-ops"}}
    assert await run_agent_name(context, message) == "fleet-ops"
    # The entry the attestation gate reads exists, with the builtin shape.
    assert library.heads["fleet-ops"]["role"] == "builtin-agent"
    assert library.heads["fleet-ops"]["purpose_id"] == "builtin.catalog"


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_an_unknown_agent_name_leaves_the_gate_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = _library(monkeypatch)
    context = _context_with(monkeypatch, {"builtin_agents": BuiltinAgentRegistrar()})
    message = {"metadata": {"agent_name": "mystery-agent"}}
    assert await run_agent_name(context, message) == "mystery-agent"
    # No catalog write: the engine keeps its attestation_source_unavailable refusal.
    assert library.sent == []
    assert library.heads == {}


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_a_host_without_the_builtin_registrar_ensures_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = _library(monkeypatch)
    context = _context_with(monkeypatch, {})
    message = {"metadata": {"agent_name": "fleet-ops"}}
    assert await run_agent_name(context, message) == "fleet-ops"
    assert library.sent == []
    # The default branch is unchanged: a run naming no agent still ensures it.
    default = DefaultAgentRegistrar(DefaultAgentDefinition(agent_id=FLEET_AGENT_NAME))
    context = _context_with(monkeypatch, {"default_agent": default})
    assert await run_agent_name(context, {}) == FLEET_AGENT_NAME
    assert list(library.heads) == [FLEET_AGENT_NAME]
