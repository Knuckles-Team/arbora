"""Document-intelligence methods served through the door (ARBORA-OPS-R988 family).

The engine's modelling, explanation and control methods arrive as generated
``eg.<domain>.<Method>`` operations with the verb and scopes the engine policy
gives; arbora adds no operation of its own and holds no second store. While
the pinned engine wheel lacks the methods, the real registry lists none of
them and each method's scope waits in the pending list.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from medulla import EngineResponseError

from arbora.api.engine_errors import ENGINE_ERRORS
from arbora.api.errors import EngineRefusal
from arbora.api.invoke.bootstrap import dispatch_eg_method
from arbora.api.invoke.executor import BoundOperationRuntime
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.mcp.discovery import find_visible
from arbora.api.mcp.resolve import IntentResolver
from arbora.api.policy import PolicyGate
from arbora.api.registry import Effect, EgMethod, Idempotency, Registry, Verb
from arbora.api.registry.eg_binding import (
    load_catalog,
    load_eg_bindings,
    load_generated_scopes,
)
from arbora.api.registry.pending_scopes import load_pending_engine_scopes
from tests.api._catalog import catalog, method_row, scope_row
from tests.api.test_query_ops import RecordingClient, context

pytestmark = pytest.mark.spec("ARBORA-OPS-R988.2")

#: The engine's modelling methods, with the engine policy's own scope, domain
#: and mutating policy (the engine policy is authoritative).
MODELLING_METHODS: tuple[tuple[str, str], ...] = (
    ("OntologySample", "source:read"),
    ("ProposalRevise", "ontology:propose"),
    ("CompetencyCheck", "source:read"),
)
GENERATED = tuple(f"eg.ingestion.{method}" for method, _ in MODELLING_METHODS)
#: The contract's closed refusal vocabulary for the family (ARBORA-OPS-R988.2).
CODES = (
    "SAMPLE_SCOPE_EMPTY",
    "SAMPLE_UNKNOWN",
    "PROPOSAL_UNKNOWN",
    "PROPOSAL_EDIT_INVALID",
    "CQ_QUERY_INVALID",
    "INVALID_ARGUMENT",
)


@dataclass
class Caller:
    principal: str = "person"
    tenant: str = "tenant-one"
    principal_kind: str = "human"
    delegated: bool = False
    authenticated: bool = True
    effective_scopes: frozenset[str] = frozenset(
        {"mcp:discover", "source:read", "ontology:propose"}
    )
    policy_revision: str = "rev-one"
    request_id: str = "request-one"


def _future_catalog() -> dict[str, Any]:
    """The engine catalog once the pinned wheel carries the modelling methods."""
    return catalog(
        (
            method_row(
                method,
                scope,
                domain="ingestion",
                mutates=True,
                replay_class="OperationIdentity",
            )
            for method, scope in MODELLING_METHODS
        ),
        (
            scope_row("source:read", "domain"),
            scope_row("ontology:propose", "domain"),
        ),
    )


def _assert_waits_on_the_pending_list() -> None:
    """Each method's scope waits in the pending list until the re-pin."""
    pending = load_pending_engine_scopes()
    assert {"source:read", "ontology:propose"} <= pending
    pinned_scopes = load_generated_scopes(load_catalog())
    assert not ({"source:read", "ontology:propose"} & pinned_scopes.keys())


def _generated_modelling_ops(tmp_path: Path) -> tuple[dict[str, Any], Registry]:
    """The three generated operations and the registry over the fixture catalog."""
    exclusions = tmp_path / "exclusions.yaml"
    exclusions.write_text("exclusions: []\n")
    document = _future_catalog()
    ops = load_eg_bindings(catalog=document, exclusions_path=exclusions)
    # One generated operation per method, with the verb the engine policy
    # gives: these mutate, so they are ``write``, never ``ask``.
    assert {op.id for op in ops} == set(GENERATED) and len(ops) == len(GENERATED)
    by_id = {op.id: op for op in ops}
    for method, scope in MODELLING_METHODS:
        op = by_id[f"eg.ingestion.{method}"]
        assert op.verb is Verb.WRITE
        assert op.effect is Effect.WRITE
        assert op.scopes == frozenset({scope})
        assert op.idempotency is Idempotency.KEY_REQUIRED
        assert op.binding == EgMethod(service=method, op=method)
    return by_id, Registry(ops, catalog=document)


def _assert_find_lists_the_three(registry: Registry) -> None:
    async def found(intent: str) -> set[str]:
        answer = await find_visible(
            registry=registry,
            caller=Caller(),
            policy_gate=PolicyGate("none"),
            resolver=IntentResolver(),
            fleet_search=None,
            budget_s=5.0,
            intent=intent,
        )
        return {str(item.get("id") or item["op"]) for item in answer["items"]}

    for intent in (
        "sample documents for a model",
        "revise a proposal",
        "check a competency question",
    ):
        assert asyncio.run(found(intent)) >= set(GENERATED)


def _assert_a_waiting_method_never_reaches_the_engine() -> None:
    """While the wheel lacks the methods, the real port refuses with no call."""
    runtime = object.__new__(BoundOperationRuntime)
    runtime._eg_dispatch = dispatch_eg_method
    waiting = SimpleNamespace(
        id="eg.ingestion.OntologySample",
        binding=EgMethod(service="OntologySample", op="OntologySample"),
    )
    client = RecordingClient()
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(runtime.dispatch(waiting, {"scope_id": "doc:1"}, context(client)))
    assert refused.value.code == "UNAVAILABLE"
    assert client.sent == []


def _assert_codes_pass_through(monkeypatch: pytest.MonkeyPatch) -> None:
    """Once the wheel carries the methods, every engine code arrives unchanged.

    The METHOD_IDS patch stands in for the re-pin -- the same future state the
    fixture catalog represents at the registry layer.
    """
    import medulla.generated as generated
    import medulla.generated._runtime as runtime_ids

    carried = frozenset(generated.METHOD_IDS) | {
        method for method, _ in MODELLING_METHODS
    }
    monkeypatch.setattr(generated, "METHOD_IDS", carried)
    monkeypatch.setattr(runtime_ids, "METHOD_IDS", carried)
    runtime = object.__new__(BoundOperationRuntime)
    runtime._eg_dispatch = dispatch_eg_method
    for method, _scope in MODELLING_METHODS:
        for code in CODES:
            client = RecordingClient()
            client.error = EngineResponseError(code, "the engine refused")
            op = SimpleNamespace(
                id=f"eg.ingestion.{method}",
                binding=EgMethod(service=method, op=method),
            )
            params = {"scope_id": "doc:1"}
            with pytest.raises(EngineRefusal) as refused:
                asyncio.run(runtime.dispatch(op, params, context(client)))
            assert refused.value.code == code
            assert client.sent[0][0] == method
            assert client.sent[0][1] == params
    assert all(code in ENGINE_ERRORS for code in CODES)


def _assert_pinned_lists_none() -> None:
    """The pinned registry lists none of the three; arbora adds no own operation."""
    from arbora.api.ops.registry_factory import get_registry

    pinned = get_registry()
    assert all(pinned.get(op_id) is None for op_id in GENERATED)
    assert not any(
        op.id.rsplit(".", 1)[1] in {method for method, _ in MODELLING_METHODS}
        for op in pinned
    )


@pytest.mark.spec("ARBORA-OPS-R988.2")
def test_modelling_methods_are_listed_and_pass_codes_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_waits_on_the_pending_list()
    _, registry = _generated_modelling_ops(tmp_path)
    _assert_find_lists_the_three(registry)
    _assert_a_waiting_method_never_reaches_the_engine()
    _assert_codes_pass_through(monkeypatch)
    _assert_pinned_lists_none()
