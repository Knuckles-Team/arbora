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
        {"mcp:discover", "source:read", "ontology:propose", "kg:read"}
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


#: The engine's ``ExplainFact`` wire answer: asserted, entailed or linked,
#: with its confidence, proof tree and the source spans at every leaf.
EXPLANATION: dict[str, Any] = {
    "status": "asserted",
    "confidence": 1.0,
    "proof": {"kind": "fact", "triple": ["cust-9", "customer_of", "acme"]},
    "spans": [
        {
            "term": "cust-9",
            "source_span": {"file": "doc:1", "start": 12, "end": 18},
        }
    ],
}
TRIPLE = {"subject": "cust-9", "predicate": "customer_of", "object": "acme"}
FACT_QUESTION = "why is cust-9 a customer of acme"


def _explain_fact_registry(tmp_path: Path) -> Registry:
    """The registry once the pinned wheel carries ``ExplainFact``."""
    document = catalog(
        (method_row("ExplainFact", "kg:read", domain="ingestion"),),
        (scope_row("kg:read", "domain"),),
    )
    exclusions = tmp_path / "explain-exclusions.yaml"
    exclusions.write_text("exclusions: []\n")
    ops = load_eg_bindings(catalog=document, exclusions_path=exclusions)
    assert [op.id for op in ops] == ["eg.ingestion.ExplainFact"]
    op = ops[0]
    assert op.verb is Verb.ASK and op.effect is Effect.READ
    assert op.scopes == frozenset({"kg:read"})
    return Registry(ops, catalog=document)


def _why_projection(registry: Registry, invoke: Any) -> Any:
    from arbora.api.mcp.verbs import MCPProjection
    from arbora.core.settings import RuntimeConfig
    from arbora.observability.state import SubsystemWindows

    return MCPProjection(
        registry,
        SimpleNamespace(config=RuntimeConfig()),
        IntentResolver(),
        Caller,
        PolicyGate("none"),
        invoke,
        windows=SubsystemWindows(),
    )


@pytest.mark.spec("ARBORA-OPS-R988.4")
def test_drain_control_and_link_revocation_preview_first_and_pass_refusals_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.api.invoke.pipeline_authority import _plan_gated

    # The engine's served shape: the drain controls beside each other under
    # their task scope, and the revocation beside its approval sibling.
    document = catalog(
        (
            method_row(
                "StartSourceDrain",
                "task:enqueue",
                domain="coordination",
                mutates=True,
                replay_class="OperationIdentity",
            ),
            method_row("SourceDrainStatus", "task:enqueue", domain="coordination"),
            method_row(
                "SourceDrainControl",
                "task:enqueue",
                domain="coordination",
                mutates=True,
                replay_class="OperationIdentity",
            ),
            method_row(
                "RevokeEntityLink",
                "graph:write",
                domain="query",
                mutates=True,
                replay_class="OperationIdentity",
            ),
        ),
        (
            scope_row("task:enqueue", "domain"),
            scope_row("graph:write", "domain"),
        ),
    )
    exclusions = tmp_path / "drain-exclusions.yaml"
    exclusions.write_text("exclusions: []\n")
    ops = load_eg_bindings(catalog=document, exclusions_path=exclusions)
    by_id = {op.id: op for op in ops}
    assert by_id["eg.coordination.SourceDrainStatus"].verb is Verb.ASK
    assert by_id["eg.coordination.SourceDrainStatus"].effect is Effect.READ
    # A method that changes state is not ``ask``, and preview-first applies:
    # an intent-resolved write is plan-gated before it runs.
    for op_id in (
        "eg.coordination.StartSourceDrain",
        "eg.coordination.SourceDrainControl",
        "eg.query.RevokeEntityLink",
    ):
        op = by_id[op_id]
        assert op.verb is Verb.WRITE and op.effect is Effect.WRITE
        assert op.idempotency is Idempotency.KEY_REQUIRED
        assert _plan_gated(op, True, False) is True

    # The refusals pass through unchanged: a refused transition leaves the
    # drain unchanged (one send, the engine's own code, no retry).
    import medulla.generated as generated
    import medulla.generated._runtime as runtime_ids

    carried = frozenset(generated.METHOD_IDS) | {
        "StartSourceDrain",
        "SourceDrainStatus",
        "SourceDrainControl",
        "RevokeEntityLink",
    }
    monkeypatch.setattr(generated, "METHOD_IDS", carried)
    monkeypatch.setattr(runtime_ids, "METHOD_IDS", carried)
    runtime = object.__new__(BoundOperationRuntime)
    runtime._eg_dispatch = dispatch_eg_method
    for method, params, code in (
        (
            "SourceDrainControl",
            {"drain_id": "drain:1", "action": "pause"},
            "DRAIN_UNKNOWN",
        ),
        (
            "SourceDrainControl",
            {"drain_id": "drain:1", "action": "cancel"},
            "TRANSITION_REFUSED",
        ),
        (
            "RevokeEntityLink",
            {
                "left": {"application": "a", "entity_id": "1"},
                "right": {"application": "b", "entity_id": "2"},
                "reason": "wrong pair",
            },
            "LINK_NOT_FOUND",
        ),
        (
            "SourceDrainControl",
            {"drain_id": "", "action": "resume"},
            "INVALID_ARGUMENT",
        ),
    ):
        client = RecordingClient()
        client.error = EngineResponseError(code, "the engine refused")
        op = SimpleNamespace(
            id=(
                "eg.query.RevokeEntityLink"
                if method == "RevokeEntityLink"
                else f"eg.coordination.{method}"
            ),
            binding=EgMethod(service=method, op=method),
        )
        with pytest.raises(EngineRefusal) as refused:
            asyncio.run(runtime.dispatch(op, params, context(client)))
        assert refused.value.code == code
        assert len(client.sent) == 1
        assert client.sent[0][0] == method
    assert all(
        code in ENGINE_ERRORS
        for code in (
            "DRAIN_UNKNOWN",
            "TRANSITION_REFUSED",
            "LINK_NOT_FOUND",
            "INVALID_ARGUMENT",
        )
    )

    # The pinned registry lists none of the four while the wheel lacks them,
    # and arbora adds no per-question operation of its own.
    from arbora.api.ops.registry_factory import get_registry

    pinned = get_registry()
    assert all(
        pinned.get(op_id) is None
        for op_id in (
            "eg.coordination.StartSourceDrain",
            "eg.coordination.SourceDrainStatus",
            "eg.coordination.SourceDrainControl",
            "eg.query.RevokeEntityLink",
        )
    )
    assert not any(
        op.id.rsplit(".", 1)[1]
        in (
            "StartSourceDrain",
            "SourceDrainStatus",
            "SourceDrainControl",
            "RevokeEntityLink",
        )
        for op in pinned
    )


@pytest.mark.spec("ARBORA-OPS-R988.3")
def test_why_resolves_a_fact_to_explain_fact_with_source_spans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.api.mcp.discovery import describe_op
    from arbora.api.mcp.verbs import dispatch_verb
    from arbora.api.registry import Surface

    registry = _explain_fact_registry(tmp_path)

    # The intent mapping: a ``why`` fact question resolves to the generated
    # read, and the read verb reaches it despite the verb difference.
    resolution = IntentResolver().resolve(
        "why",
        FACT_QUESTION,
        [describe_op(registry["eg.ingestion.ExplainFact"])],
        scope_ref="scope-1",
        params=dict(TRIPLE),
    )
    assert resolution.op == "eg.ingestion.ExplainFact"
    assert resolution.preview is False

    received: dict[str, Any] = {}

    async def invoke(op: str, arguments: Any, caller: Any, surface: Any, **kwargs: Any):
        received.update(op=op, arguments=dict(arguments), surface=surface, **kwargs)
        return SimpleNamespace(value=EXPLANATION, code="OK", details={})

    projection = _why_projection(registry, invoke)
    answer = asyncio.run(
        dispatch_verb(
            "why",
            projection,
            intent=FACT_QUESTION,
            params=dict(TRIPLE),
        )
    )
    assert received["op"] == "eg.ingestion.ExplainFact"
    assert received["arguments"] == TRIPLE
    assert received["surface"] is Surface.MCP
    assert received["resolved_from_intent"] is True
    # The answer is the engine explanation, unchanged: status, confidence,
    # proof tree and the source spans at every leaf.
    assert answer["result"] == EXPLANATION
    assert answer["meta"]["resolved_op"] == "eg.ingestion.ExplainFact"

    # The engine pass-through: the call reaches the engine under the caller's
    # verified claims, and an absent or other-tenant fact arrives as the
    # engine's own ``FACT_NOT_FOUND``, unchanged.
    import medulla.generated as generated
    import medulla.generated._runtime as runtime_ids

    carried = frozenset(generated.METHOD_IDS) | {"ExplainFact"}
    monkeypatch.setattr(generated, "METHOD_IDS", carried)
    monkeypatch.setattr(runtime_ids, "METHOD_IDS", carried)
    runtime = object.__new__(BoundOperationRuntime)
    runtime._eg_dispatch = dispatch_eg_method
    op = SimpleNamespace(
        id="eg.ingestion.ExplainFact",
        binding=EgMethod(service="ExplainFact", op="ExplainFact"),
    )
    client = RecordingClient()
    assert asyncio.run(runtime.dispatch(op, dict(TRIPLE), context(client))) == 47
    assert client.sent[0][0] == "ExplainFact"
    assert client.sent[0][1] == TRIPLE
    client.error = EngineResponseError("FACT_NOT_FOUND", "no such fact in this tenant")
    with pytest.raises(EngineRefusal) as refused:
        asyncio.run(runtime.dispatch(op, dict(TRIPLE), context(client)))
    assert refused.value.code == "FACT_NOT_FOUND"

    # Fail-closed while the wheel lacks the method: the pinned registry holds
    # no ``eg.ingestion.ExplainFact``, so no ``why`` intent resolves to it.
    from arbora.api.ops.registry_factory import get_registry

    pinned = get_registry()
    assert pinned.get("eg.ingestion.ExplainFact") is None
    without = IntentResolver().resolve(
        "why",
        FACT_QUESTION,
        [describe_op(pinned["access.check"])],
        scope_ref="scope-1",
        params=dict(TRIPLE),
    )
    assert without.op != "eg.ingestion.ExplainFact"
