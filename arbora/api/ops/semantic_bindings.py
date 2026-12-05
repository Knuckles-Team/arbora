"""Column vector bindings, served from the engine semantic index (ARBORA-OPS-R984).

Arbora holds no binding table. Each operation forwards one engine ``SemanticIndex`` op as the
verified caller and reads the binding back from the engine: ``ListBindings`` and ``Binding``
describe it and ``LiveGeneration`` reports its live index. The engine refuses a column that does
not exist (``COLUMN_UNKNOWN``) or is not embeddable, and its refusal passes through unchanged.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import Confirm, OpSpec

READ_SCOPE = "memory:read"
WRITE_SCOPE = "memory:write"
METHOD = "SemanticIndex"
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "semantic.bindings.bind": "medulla:SemanticIndex.admit_binding",
        "semantic.bindings.unbind": "medulla:SemanticIndex.drop_binding",
    }
)
_ID = Field(min_length=1, max_length=512)


class BindingsListParams(Params):
    table_id: str | None = Field(default=None, min_length=1, max_length=512)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)
    limit: int = Field(default=50, ge=1, le=200)


class BindParams(Params):
    #: ``catalog.schema.table``, the three parts of the engine column reference.
    table_id: str = _ID
    column_id: str = _ID
    model_id: str = _ID


class UnbindParams(Params):
    binding_id: str = _ID
    expected_generation: int = Field(ge=0)


class BindingRow(Params):
    binding_id: str
    catalog_id: str
    schema_id: str
    table_id: str
    column_id: str
    model_id: str
    dimension: int
    metric: str
    state: str
    generation: int
    indexed_rows: int | None = None
    index_bytes: int | None = None
    freshness_ms: int | None = None
    schema_revision: str | None = None


class BindingsPage(Params):
    bindings: list[BindingRow]
    next_cursor: str | None = None


class BindingsResult(Params):
    value: dict[str, Any]


def _tenant(context: Any) -> str:
    return str(context.caller.tenant)


async def _op(
    context: Any, op: Mapping[str, Any], *, write: bool = False
) -> dict[str, Any]:
    body = {"op": {**op, "tenant_id": _tenant(context)}}
    answer = await engine_send(context, METHOD, body, idempotent=write)
    if not isinstance(answer, Mapping):
        raise unavailable(
            "the engine answered the semantic index with an unknown shape"
        )
    return dict(answer)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else str(getattr(value, "value", value))


def _row(binding: Mapping[str, Any], live: Mapping[str, Any]) -> dict[str, Any]:
    """One binding and its live generation as a closed row; a malformed one is unavailable."""
    selector = (binding.get("source_selector") or {}).get("selector") or {}
    try:
        row = BindingRow(
            binding_id=binding["binding_id"],
            catalog_id=selector["catalog_id"],
            schema_id=selector["schema_id"],
            table_id=selector["table_id"],
            column_id=selector["column_id"],
            model_id=binding["model_id"],
            dimension=binding["dimension"],
            metric=_text(binding["metric"]),
            state=_text(binding["durable_state"]),
            generation=binding["generation"],
            indexed_rows=live.get("indexed_rows"),
            index_bytes=live.get("index_bytes"),
            freshness_ms=live.get("freshness_ms"),
            schema_revision=binding.get("source_revision"),
        )
    except (KeyError, TypeError, ValueError):
        raise unavailable("the engine binding is missing a field") from None
    return row.model_dump(mode="json")


async def _live(context: Any, binding_id: str) -> Mapping[str, Any]:
    answer = await _op(context, {"op": "live_generation", "binding_id": binding_id})
    live = answer.get("live", answer)
    return live if isinstance(live, Mapping) else {}


async def _read_back(context: Any, binding_id: str) -> dict[str, Any] | None:
    """The binding as the engine reads it now, or ``None`` once the engine no longer has it."""
    answer = await _op(context, {"op": "binding", "binding_id": binding_id})
    binding = answer.get("binding")
    if not isinstance(binding, Mapping):
        return None
    return _row(binding, await _live(context, binding_id))


async def handle_bindings_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    query: dict[str, Any] = {
        "op": "list_bindings",
        "binding_id": "",
        "cursor": params.get("cursor"),
        "filter": {
            "max_results": params.get("limit", 50),
            "required_source_revision": None,
            "source_entity_ids": [params["table_id"]] if params.get("table_id") else [],
        },
    }
    answer = await _op(context, query)
    found = answer.get("bindings")
    if not isinstance(found, list):
        raise unavailable("the engine binding list is missing")
    rows = [
        _row(binding, await _live(context, str(binding.get("binding_id"))))
        for binding in found
    ]
    return {"value": {"bindings": rows, "next_cursor": answer.get("next_cursor")}}


def _column_ref(table_id: str, column_id: str) -> dict[str, str]:
    parts = table_id.split(".")
    if len(parts) != 3 or not all(parts):
        raise OperationRefused(
            "INVALID_ARGUMENT", {"field": "table_id", "form": "catalog.schema.table"}
        )
    return {
        "catalog_id": parts[0],
        "schema_id": parts[1],
        "table_id": parts[2],
        "column_id": column_id,
    }


def _binding_id(tenant: str, params: Mapping[str, Any]) -> str:
    key = "|".join(
        (tenant, params["table_id"], params["column_id"], params["model_id"])
    )
    return "binding:" + hashlib.sha256(key.encode()).hexdigest()[:32]


async def handle_bindings_bind(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Admit one column binding; the engine refuses an unknown or non-embeddable column."""
    if not context.idempotency_key:
        raise ValueError("Idempotency-Key is required")
    binding_id = _binding_id(_tenant(context), params)
    draft = {
        "tenant_id": _tenant(context),
        "binding_id": binding_id,
        "source_selector": {
            "kind": "sql_column_ref",
            "selector": _column_ref(params["table_id"], params["column_id"]),
        },
        "model": {"model_id": params["model_id"]},
    }
    await _op(
        context,
        {
            "op": "admit_binding",
            "binding_id": binding_id,
            "draft": draft,
            "idempotency_key": context.idempotency_key,
        },
        write=True,
    )
    return {"value": {"binding": await _read_back(context, binding_id)}}


async def handle_bindings_unbind(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Drop one binding at the generation the caller saw."""
    if not context.idempotency_key:
        raise ValueError("Idempotency-Key is required")
    await _op(
        context,
        {
            "op": "drop_binding",
            "binding_id": params["binding_id"],
            "expected_generation": params["expected_generation"],
            "idempotency_key": context.idempotency_key,
        },
        write=True,
    )
    return {"value": {"binding": await _read_back(context, params["binding_id"])}}


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.semantic_bindings"
    return (
        build_read_op(
            op_id="semantic.bindings.list",
            summary="List the column vector bindings of the semantic index",
            examples=("list the column vector bindings",),
            params=BindingsListParams,
            result=BindingsResult,
            handler=f"{module}.handle_bindings_list",
            scope=READ_SCOPE,
        ),
        build_write_op(
            op_id="semantic.bindings.bind",
            summary="Bind one table column to a vector index",
            examples=("embed this column",),
            params=BindParams,
            result=BindingsResult,
            handler=f"{module}.handle_bindings_bind",
            scope=WRITE_SCOPE,
            confirm=Confirm.PLAN,
        ),
        build_write_op(
            op_id="semantic.bindings.unbind",
            summary="Drop one column vector binding",
            examples=("drop this column vector binding",),
            params=UnbindParams,
            result=BindingsResult,
            handler=f"{module}.handle_bindings_unbind",
            scope=WRITE_SCOPE,
            confirm=Confirm.PLAN,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "handle_bindings_bind",
    "handle_bindings_list",
    "handle_bindings_unbind",
    "operations",
    "specs",
]
