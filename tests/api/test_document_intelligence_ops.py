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
        stub_op = SimpleNamespace(
            id=(
                "eg.query.RevokeEntityLink"
                if method == "RevokeEntityLink"
                else f"eg.coordination.{method}"
            ),
            binding=EgMethod(service=method, op=method),
        )
        with pytest.raises(EngineRefusal) as refused:
            asyncio.run(runtime.dispatch(stub_op, params, context(client)))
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


# ---------------------------------------------------------------------------
# The rollup journey (ARBORA-OPS-R988 / R988.6): the document competency
# questions answered through the door. The medulla competency fixtures are in
# flight, so the journey carries its own test data -- a kinship corpus, the
# recorded worker batches and a portable ontology -- and the engine answers
# from a recording double; every assertion is about the door carrying data
# unchanged, never about arbora composing an answer.
# ---------------------------------------------------------------------------

#: The kinship corpus of the journey (test data only), with the cited spans
#: at their exact offsets.
CORPUS = (
    "Mr. Bennet and Mrs. Bennet had five daughters: Jane, Elizabeth, Mary, "
    "Kitty and Lydia Bennet. Elizabeth Bennet is the daughter of Mr. Bennet. "
    "Mr. Darcy, whose full name is Fitzwilliam Darcy, is a gentleman of "
    "Derbyshire, and Mr. Wickham is his friend."
)


def _span(needle: str) -> dict[str, Any]:
    """One cited span of the corpus at its exact offsets."""
    start = CORPUS.index(needle)
    return {"start": start, "end": start + len(needle), "text": needle}


SPAN_FAMILY = _span(
    "Mr. Bennet and Mrs. Bennet had five daughters: Jane, Elizabeth, Mary, "
    "Kitty and Lydia Bennet."
)
SPAN_DAUGHTER = _span("Elizabeth Bennet is the daughter of Mr. Bennet.")

#: The portable kinship document and the conversion the SDK codec answers with
#: (SCION-CONNECTOR-CONTROL-R936.1; the loss report is empty -- a lossless
#: round trip, MEDULLA-CQ-DOC-R011).
PORTABLE_DOCUMENT = (
    '{"schema_version": 1, "ontology_iri": "https://example.org/kinship", '
    '"classes": ["Person", "Man", "Woman", "Estate", "Place"], '
    '"properties": ["hasParent", "hasChild", "hasSibling", "marriedTo", '
    '"hasFriend", "livesAt", "owns", "birthYear", "name"]}'
)
KINSHIP_TTL = (
    "@prefix kin: <https://example.org/kinship#> .\n"
    "kin:Person a owl:Class .\n"
    "kin:Man rdfs:subClassOf kin:Person .\n"
    "kin:Woman rdfs:subClassOf kin:Person .\n"
    "kin:hasParent a owl:ObjectProperty ; owl:inverseOf kin:hasChild .\n"
)
KINSHIP_SHAPES = "@prefix sh: <http://www.w3.org/ns/shacl#> .\n"
IMPORT_PARAMS = {
    "document": PORTABLE_DOCUMENT,
    "connector": "pack:kinship",
    "ontology_iri": "https://example.org/kinship",
    "version": "1",
}

#: The recorded worker batches of the corpus (MEDULLA-CQ-DOC-R001.2), as the
#: SDK worker produced them: facts, derived fragments and a proposal.
RECORDED_BATCHES: list[dict[str, Any]] = [
    {
        "kind": "facts",
        "statements": [
            {
                "subject": "Mr. Bennet",
                "predicate": "hasParent",
                "object": "Elizabeth Bennet",
                "source_span": SPAN_FAMILY,
            }
        ],
        "extraction_provenance": {"model": "recorded", "digest": "f" * 64},
    },
    {
        "kind": "derived_fragments",
        "fragments": [
            {
                "text": "A drawing captioned Figure 1: Longbourn.",
                "kind": "VisionDescription",
                "model_id": "recorded-vision",
            }
        ],
        "extraction_provenance": {"model": "recorded", "digest": "d" * 64},
    },
    {
        "kind": "proposals",
        "proposal": {"add_property": "marriedTo", "sample_chapters": 4},
        "extraction_provenance": {"model": "recorded", "digest": "p" * 64},
    },
]

#: The competency questions of the journey (MEDULLA-CQ-DOC-R004, R006) and
#: the engine-wire answer of each, which the door must return unchanged.
Q3_QUERY = (
    'SELECT ?s WHERE { ?e kinship:name "Elizabeth Bennet" . ?e kinship:hasSibling ?s }'
)
Q3_ANSWER: dict[str, Any] = {
    "rows": [
        {"s": sister, "source_span": SPAN_FAMILY}
        for sister in ("Jane Bennet", "Mary Bennet", "Kitty Bennet", "Lydia Bennet")
    ]
}
Q5_INTENT = "why is Elizabeth Bennet a child of Mr. Bennet"
Q5_TRIPLE = {
    "subject": "Elizabeth Bennet",
    "predicate": "hasChild",
    "object": "Mr. Bennet",
}
Q5_ANSWER: dict[str, Any] = {
    "status": "entailed",
    "confidence": 0.9,
    "proof": {
        "kind": "rule",
        "axiom": "hasChild of ?x follows from hasParent ?x",
        "fact": {
            "subject": "Mr. Bennet",
            "predicate": "hasParent",
            "object": "Elizabeth Bennet",
        },
    },
    "leaves": [
        {
            "triple": ["Mr. Bennet", "hasParent", "Elizabeth Bennet"],
            "source_span": SPAN_DAUGHTER,
        }
    ],
}
COMMITTED = {"composed_digest": "a" * 64, "graph_version": 12, "changed": True}
ENGINE_ANSWERS = {
    "GraphSchema": COMMITTED,
    "SourceIngest": {"admitted": 1},
    "Sparql": Q3_ANSWER,
    "ExplainFact": Q5_ANSWER,
}


class WireClient:
    """The engine double of the journey: records every send, answers per method."""

    authenticated = True

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.sent: list[tuple[str, Any, str]] = []

    def use_verified_context(self, _claims: Any) -> Any:
        import contextlib

        return contextlib.nullcontext()

    async def _send(
        self, method: str, params: Any, graph: str, *, idempotency_key: Any = None
    ) -> Any:
        self.sent.append((method, params, graph))
        return self.answers[method]


def _kinship_codec() -> Any:
    """The SDK interchange double of the journey (the module is in flight)."""

    def from_portable(document: str) -> Any:
        assert document == PORTABLE_DOCUMENT
        return SimpleNamespace(
            ontology_ttl=KINSHIP_TTL,
            shapes_ttl=KINSHIP_SHAPES,
            loss_report=[],
        )

    return SimpleNamespace(from_portable=from_portable)


def _journey_registry(tmp_path: Path) -> Registry:
    """The registry the journey runs on: the served reads plus the portable ops."""
    document = catalog(
        (
            method_row("Sparql", "sparql:read", domain="reasoning"),
            method_row("ExplainFact", "kg:read", domain="ingestion"),
            method_row(
                "SourceIngest",
                "source:ingest",
                domain="ingestion",
                mutates=True,
                replay_class="OperationIdentity",
            ),
        ),
        (
            scope_row("sparql:read", "domain"),
            scope_row("kg:read", "domain"),
            scope_row("source:ingest", "domain"),
        ),
    )
    exclusions = tmp_path / "journey-exclusions.yaml"
    exclusions.write_text("exclusions: []\n")
    ops = load_eg_bindings(catalog=document, exclusions_path=exclusions)
    by_id = {op.id: op for op in ops}
    assert by_id["eg.reasoning.Sparql"].verb is Verb.ASK
    assert by_id["eg.ingestion.ExplainFact"].verb is Verb.ASK
    assert by_id["eg.ingestion.SourceIngest"].verb is Verb.WRITE
    from arbora.api.ops import ontology_portable as portable

    return Registry((*portable.operations(), *ops), catalog=document)


def _door_invoke(registry: Registry, client: Any) -> Any:
    """The engine leg of the door: the real runtime over the recording engine.

    The client is the journey's engine double, which records every send and
    answers per method; the context helper only holds it, so the double's
    duck-typed surface is what the door needs.
    """
    runtime = object.__new__(BoundOperationRuntime)
    runtime._eg_dispatch = dispatch_eg_method

    async def invoke(op_id: str, arguments: Any, caller: Any, surface: Any, **_kw: Any):
        op = registry.get(op_id)
        assert op is not None
        result = await runtime.dispatch(op, dict(arguments), context(client))
        # A composite handler answers its own ``{"value": ...}`` envelope; an
        # engine method answers its wire body, which passes through unchanged.
        if isinstance(result, dict) and set(result) == {"value"}:
            result = result["value"]
        return SimpleNamespace(value=result, code="OK", details={})

    return invoke


def _assert_children_satisfied() -> None:
    """The rollup: every child row keeps its bound test with its own mark."""
    from tests.api import test_ontology_portable_ops as portable_ops

    children: tuple[tuple[Any, str], ...] = (
        (
            portable_ops.test_import_converts_then_admits_and_export_returns_the_loss_report,
            "ARBORA-OPS-R988.1",
        ),
        (
            test_modelling_methods_are_listed_and_pass_codes_through,
            "ARBORA-OPS-R988.2",
        ),
        (
            test_why_resolves_a_fact_to_explain_fact_with_source_spans,
            "ARBORA-OPS-R988.3",
        ),
        (
            test_drain_control_and_link_revocation_preview_first_and_pass_refusals_through,
            "ARBORA-OPS-R988.4",
        ),
        (test_document_questions_are_answered_through_the_door, "ARBORA-OPS-R988.6"),
    )
    for test, row in children:
        rows = {
            arg for mark in test.pytestmark if mark.name == "spec" for arg in mark.args
        }
        assert row in rows, f"{test.__name__} does not carry {row}"


def _import_kinship(projection: Any, client: WireClient) -> dict[str, Any]:
    """The portable ontology through ``ontology.portable.import`` and the codec."""
    from arbora.api.mcp.verbs import dispatch_verb

    answer = asyncio.run(
        dispatch_verb(
            "write",
            projection,
            op="ontology.portable.import",
            params=dict(IMPORT_PARAMS),
            idempotency_key="key:kinship-1",
        )
    )
    assert answer["ok"] is True
    result = answer["result"]
    # The engine holds the codec's Turtle with its digest, and the answer
    # carries the engine's commit and the codec's empty loss report as-is.
    assert result["composed_digest"] == COMMITTED["composed_digest"]
    assert result["loss_report"] == []
    sends = [entry for entry in client.sent if entry[0] == "GraphSchema"]
    assert len(sends) == 1
    body = sends[0][1]["op"]
    assert body["op"] == "import_ontology"
    assert body["ontology_ttl"] == KINSHIP_TTL
    assert body["shapes_ttl"] == KINSHIP_SHAPES
    assert body["connector"] == "pack:kinship"
    assert body["version"] == "1"
    return result


def _replay_batches(projection: Any, client: WireClient) -> None:
    """The recorded worker batches through the door, each received unchanged."""
    from arbora.api.mcp.verbs import dispatch_verb

    for index, batch in enumerate(RECORDED_BATCHES):
        answer = asyncio.run(
            dispatch_verb(
                "write",
                projection,
                op="eg.ingestion.SourceIngest",
                params=dict(batch),
                idempotency_key=f"key:batch-{index}",
            )
        )
        assert answer["ok"] is True
    replays = [entry for entry in client.sent if entry[0] == "SourceIngest"]
    assert [entry[1] for entry in replays] == [
        dict(batch) for batch in RECORDED_BATCHES
    ]


def _ask_and_why(
    projection: Any, client: WireClient
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Q3 through ``ask`` and Q5 through ``why``, each the engine wire answer."""
    from arbora.api.mcp.verbs import dispatch_verb

    sisters = asyncio.run(
        dispatch_verb(
            "ask", projection, op="eg.reasoning.Sparql", params={"query": Q3_QUERY}
        )
    )
    assert sisters["ok"] is True
    assert sisters["result"] == Q3_ANSWER

    children = asyncio.run(
        dispatch_verb("why", projection, intent=Q5_INTENT, params=dict(Q5_TRIPLE))
    )
    assert children["ok"] is True
    assert children["meta"]["resolved_op"] == "eg.ingestion.ExplainFact"
    assert children["result"] == Q5_ANSWER
    return sisters["result"], children["result"]


def _assert_spans_reextract(answer: Any) -> None:
    """Every cited span of an answer re-extracts from the corpus text."""
    if isinstance(answer, dict):
        if {"start", "end", "text"} <= answer.keys():
            assert CORPUS[answer["start"] : answer["end"]] == answer["text"]
        for child in answer.values():
            _assert_spans_reextract(child)
    elif isinstance(answer, list):
        for child in answer:
            _assert_spans_reextract(child)


@pytest.mark.spec("ARBORA-OPS-R988", "ARBORA-OPS-R988.6")
def test_document_questions_are_answered_through_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The pinned wheel lacks ExplainFact; declare it for the journey, the same
    # future state the fixture catalog represents at the registry layer.
    import medulla.generated as generated
    import medulla.generated._runtime as runtime_ids

    from arbora.pin_lag import scion_sdk as pin

    carried = frozenset(generated.METHOD_IDS) | {"ExplainFact"}
    monkeypatch.setattr(generated, "METHOD_IDS", carried)
    monkeypatch.setattr(runtime_ids, "METHOD_IDS", carried)

    _assert_children_satisfied()
    registry = _journey_registry(tmp_path)
    client = WireClient(ENGINE_ANSWERS)
    projection = _why_projection(registry, _door_invoke(registry, client))
    monkeypatch.setattr(pin, "require_interchange", _kinship_codec)
    _import_kinship(projection, client)
    _replay_batches(projection, client)
    sisters, children = _ask_and_why(projection, client)
    _assert_spans_reextract(sisters)
    _assert_spans_reextract(children)
