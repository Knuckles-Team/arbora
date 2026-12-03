"""Column vector bindings served from the engine (ARBORA-OPS-R984)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import semantic_bindings as sb
from arbora.api.ops.registry_factory import get_registry
from tests.api._lane_double import EngineDouble, context

OPS = {op.id: op for op in sb.operations()}
BINDING = {
    "binding_id": "b1",
    "catalog_id": "c",
    "schema_id": "s",
    "table_id": "t",
    "column_id": "body",
    "model_id": "m",
    "dimension": 8,
    "metric": "cosine",
    "state": "active",
    "generation": 3,
    "schema_revision": 1,
}
LIVE = {"indexed_rows": 10, "index_bytes": 2048, "freshness_ms": 5}


def _engine(monkeypatch: pytest.MonkeyPatch, **extra: Any) -> EngineDouble:
    """A pin that declares the column fields, answering each SemanticIndex op."""
    import medulla.generated as generated

    monkeypatch.setattr(sb, "guard_field", lambda *_names: None)

    async def send(client: Any, method: str, params: Any, graph: str, **kw: Any):
        return await client._send(method, params, graph, **kw)

    monkeypatch.setattr(generated, "send_by_id", send)

    def answer(params: dict[str, Any]) -> Any:
        op = params["op"]["op"]
        return {
            "list_bindings": {"bindings": [BINDING], "next_cursor": "n2"},
            "binding": BINDING,
            "live_generation": LIVE,
            "admit_binding": {"binding_id": "b1"},
            "drop_binding": {"generation": 4},
        }[op]

    return EngineDouble(SemanticIndex=answer, **extra)


@pytest.mark.spec("ARBORA-OPS-R984")
@pytest.mark.asyncio
async def test_list_bind_and_unbind_forward_semantic_index_ops_and_read_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _engine(monkeypatch)
    ctx = context(client, monkeypatch)
    listed = await sb.handle_bindings_list(
        ctx, {"table_id": "t", "limit": 50}, OPS["semantic.bindings.list"]
    )
    assert listed["value"]["next_cursor"] == "n2"
    assert listed["value"]["bindings"][0]["indexed_rows"] == 10
    first = client.sent[0][1]["op"]
    assert first["op"] == "list_bindings" and first["tenant_id"] == "tenant-a"
    bound = await sb.handle_bindings_bind(
        ctx,
        {"table_id": "t", "column_id": "body", "model_id": "m", "idempotency_key": "k"},
        OPS["semantic.bindings.bind"],
    )
    admit = next(s for s in client.sent if s[1]["op"]["op"] == "admit_binding")
    selector = admit[1]["op"]["draft"]["source_selector"]
    assert selector["kind"] == "sql_column_ref" and selector["column_id"] == "body"
    assert admit[1]["op"]["idempotency_key"] == "k"
    assert bound["value"]["binding_id"] == "b1"  # the engine's read-back
    dropped = await sb.handle_bindings_unbind(
        ctx,
        {"binding_id": "b1", "expected_generation": 3, "idempotency_key": "k2"},
        OPS["semantic.bindings.unbind"],
    )
    drop = next(s for s in client.sent if s[1]["op"]["op"] == "drop_binding")
    assert drop[1]["op"]["expected_generation"] == 3
    assert dropped["value"]["generation"] == 3
    # A binding the engine reads back incompletely is UNAVAILABLE, never defaulted.
    partial = EngineDouble(
        SemanticIndex=lambda p: {"binding": {"binding_id": "b1"}}.get(p["op"]["op"], {})
    )
    with pytest.raises(OperationRefused) as refused:
        await sb.handle_bindings_unbind(
            context(partial, monkeypatch),
            {"binding_id": "b1", "expected_generation": 3, "idempotency_key": "k"},
            OPS["semantic.bindings.unbind"],
        )
    assert refused.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R984")
def test_scopes_confirmation_and_closed_params() -> None:
    assert OPS["semantic.bindings.list"].scopes == {"memory:read"}
    for op_id in ("semantic.bindings.bind", "semantic.bindings.unbind"):
        assert OPS[op_id].scopes == {"memory:write"}
        assert OPS[op_id].confirm is not None
    assert set(sb.NATIVE_IDEMPOTENCY) == {
        "semantic.bindings.bind",
        "semantic.bindings.unbind",
    }
    assert {op.id for op in get_registry()} >= set(OPS)
    with pytest.raises(ValidationError):
        sb.BindingsListParams(table_id="t", limit=201)
    with pytest.raises(ValidationError):
        sb.BindingsBindParams(table_id="t", column_id="c", model_id="m")


@pytest.mark.spec("ARBORA-OPS-R984")
@pytest.mark.asyncio
async def test_a_pin_without_the_column_fields_refuses_unavailable_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = EngineDouble(SemanticIndex={})
    ctx = context(client, monkeypatch)
    with pytest.raises(OperationRefused) as refused:
        await sb.handle_bindings_list(
            ctx, {"table_id": "t", "limit": 5}, OPS["semantic.bindings.list"]
        )
    assert refused.value.code == "UNAVAILABLE"
    assert refused.value.details["missing"] == "SemanticIndexOpListBindings.table_id"
    assert client.sent == []
