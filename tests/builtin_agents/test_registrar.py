"""The registrar ensures each built-in agent as a graph record (ARBORA-BUILTIN-R002)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.domain.agent_host.builtin_agent import BuiltinAgentRegistrar
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import agent_library
from arbora.builtin_agents import BUILTIN_AGENTS
from tests.api.test_agent_library_ops import FakeLibrary
from tests.builtin_agents.providers import context_providing as _context

pytestmark = pytest.mark.spec("ARBORA-BUILTIN-R002")


def _library(monkeypatch: pytest.MonkeyPatch) -> FakeLibrary:
    fake = FakeLibrary()
    monkeypatch.setattr(agent_library, "engine_send", fake.send)
    monkeypatch.setattr(agent_library, "_list_op_served", lambda: True)
    return fake


def _publishes(library: FakeLibrary) -> list[dict[str, Any]]:
    return [op for _method, op, _idem in library.sent if op["operation"] == "publish"]


@pytest.mark.spec("ARBORA-BUILTIN-R002")
async def test_ensure_creates_every_entry_once_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = _library(monkeypatch)
    registrar = BuiltinAgentRegistrar()
    context = _context()
    assert await registrar.ensure(context) == "created"
    assert len(library.heads) == len(BUILTIN_AGENTS) == 21
    assert len(_publishes(library)) == 21
    head = library.heads["fleet-ops"]
    assert head["tenant_id"] == "tenant:one"
    assert head["role"] == "builtin-agent"
    assert head["purpose_id"] == "builtin.catalog"
    assert head["actor_scope"] == "arbora:builtin"
    assert head["package_id"] == "arbora:fleet-ops"
    assert head["system_prompt"]["component_id"] == "prompt:builtin-fleet-ops"
    assert head["system_prompt"]["kind"] == "system_prompt"
    assert head["skills"] == []
    assert await registrar.ensure(context) == "unchanged"
    assert len(_publishes(library)) == 21


@pytest.mark.spec("ARBORA-BUILTIN-R002")
async def test_an_operator_entry_is_never_rewritten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = _library(monkeypatch)
    library.heads["fleet-ops"] = {
        "agent_id": "fleet-ops",
        "entry_revision": 4,
        "skills": [],
    }
    registrar = BuiltinAgentRegistrar()
    assert await registrar.ensure(_context(), "fleet-ops") == "unchanged"
    assert library.heads["fleet-ops"]["skills"] == []
    assert library.heads["fleet-ops"]["entry_revision"] == 4
    assert _publishes(library) == []


@pytest.mark.spec("ARBORA-BUILTIN-R002")
async def test_ensuring_one_named_agent_touches_only_that_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library = _library(monkeypatch)
    registrar = BuiltinAgentRegistrar()
    assert await registrar.ensure(_context(), "chief-of-staff") == "created"
    assert list(library.heads) == ["chief-of-staff"]
    assert len(_publishes(library)) == 1
    # An id outside the catalog is a no-op: the engine is queried nothing.
    assert await registrar.ensure(_context(), "not-in-the-catalog") == "unchanged"
    assert list(library.heads) == ["chief-of-staff"]
    assert len(library.sent) == 2


@pytest.mark.spec("ARBORA-BUILTIN-R002")
async def test_a_refusal_other_than_not_found_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _library(monkeypatch)

    async def refuse(_context: Any, _agent_id: str) -> dict[str, Any]:
        raise OperationRefused("UNAVAILABLE")

    monkeypatch.setattr(agent_library, "current_entry", refuse)
    with pytest.raises(OperationRefused) as refused:
        await BuiltinAgentRegistrar().ensure(_context(), "fleet-ops")
    assert refused.value.code == "UNAVAILABLE"
