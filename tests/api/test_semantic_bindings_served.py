"""Column vector bindings forward the engine semantic index (ARBORA-OPS-R984)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import semantic_bindings

OPS = {op.id: op for op in semantic_bindings.operations()}


def _binding(binding_id: str, column: str = "body", generation: int = 1) -> dict:
    return {
        "binding_id": binding_id,
        "source_selector": {
            "kind": "sql_column_ref",
            "selector": {
                "catalog_id": "cat",
                "schema_id": "sch",
                "table_id": "docs",
                "column_id": column,
            },
        },
        "model_id": "embed-1",
        "dimension": 8,
        "metric": "cosine",
        "durable_state": "live",
        "generation": generation,
        "source_revision": "rev-3",
    }


class Engine:
    """The semantic index: bindings by id, one live generation each."""

    def __init__(self) -> None:
        self.bindings: dict[str, dict] = {"b1": _binding("b1"), "b2": _binding("b2")}
        self.sent: list[tuple[dict, bool]] = []
        self.refuse: str | None = None

    async def __call__(
        self, context: Any, method: str, params: dict, *, idempotent: bool = False
    ) -> Any:
        assert method == "SemanticIndex"
        op = params["op"]
        self.sent.append((op, idempotent))
        assert op["tenant_id"] == "tenant-a"  # the verified caller's, never a param
        kind = op["op"]
        if kind == "list_bindings":
            return {
                "bindings": list(self.bindings.values()),
                "next_cursor": "next",
            }
        if kind == "binding":
            found = self.bindings.get(op["binding_id"])
            return {"binding": found} if found else {}
        if kind == "live_generation":
            return {"indexed_rows": 40, "index_bytes": 2048, "freshness_ms": 15}
        if kind == "admit_binding":
            if self.refuse:
                raise OperationRefused(self.refuse)
            selector = op["draft"]["source_selector"]["selector"]
            self.bindings[op["binding_id"]] = _binding(
                op["binding_id"], selector["column_id"]
            )
            return {"result": "binding"}
        if kind == "drop_binding":
            self.bindings.pop(op["binding_id"], None)
            return {"result": "empty"}
        raise AssertionError(kind)


def _context() -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant-a"), idempotency_key="key-1"
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    fake = Engine()
    monkeypatch.setattr(semantic_bindings, "engine_send", fake)
    return fake


async def _check_list(engine: Engine, context: Any) -> None:
    listed = (
        await semantic_bindings.handle_bindings_list(
            context, {"limit": 5, "table_id": "docs"}, OPS["semantic.bindings.list"]
        )
    )["value"]
    assert listed["next_cursor"] == "next"
    assert listed["bindings"][0] == {
        "binding_id": "b1",
        "catalog_id": "cat",
        "schema_id": "sch",
        "table_id": "docs",
        "column_id": "body",
        "model_id": "embed-1",
        "dimension": 8,
        "metric": "cosine",
        "state": "live",
        "generation": 1,
        "indexed_rows": 40,
        "index_bytes": 2048,
        "freshness_ms": 15,
        "schema_revision": "rev-3",
    }
    asked = engine.sent[0][0]
    assert asked["filter"]["max_results"] == 5
    assert asked["filter"]["source_entity_ids"] == ["docs"]


async def _check_bind(engine: Engine, context: Any) -> None:
    bound = (
        await semantic_bindings.handle_bindings_bind(
            context,
            {"table_id": "cat.sch.docs", "column_id": "title", "model_id": "embed-1"},
            OPS["semantic.bindings.bind"],
        )
    )["value"]["binding"]
    assert bound["column_id"] == "title" and bound["indexed_rows"] == 40
    admit = next(op for op, _ in engine.sent if op["op"] == "admit_binding")
    selector = admit["draft"]["source_selector"]
    assert selector["kind"] == "sql_column_ref"
    assert selector["selector"] == {
        "catalog_id": "cat",
        "schema_id": "sch",
        "table_id": "docs",
        "column_id": "title",
    }
    assert admit["idempotency_key"] == "key-1"
    assert all(idem for op, idem in engine.sent if op["op"] == "admit_binding")


async def _check_unbind(engine: Engine, context: Any) -> None:
    gone = (
        await semantic_bindings.handle_bindings_unbind(
            context,
            {"binding_id": "b1", "expected_generation": 1},
            OPS["semantic.bindings.unbind"],
        )
    )["value"]
    drop = next(op for op, _ in engine.sent if op["op"] == "drop_binding")
    assert drop["expected_generation"] == 1 and drop["binding_id"] == "b1"
    assert gone["binding"] is None and "b1" not in engine.bindings


@pytest.mark.spec("ARBORA-OPS-R984")
@pytest.mark.asyncio
async def test_list_bind_and_unbind_forward_semantic_index_ops_and_read_back(
    engine: Engine,
) -> None:
    context = _context()
    await _check_list(engine, context)
    await _check_bind(engine, context)
    await _check_unbind(engine, context)
    for op_id in ("semantic.bindings.bind", "semantic.bindings.unbind"):
        spec = OPS[op_id]
        assert spec.confirm is not None
        assert spec.scopes == {"memory:write"} and spec.confirm.name == "PLAN"
    assert OPS["semantic.bindings.list"].scopes == {"memory:read"}
    assert set(semantic_bindings.NATIVE_IDEMPOTENCY) == {
        "semantic.bindings.bind",
        "semantic.bindings.unbind",
    }


@pytest.mark.spec("ARBORA-OPS-R984")
@pytest.mark.asyncio
async def test_engine_refusals_and_a_bad_table_reference_pass_or_refuse(
    engine: Engine,
) -> None:
    context = _context()
    engine.refuse = "COLUMN_UNKNOWN"
    with pytest.raises(OperationRefused) as unknown:
        await semantic_bindings.handle_bindings_bind(
            context,
            {"table_id": "cat.sch.docs", "column_id": "nope", "model_id": "m"},
            OPS["semantic.bindings.bind"],
        )
    assert unknown.value.code == "COLUMN_UNKNOWN"
    with pytest.raises(OperationRefused) as shape:
        await semantic_bindings.handle_bindings_bind(
            context,
            {"table_id": "docs", "column_id": "body", "model_id": "m"},
            OPS["semantic.bindings.bind"],
        )
    assert shape.value.code == "INVALID_ARGUMENT"
    admitted = [op for op, _ in engine.sent if op["op"] == "admit_binding"]
    assert len(admitted) == 1  # the malformed table reference never reached the engine
