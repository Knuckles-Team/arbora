"""The run-trace measure forwards the engine ``RunMetrics`` query (ARBORA-OPS-R061)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import usage
from arbora.api.ops.registry_factory import get_registry
from arbora.pin_lag import medulla as pin_lag
from tests.api._lane_double import EngineDouble, context

OP = next(op for op in usage.operations() if op.id == "usage.index.query")
QUERY = {
    "query": "latency",
    "group_by": "technique",
    "window_start_ms": 0,
    "window_end_ms": 10,
    "technique": "rerank",
    "arm": "a",
    "config_digest": "c" * 8,
}
EVIDENCE: dict[str, Any] = {
    "accounting_version": 2,
    "observation_interval": {"start_ms": 0, "end_ms": 10},
    "index_watermark_ms": 9,
    "source_coverage": {"expected_runs": 5, "recorded_runs": 4},
    "next_cursor": "page-2",
}
ANSWER = {
    "query": "latency",
    "groups": [{"key": "rerank", "value": 120.0, "trace_count": 4}],
    **EVIDENCE,
}


def _engine_serves(monkeypatch: pytest.MonkeyPatch) -> None:
    """Structural double for a pin that declares the ``RunMetrics`` method."""
    import medulla.generated as generated

    monkeypatch.setattr(pin_lag, "require_methods", lambda *_names: None)
    monkeypatch.setattr(
        generated, "METHOD_IDS", frozenset(generated.METHOD_IDS) | {"RunMetrics"}
    )

    async def send(client: Any, method: str, params: Any, graph: str, **keywords: Any):
        return await client._send(method, params, graph, **keywords)

    monkeypatch.setattr(generated, "send_by_id", send)


@pytest.mark.spec("ARBORA-OPS-R061.1")
def test_models_validate_the_query_window_and_filters() -> None:
    parsed = usage.UsageIndexQuery.model_validate(QUERY)
    assert parsed.schema_version == 1 and parsed.technique == "rerank"
    for bad in (
        {**QUERY, "window_end_ms": 0},  # empty window
        {k: v for k, v in QUERY.items() if k != "window_end_ms"},  # half a window
        {**QUERY, "query": "tokens_per_second"},  # not a measure
        {**QUERY, "group_by": "model"},  # not a grouping
        {**QUERY, "arm": ""},
        {**QUERY, "p95_bound_ms": 1},  # no field the schema does not name
    ):
        with pytest.raises(ValidationError):
            usage.UsageIndexQuery.model_validate(bad)
    assert usage.UsageIndexQuery.model_validate({"query": "score"}).group_by is None


@pytest.mark.spec("ARBORA-OPS-R061.2")
@pytest.mark.asyncio
async def test_projection_is_engine_aggregate_without_local_arithmetic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _engine_serves(monkeypatch)
    client = EngineDouble(RunMetrics=ANSWER)
    ctx = context(client, monkeypatch)
    answer = await usage.handle_usage_index_query(ctx, QUERY, OP)
    assert answer["value"] == ANSWER  # forwarded unchanged
    method, sent, graph, _ = client.sent[0]
    assert method == "RunMetrics" and graph == "tenant-content"
    assert sent["request"] == {
        "tenant": "tenant-a",  # the verified caller's, never the request's
        "query": "latency",
        "group_by": "technique",
        "window": {"start_ms": 0, "end_ms": 10},
        "technique": "rerank",
        "arm": "a",
        "config_digest": "c" * 8,
        "limit": 100,
    }
    assert client.claims == [{"principal": "alice"}]


@pytest.mark.spec("ARBORA-OPS-R061.3")
def test_registry_lists_operation_and_binder_composes_reader() -> None:
    ids = {op.id for op in get_registry()}
    assert {"usage.index.query", "usage.read"} <= ids
    assert OP.scopes == {"usage:read"} and OP.effect.name == "READ"


@pytest.mark.spec("ARBORA-OPS-R061.4")
@pytest.mark.asyncio
async def test_denied_stale_and_unproven_latency_expose_no_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla import EngineResponseError

    # The pinned engine lacks the method: refused, naming it, before any send.
    client = EngineDouble(RunMetrics=ANSWER)
    with pytest.raises(OperationRefused) as refused:
        await usage.handle_usage_index_query(context(client, monkeypatch), QUERY, OP)
    assert refused.value.code == "UNAVAILABLE"
    assert refused.value.details["missing"] == "RunMetrics"
    assert client.sent == []
    _engine_serves(monkeypatch)
    # A population that reports no such counter abstains: no group, never a zero.
    abstained = {
        "query": "latency",
        "groups": [],
        "abstained": "NO_MEASUREMENTS",
        **EVIDENCE,
    }
    answer = await usage.handle_usage_index_query(
        context(EngineDouble(RunMetrics=abstained), monkeypatch), QUERY, OP
    )
    assert answer["value"] == abstained
    # A malformed answer is unavailable and exposes nothing.
    with pytest.raises(OperationRefused) as malformed:
        await usage.handle_usage_index_query(
            context(EngineDouble(RunMetrics={"query": "latency"}), monkeypatch),
            QUERY,
            OP,
        )
    assert malformed.value.code == "UNAVAILABLE"
    # A foreign tenant is refused by the engine with its own code, and no rows.
    denied = EngineDouble(RunMetrics=EngineResponseError("ACCESS_DENIED", "no"))
    with pytest.raises(EngineRefusal):
        await usage.handle_usage_index_query(context(denied, monkeypatch), QUERY, OP)


@pytest.mark.spec("ARBORA-OPS-R061", "ARBORA-OPS-R061.5")
@pytest.mark.asyncio
async def test_browser_query_reconciles_with_independent_ledger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _engine_serves(monkeypatch)
    ledger = {"cost": 0.5, "tokens": 900.0, "solved": 4.0}
    client = EngineDouble(
        RunMetrics=lambda params: {
            "query": params["request"]["query"],
            "groups": [
                {
                    "key": "all",
                    "value": ledger[params["request"]["query"]],
                    "trace_count": 5,
                }
            ],
            **EVIDENCE,
        }
    )
    ctx = context(client, monkeypatch)
    for query, expected in ledger.items():
        answer = await usage.handle_usage_index_query(ctx, {"query": query}, OP)
        assert answer["value"]["groups"][0]["value"] == expected
    assert [sent[1]["request"]["query"] for sent in client.sent] == list(ledger)


@pytest.mark.spec("ARBORA-OPS-R982")
@pytest.mark.asyncio
async def test_answer_carries_accounting_version_interval_coverage_and_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla import EngineResponseError

    _engine_serves(monkeypatch)
    client = EngineDouble(RunMetrics=ANSWER)
    ctx = context(client, monkeypatch)
    paged = await usage.handle_usage_index_query(
        ctx, {"query": "solved", "limit": 7, "cursor": "page-1"}, OP
    )
    request = client.sent[0][1]["request"]
    assert request["limit"] == 7 and request["cursor"] == "page-1"
    value = paged["value"]
    assert value["accounting_version"] == 2 and value["next_cursor"] == "page-2"
    assert value["observation_interval"] == {"start_ms": 0, "end_ms": 10}
    assert value["source_coverage"] == {"expected_runs": 5, "recorded_runs": 4}
    assert value["index_watermark_ms"] == 9
    for bad in (
        {"limit": 0},
        {"limit": 501},
        {"cursor": ""},
        {"cursor": "x" * 513},
    ):
        with pytest.raises(ValidationError):
            usage.UsageIndexQuery.model_validate({"query": "solved", **bad})
    assert usage.UsageIndexQuery.model_validate({"query": "solved"}).limit == 100
    # A watermark may be null; a missing or malformed evidence field is unavailable.
    nulled = {**ANSWER, "index_watermark_ms": None, "next_cursor": None}
    ok = await usage.handle_usage_index_query(
        context(EngineDouble(RunMetrics=nulled), monkeypatch), QUERY, OP
    )
    assert ok["value"]["next_cursor"] is None
    for field, broken in (
        ("accounting_version", None),
        ("accounting_version", 0),
        ("observation_interval", {"start_ms": 0}),
        ("source_coverage", {"expected_runs": 1}),
        ("index_watermark_ms", "late"),
        ("next_cursor", 3),
    ):
        with pytest.raises(OperationRefused) as refused:
            await usage.handle_usage_index_query(
                context(
                    EngineDouble(RunMetrics={**ANSWER, field: broken}), monkeypatch
                ),
                QUERY,
                OP,
            )
        assert refused.value.code == "UNAVAILABLE"
    for field in ("index_watermark_ms", "next_cursor", "source_coverage"):
        gone = {k: v for k, v in ANSWER.items() if k != field}
        with pytest.raises(OperationRefused):
            await usage.handle_usage_index_query(
                context(EngineDouble(RunMetrics=gone), monkeypatch), QUERY, OP
            )
    # A malformed cursor keeps the engine's code.
    bad_cursor = EngineDouble(RunMetrics=EngineResponseError("CURSOR_INVALID", "no"))
    with pytest.raises(EngineRefusal) as invalid:
        await usage.handle_usage_index_query(
            context(bad_cursor, monkeypatch), {"query": "solved", "cursor": "?"}, OP
        )
    assert invalid.value.code == "CURSOR_INVALID"


GOOD_LIMITS = {
    "profile_revision": 2,
    "contract_revision": "c1",
    "workload": "10M runs, 3 tenants",
    "dataset_rows": 10_000_000,
    "query_p95_ms": 240,
    "unit": "ms",
    "measurement_boundary": "engine receive to engine reply",
}


@pytest.mark.spec("ARBORA-OPS-R983")
@pytest.mark.asyncio
async def test_usage_limits_forward_positive_finite_values_or_refuse_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import medulla.generated as generated

    limits_op = next(o for o in usage.operations() if o.id == "usage.limits.read")
    assert limits_op.scopes == {"usage:read"} and limits_op.effect.name == "READ"
    monkeypatch.setattr(pin_lag, "require_methods", lambda *_names: None)
    monkeypatch.setattr(
        generated, "METHOD_IDS", frozenset(generated.METHOD_IDS) | {"UsageLiveLimits"}
    )

    async def send(client: Any, method: str, params: Any, graph: str, **kw: Any):
        return await client._send(method, params, graph, **kw)

    monkeypatch.setattr(generated, "send_by_id", send)

    async def read(answer: Any) -> Any:
        client = EngineDouble(UsageLiveLimits=answer)
        return await usage.handle_usage_limits_read(
            context(client, monkeypatch), {}, limits_op
        )

    served = await read(GOOD_LIMITS)
    assert served["value"] == {**GOOD_LIMITS, "query_p95_ms": 240.0}
    for bad in (
        {**GOOD_LIMITS, "query_p95_ms": 0},
        {**GOOD_LIMITS, "query_p95_ms": float("inf")},
        {**GOOD_LIMITS, "query_p95_ms": float("nan")},
        {**GOOD_LIMITS, "query_p95_ms": True},
        {**GOOD_LIMITS, "dataset_rows": 0},
        {**GOOD_LIMITS, "profile_revision": 0},
        {**GOOD_LIMITS, "unit": ""},
        {**GOOD_LIMITS, "measurement_boundary": ""},
        {k: v for k, v in GOOD_LIMITS.items() if k != "workload"},
        None,
    ):
        with pytest.raises(OperationRefused) as refused:
            await read(bad)
        assert refused.value.code == "UNAVAILABLE"
    # An engine without the method answers UNAVAILABLE and nothing is sent.
    monkeypatch.undo()
    cold = EngineDouble(UsageLiveLimits=GOOD_LIMITS)
    with pytest.raises(OperationRefused) as pinned:
        await usage.handle_usage_limits_read(context(cold, monkeypatch), {}, limits_op)
    assert pinned.value.code == "UNAVAILABLE" and cold.sent == []
