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


def _providing(classes: list[str], connector: str) -> Any:
    from tests.builtin_agents.providers import declarations_providing

    return declarations_providing(classes, connector)


@pytest.mark.spec("ARBORA-BUILTIN-R017")
async def test_an_agent_is_registered_when_a_provider_arrives_and_withdrawn_when_the_last_goes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet.declarations import Declarations
    from tests.api.test_agent_library_ops import _context as bare_context
    from tests.builtin_agents.providers import MemoryLedger

    library = _library(monkeypatch)
    registrar = BuiltinAgentRegistrar(ledger=MemoryLedger())
    needed = sorted(
        next(s for s in BUILTIN_AGENTS if s.agent_id == "code-cartographer").requires
    )
    fleet = Declarations()
    context = bare_context()
    context.services = {"fleet_declarations": fleet}

    # No provider: nothing is registered, and nothing is read from the engine.
    assert await registrar.ensure(context, "code-cartographer") == "unchanged"
    assert library.heads == {}

    # A connector is onboarded and admitted: the next ensure registers the
    # agent in the running process, with no restart.
    for connector in ("first-mcp", "second-mcp"):
        provider = _providing(needed, connector)
        fleet.remember(connector, provider.declaration_of(connector))
        fleet.remember_deployed(connector, provider.deployed_pack(connector))
    assert await registrar.ensure(context, "code-cartographer") == "created"
    assert library.heads["code-cartographer"]["lifecycle"] == "published"

    # One provider going leaves another: the entry stays.
    fleet.forget("first-mcp")
    assert await registrar.ensure(context, "code-cartographer") == "unchanged"
    assert library.heads["code-cartographer"]["lifecycle"] == "published"

    # The last provider going withdraws it; a run naming it is then refused by
    # the engine, and a repeat withdraws nothing again.
    fleet.forget("second-mcp")
    assert await registrar.ensure(context, "code-cartographer") == "withdrawn"
    assert library.heads["code-cartographer"]["lifecycle"] == "retired"
    assert await registrar.ensure(context, "code-cartographer") == "unchanged"

    # A provider returning registers it again over the retired head.
    provider = _providing(needed, "third-mcp")
    fleet.remember("third-mcp", provider.declaration_of("third-mcp"))
    fleet.remember_deployed("third-mcp", provider.deployed_pack("third-mcp"))
    assert await registrar.ensure(context, "code-cartographer") == "created"
    assert library.heads["code-cartographer"]["lifecycle"] == "published"


@pytest.mark.spec("ARBORA-BUILTIN-R017")
async def test_an_operators_own_entry_is_never_withdrawn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet.declarations import Declarations
    from tests.api.test_agent_library_ops import _context as bare_context

    library = _library(monkeypatch)
    library.heads["code-cartographer"] = {
        "agent_id": "code-cartographer",
        "entry_revision": 3,
        "lifecycle": "published",
        "actor_scope": "tenant:one",
    }
    context = bare_context()
    context.services = {"fleet_declarations": Declarations()}
    assert await BuiltinAgentRegistrar().ensure(context, "code-cartographer") == (
        "unchanged"
    )
    assert library.heads["code-cartographer"]["lifecycle"] == "published"
