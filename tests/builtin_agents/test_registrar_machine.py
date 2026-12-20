"""A built-in agent's library entry is one explicit machine (ARBORA-BUILTIN-R017.1)."""

from __future__ import annotations

import itertools
from typing import Any

import pytest

from arbora.api.domain.agent_host.builtin_agent import (
    BUILTIN_ENTRY_TRANSITION_ILLEGAL,
    EDGES,
    INITIAL,
    RETIREMENT_FIELD_ROW,
    RETIREMENT_NAMESPACE,
    BuiltinAgentRegistrar,
    BuiltinEntryEvent,
    BuiltinEntryState,
    BuiltinEntryTransitionIllegal,
    KvRetirementLedger,
    event_for,
    transition,
)
from arbora.api.ops import agent_library
from arbora.builtin_agents import BUILTIN_AGENTS
from tests.api.test_agent_library_ops import FakeLibrary
from tests.builtin_agents.providers import MemoryLedger

pytestmark = pytest.mark.spec("ARBORA-BUILTIN-R017.1")

_LEGAL = [
    pytest.param(state, event, target, id=f"{state.value}-{event.value}")
    for (state, event), target in EDGES.items()
]


@pytest.mark.parametrize(("state", "event", "target"), _LEGAL)
def test_legal_edge(
    state: BuiltinEntryState, event: BuiltinEntryEvent, target: BuiltinEntryState
) -> None:
    assert transition(state, event) is target


def test_the_machine_is_closed_and_none_is_terminal() -> None:
    assert INITIAL is BuiltinEntryState.UNPUBLISHED
    assert {s for s, _e in EDGES} | set(EDGES.values()) == set(BuiltinEntryState)
    assert all(
        any(state is source for source, _e in EDGES) for state in BuiltinEntryState
    )


def test_every_illegal_pair_is_refused() -> None:
    for state, event in itertools.product(BuiltinEntryState, BuiltinEntryEvent):
        if (state, event) in EDGES:
            continue
        with pytest.raises(BuiltinEntryTransitionIllegal) as refused:
            transition(state, event)
        assert refused.value.code == BUILTIN_ENTRY_TRANSITION_ILLEGAL
        assert refused.value.details["machine"] == "BuiltinEntry"
        assert refused.value.details["from_state"] == state.value
        assert refused.value.details["event"] == event.value


def test_an_operator_retirement_fires_no_event() -> None:
    for offered in (True, False):
        assert event_for(BuiltinEntryState.OPERATOR_RETIRED, offered) is None
    assert event_for(BuiltinEntryState.UNPUBLISHED, False) is None
    assert event_for(BuiltinEntryState.WITHDRAWN, False) is None


def _library(monkeypatch: pytest.MonkeyPatch) -> FakeLibrary:
    fake = FakeLibrary()
    monkeypatch.setattr(agent_library, "engine_send", fake.send)
    monkeypatch.setattr(agent_library, "_list_op_served", lambda: True)
    return fake


async def test_an_operator_retirement_is_never_republished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.builtin_agents.providers import context_providing

    library = _library(monkeypatch)
    ledger = MemoryLedger()
    registrar = BuiltinAgentRegistrar(ledger=ledger)
    context: Any = context_providing()
    assert await registrar.ensure(context, "fleet-ops") == "created"
    # The operator retires the entry the registrar published: the entry is the
    # registrar's own text, retired, with no registrar mark.
    library.heads["fleet-ops"]["lifecycle"] = "retired"
    assert ledger.by.get("fleet-ops", "none") == "none"
    published = len([op for _m, op, _i in library.sent if op["operation"] == "publish"])
    assert await registrar.ensure(context, "fleet-ops") == "unchanged"
    assert library.heads["fleet-ops"]["lifecycle"] == "retired"
    assert (
        len([op for _m, op, _i in library.sent if op["operation"] == "publish"])
        == published
    )


async def test_the_registrars_withdrawal_is_data_and_is_republished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet.declarations import Declarations
    from tests.api.test_agent_library_ops import _context as bare_context
    from tests.builtin_agents.providers import declarations_providing

    library = _library(monkeypatch)
    ledger = MemoryLedger()
    registrar = BuiltinAgentRegistrar(ledger=ledger)
    spec = next(s for s in BUILTIN_AGENTS if s.agent_id == "code-cartographer")
    fleet = declarations_providing(sorted(spec.requires), "only-mcp")
    context: Any = bare_context()
    context.services = {"fleet_declarations": fleet}
    assert await registrar.ensure(context, spec.agent_id) == "created"
    context.services = {"fleet_declarations": Declarations()}
    assert await registrar.ensure(context, spec.agent_id) == "withdrawn"
    assert ledger.by[spec.agent_id] == "registrar"
    context.services = {"fleet_declarations": fleet}
    assert await registrar.ensure(context, spec.agent_id) == "created"
    assert ledger.by[spec.agent_id] == "none"
    assert library.heads[spec.agent_id]["lifecycle"] == "published"


def test_the_retirement_flag_waits_for_the_engine_library_field() -> None:
    """The KV copy is a workaround that the named engine requirement retires."""
    assert RETIREMENT_FIELD_ROW == "MEDULLA-AGENT-LIBRARY-RETIRED-BY"
    assert RETIREMENT_NAMESPACE == "builtin-entry"
    # The registrar reads and writes the flag only through the ledger port, so the
    # engine field replaces the ledger class and nothing else.
    assert {"retired_by", "record"} <= set(dir(KvRetirementLedger))
