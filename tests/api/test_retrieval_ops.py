"""Focused authority tests for ``retrieval.search`` (ARBORA-OPS-R021.2.1)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import VerifiedCaller, require_scopes
from arbora.api.ops import retrieval
from arbora.api.ops.retrieval import (
    RetrievalFreshnessOutcome,
    RetrievalHit,
    RetrievalSearchOutcome,
    SourceFreshness,
)
from arbora.api.registry import AuditClass, Effect
from tests.api._engine_double import EngineDouble
from tests.api._engine_double import context as engine_context
from tests.api._ops_support import tenant_store_context


class _FakeRetriever:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []
        self.freshness_calls: list[str] = []

    async def freshness(self, *, tenant: str) -> RetrievalFreshnessOutcome:
        self.freshness_calls.append(tenant)
        return RetrievalFreshnessOutcome(
            tenant=tenant, sources={"docs": SourceFreshness(state="completed")}
        )

    async def search(
        self, *, tenant: str, query: str, context_budget: int
    ) -> RetrievalSearchOutcome:
        self.calls.append((tenant, query, context_budget))
        return RetrievalSearchOutcome(
            tenant=tenant,
            hits=(
                RetrievalHit(ref="a", text="one", tokens=60),
                RetrievalHit(ref="b", text="two", tokens=60),
            ),
        )


def _context(retriever: object | None):
    return tenant_store_context(store=retriever, service_name="retriever")


@pytest.mark.spec("ARBORA-OPS-R021.2.1")
async def test_search_reaches_engine_under_callers_tenant_within_budget(
    op_by_id,
) -> None:
    fake = _FakeRetriever()
    op = op_by_id(retrieval.operations(), "retrieval.search")
    result = await retrieval.handle_retrieval_search(
        _context(fake), {"query": "q", "context_budget": 100}, op
    )
    assert fake.calls == [("tenant-a", "q", 100)]
    assert result["value"]["tenant"] == "tenant-a"
    assert [h["ref"] for h in result["value"]["hits"]] == ["a"]
    assert op.scopes == frozenset({"memory:read"})


@pytest.mark.spec("ARBORA-OPS-R021.2.1")
async def test_search_fails_closed_when_retriever_not_composed(op_by_id) -> None:
    op = op_by_id(retrieval.operations(), "retrieval.search")
    with pytest.raises(OperationRefused) as excinfo:
        await retrieval.handle_retrieval_search(
            _context(None), {"query": "q", "context_budget": 100}, op
        )
    assert excinfo.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R021.2.2")
async def test_freshness_reaches_engine_under_callers_tenant_read_only(
    op_by_id,
) -> None:
    fake = _FakeRetriever()
    op = op_by_id(retrieval.operations(), "retrieval.freshness")
    result = await retrieval.handle_retrieval_freshness(_context(fake), {}, op)
    assert fake.freshness_calls == ["tenant-a"]
    age = {"state": "completed", "synced_at_ms": None, "connector_state": None}
    assert result["value"] == {
        "tenant": "tenant-a",
        "sources": {"docs": age},
        "unavailable": [],
    }
    assert op.scopes == frozenset({"memory:read"})
    assert op.verb.value == "find"


@pytest.mark.spec("ARBORA-OPS-R021.2.2")
async def test_freshness_fails_closed_when_retriever_not_composed(op_by_id) -> None:
    op = op_by_id(retrieval.operations(), "retrieval.freshness")
    with pytest.raises(OperationRefused) as excinfo:
        await retrieval.handle_retrieval_freshness(_context(None), {}, op)
    assert excinfo.value.code == "UNAVAILABLE"


# --- feedback and agent knowledge scope (ARBORA-OPS-R854) ---------------------------------

_RETRIEVAL_OPS = {op.id: op for op in retrieval.operations()}


@pytest.mark.spec("ARBORA-OPS-R854.1")
def test_feedback_and_scope_operations_listed() -> None:
    feedback = _RETRIEVAL_OPS["retrieval.feedback"]
    scope = _RETRIEVAL_OPS["agent.knowledge_scope.set"]
    assert feedback.effect is Effect.WRITE
    assert feedback.scopes == frozenset({"memory:write"})
    assert scope.effect is Effect.WRITE
    assert scope.scopes == frozenset({"node:write"})
    assert scope.audit is AuditClass.IDENTITY_CHAIN
    assert set(retrieval.NATIVE_IDEMPOTENCY) == {
        "retrieval.feedback",
        "agent.knowledge_scope.set",
    }


@pytest.mark.spec("ARBORA-OPS-R854.1")
def test_feedback_principal_comes_from_admission() -> None:
    body = {"document_ref": "d1", "kind": "upvote", "weight": 1.0}
    assert retrieval.RetrievalFeedbackParams.model_validate(body)
    with pytest.raises(ValidationError):
        retrieval.RetrievalFeedbackParams.model_validate(
            {"principal": "someone-else", **body}
        )
    with pytest.raises(ValidationError):
        retrieval.RetrievalFeedbackParams.model_validate(
            {"document_ref": "d1", "kind": "implicit_click"}
        )


@pytest.mark.spec("ARBORA-OPS-R854", "ARBORA-OPS-R854.2")
async def test_scope_and_feedback_served(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = EngineDouble(monkeypatch)
    scopes: dict[str, list[str]] = {}
    ranks = {"d1": 2, "d2": 1}

    def set_scope(p: dict[str, Any]) -> Any:
        import msgpack

        updates = msgpack.unpackb(p["updates_msgpack"], raw=False)
        if "s-admin" in updates["knowledgeScope"]:
            raise EngineRefusal("SCOPE_SET_UNKNOWN")
        scopes[p["node_id"]] = updates["knowledgeScope"]
        return {"node_id": p["node_id"]}

    def feedback(p: dict[str, Any]) -> Any:
        ranks[p["document_ref"]] += 5 if p["kind"] == "upvote" else -5
        return {"recorded": True}

    engine.serve("CompareAndSetNodeFields", set_scope)
    engine.install(retrieval)
    engine.serve("RetrievalFeedbackRecord", feedback)
    engine.install()
    ctx = engine_context()

    await retrieval.handle_agent_knowledge_scope_set(
        ctx,
        {"agent_id": "a1", "sources": ["docs"]},
        _RETRIEVAL_OPS["agent.knowledge_scope.set"],
    )
    with pytest.raises(EngineRefusal) as widened:
        await retrieval.handle_agent_knowledge_scope_set(
            ctx,
            {"agent_id": "a1", "sources": ["s-admin"]},
            _RETRIEVAL_OPS["agent.knowledge_scope.set"],
        )
    assert widened.value.code == "SCOPE_SET_UNKNOWN"
    assert scopes == {"a1": ["docs"]}

    before = dict(ranks)
    await retrieval.handle_retrieval_feedback(
        ctx,
        {"document_ref": "d2", "kind": "upvote", "weight": 1.0},
        _RETRIEVAL_OPS["retrieval.feedback"],
    )
    # The rank change is the engine's: arbora sends one event and reorders nothing.
    assert ranks["d2"] > before["d2"] and ranks["d1"] == before["d1"]
    sent = next(p for m, p, _ in engine.sent if m == "RetrievalFeedbackRecord")
    assert "principal" not in sent
    caller = VerifiedCaller(
        principal="person:one",
        tenant="tenant:one",
        effective_scopes=frozenset({"memory:read"}),
        engine_claims={},
        principal_kind="human",
        authenticated=True,
        delegated=False,
        credential_kind="bearer",
        policy_revision="rev-1",
    )
    for op_id in ("retrieval.feedback", "agent.knowledge_scope.set"):
        refused = require_scopes(_RETRIEVAL_OPS[op_id], caller)
        assert refused is not None and refused.code == "SCOPE_REQUIRED"


@pytest.mark.spec("ARBORA-OPS-R868")
async def test_read_span_sends_only_the_four_fields_the_engine_takes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = EngineDouble(monkeypatch)
    digest = "b" * 64
    engine.serve(
        "ReadSpan",
        lambda p: {"document_id": p["document_id"], "toc_digest": digest, "text": "x"},
    )
    engine.install()
    ctx = engine_context()
    listing = await retrieval.handle_retrieval_documents_list(
        ctx, {"document_ids": ["d1"]}, _RETRIEVAL_OPS["retrieval.documents.list"]
    )
    span = await retrieval.handle_retrieval_span_read(
        ctx,
        {
            "document_id": "d1",
            "revision": 1,
            "line_start": 0,
            "line_end": 4,
            "toc_digest": digest,
        },
        _RETRIEVAL_OPS["retrieval.span.read"],
    )
    assert listing["value"]["documents"][0]["toc_digest"] == digest
    assert span["value"]["toc_digest"] == digest
    keys = {
        frozenset(params) for method, params, _ in engine.sent if method == "ReadSpan"
    }
    assert keys == {frozenset({"document_id", "revision", "line_start", "line_end"})}
    with pytest.raises(ValidationError, match="toc_digest"):
        retrieval.RetrievalSpanReadParams.model_validate(
            {"document_id": "d1", "revision": 1, "line_start": 0, "line_end": 4}
        )


@pytest.mark.spec("ARBORA-OPS-R868.1")
async def test_a_stale_toc_digest_refuses_before_the_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A digest the document no longer has refuses; the answer is the 3.3.6 ``ReadSpanResult``."""
    from arbora.api.invoke.pipeline import OperationRefused
    from tests import engine_wire

    current = "b" * 64

    def read(p: dict[str, Any]) -> dict[str, Any]:
        return {
            "byte_end": 1,
            "byte_start": 0,
            "document_id": p["document_id"],
            "line_end": p["line_end"],
            "line_start": p["line_start"],
            "revision": p["revision"],
            "source_digest": "c" * 64,
            "text": "x",
            "toc_digest": current,
        }

    client = engine_wire.install(
        monkeypatch, engine_wire.WireClient({"ReadSpan": read})
    )
    ctx = engine_wire.context(client)
    op = _RETRIEVAL_OPS["retrieval.span.read"]
    asked = {"document_id": "d1", "revision": 1, "line_start": 0, "line_end": 4}
    fresh = await retrieval.handle_retrieval_span_read(
        ctx, {**asked, "toc_digest": current}, op
    )
    assert fresh["value"]["text"] == "x"
    with pytest.raises(OperationRefused) as refused:
        await retrieval.handle_retrieval_span_read(
            ctx, {**asked, "toc_digest": "a" * 64}, op
        )
    assert refused.value.code == "TOC_DIGEST_STALE"
    # The engine's own request model forbids the digest: it is never sent.
    assert all("toc_digest" not in params for _m, params, _g in client.calls)


# --- the verified agent reference (ARBORA-OPS-R883) -----------------------------------------


def _eg_op(method: str) -> Any:
    return SimpleNamespace(binding=SimpleNamespace(kind="eg", service=method))


def _who(kind: str, agent: str | None = None) -> Any:
    claims = {"agent_id": agent} if agent else {}
    return SimpleNamespace(principal_kind=kind, engine_claims=claims)


@pytest.mark.spec("ARBORA-OPS-R883")
def test_agent_ref_is_taken_from_identity() -> None:
    from arbora.api.invoke.agent_ref import AGENT_REF_METHODS, bind_agent_ref
    from arbora.security.operation_result import OpError

    assert len(AGENT_REF_METHODS) == 6
    for method in sorted(AGENT_REF_METHODS):
        op = _eg_op(method)
        agent = _who("agent", "agent:one")
        bound = bind_agent_ref(op, {"k": 1}, agent)
        assert not isinstance(bound, OpError)
        assert bound["agent_ref"] == "agent:one" and bound["k"] == 1
        reused = bind_agent_ref(op, {"agent_ref": "agent:one"}, agent)
        assert not isinstance(reused, OpError)
        assert reused["agent_ref"] == "agent:one"
        forged = bind_agent_ref(op, {"agent_ref": "agent:two"}, agent)
        assert isinstance(forged, OpError) and forged.code == "AGENT_REF_FORGED"
        human = _who("human")
        kept = bind_agent_ref(op, {"k": 1}, human)
        assert not isinstance(kept, OpError)
        assert "agent_ref" not in kept
        refused = bind_agent_ref(op, {"agent_ref": "x"}, human)
        assert isinstance(refused, OpError)
        assert refused.code == "AGENT_REF_FORGED"
    other = {"k": 1, "agent_ref": "x"}
    assert bind_agent_ref(_eg_op("GetNodesByLabel"), other, _who("human")) is other


# --- the bound retrieval provider (ARBORA-OPS-R864) -----------------------------------------


@pytest.mark.spec("ARBORA-OPS-R864")
async def test_bound_provider_only_and_zero_alternate_calls_on_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.ops import _decide

    class _Provider(_FakeRetriever):
        def __init__(self, digest: str) -> None:
            super().__init__()
            self.config_digest = digest

    bound, other = _Provider("d1"), _Provider("d9")
    engine = EngineDouble(monkeypatch)
    records = {
        "ok": {"retrieval_binding": {"provider": "p1", "config_digest": "d1"}},
        "drift": {"retrieval_binding": {"provider": "p1", "config_digest": "dX"}},
        "gone": {"retrieval_binding": {"provider": "p3", "config_digest": "d1"}},
        "bare": {},
    }
    engine.serve("DecisionLog", lambda p: records[p["op"]["record_id"]])
    engine.install(_decide)
    context = _context(None)
    context.services = {"retrievers": {"p1": bound, "p2": other}}
    context.client = object()
    op = _RETRIEVAL_OPS["retrieval.search"]

    def search(record: str) -> Any:
        return retrieval.handle_retrieval_search(
            context,
            {"query": "q", "context_budget": 100, "decision_record_id": record},
            op,
        )

    # The reasoning model never changes the provider: two calls reach the same one.
    await search("ok")
    await search("ok")
    assert len(bound.calls) == 2 and other.calls == []
    for record, code, field in (
        ("gone", "UNAVAILABLE", "reason"),
        ("drift", "POLICY_DENIED", "reason"),
        ("bare", "INVALID_ARGUMENT", "field"),
    ):
        with pytest.raises(OperationRefused) as refused:
            await search(record)
        assert refused.value.code == code and field in refused.value.details
    assert len(bound.calls) == 2 and other.calls == []


@pytest.mark.spec("ARBORA-OPS-R021.2.2")
async def test_the_served_retriever_tells_how_old_each_source_of_the_caller_is() -> (
    None
):
    from arbora.api.domain.ingest.service import (
        IngestSourceInventory,
        IngestSourceRecord,
        IngestSourceState,
    )
    from arbora.api.ops.retrieval_space import EngineRetriever

    class Runner:
        async def list_sources(
            self, *, tenant: str, caller: Any
        ) -> IngestSourceInventory:
            assert (tenant, caller) == ("tenant-a", "the caller")
            held: Any = {"tenant": tenant, "state": next(iter(IngestSourceState))}
            return IngestSourceInventory(
                sources=(
                    IngestSourceRecord(source_id="notes/new", **held),
                    IngestSourceRecord(
                        source_id="notes/all",
                        sync_state="failed",
                        synced_at_ms=7,
                        connector_state="connected",
                        **held,
                    ),
                ),
                unavailable=("mail",),
            )

    context = SimpleNamespace(caller="the caller", services={"ingest_runner": Runner()})
    told = await EngineRetriever().bind(context).freshness(tenant="tenant-a")
    assert told.sources["notes/new"].model_dump() == {
        "state": "never",
        "synced_at_ms": None,
        "connector_state": None,
    }
    assert told.sources["notes/all"].model_dump() == {
        "state": "failed",
        "synced_at_ms": 7,
        "connector_state": "connected",
    }
    # A server that did not answer is named, so its silence does not read as "no source".
    assert told.unavailable == ("mail",)
