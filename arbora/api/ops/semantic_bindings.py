"""Column vector bindings served from the engine (ARBORA-OPS-R984).

The engine owns the semantic index and its bindings
(MEDULLA-FEDERATED-QUERY-R077.2: the ``SemanticIndex`` ops ``ListBindings``,
``Binding``, ``LiveGeneration``, ``AdmitBinding`` and ``DropBinding``). Arbora
forwards each as the verified caller, stores nothing and holds no second
binding table. A write returns the binding as the engine reads it back.

PIN-LAG (MEDULLA-FEDERATED-QUERY-R077.2): the pinned engine's request shapes
do not yet carry the column fields, so ``list`` and ``bind`` refuse
``UNAVAILABLE`` naming the missing field until the re-pin. ``unbind`` is
served by the pinned ``DropBinding`` as it stands.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field, ValidationError

from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.ops.pin_guards import guard_field
from arbora.api.registry import Confirm, OpSpec, Verb

READ_SCOPE = "memory:read"
WRITE_SCOPE = "memory:write"
METHOD = "SemanticIndex"

#: The engine replays each write by the idempotency key carried in the op.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "semantic.bindings.bind": "medulla:SemanticIndex.AdmitBinding",
        "semantic.bindings.unbind": "medulla:SemanticIndex.DropBinding",
    }
)

_ID = Field(min_length=1, max_length=256)
_KEY = Field(min_length=1, max_length=256)


class BindingsListParams(Params):
    table_id: str = _ID
    cursor: str | None = Field(default=None, min_length=1, max_length=512)
    limit: int = Field(default=50, ge=1, le=200)


class BindingsBindParams(Params):
    table_id: str = _ID
    column_id: str = _ID
    model_id: str = _ID
    idempotency_key: str = _KEY


class BindingsUnbindParams(Params):
    binding_id: str = _ID
    expected_generation: int = Field(ge=0)
    idempotency_key: str = _KEY


class BindingView(Params):
    """One binding exactly as the engine reads it; no field is defaulted."""

    binding_id: str
    catalog_id: str
    schema_id: str
    table_id: str
    column_id: str
    model_id: str
    dimension: int = Field(gt=0)
    metric: str
    state: str
    generation: int = Field(ge=0)
    indexed_rows: int = Field(ge=0)
    index_bytes: int = Field(ge=0)
    freshness_ms: int = Field(ge=0)
    schema_revision: int = Field(ge=0)


class BindingsPage(Params):
    bindings: list[BindingView]
    next_cursor: str | None


class BindingsResult(Params):
    value: dict[str, Any]


def _tenant(context: Any) -> str:
    return str(context.caller.tenant)


async def _op(
    context: Any, name: str, body: dict[str, Any], *, idempotent: bool = False
) -> Any:
    op = {"op": name, "tenant_id": _tenant(context), **body}
    return await engine_send(context, METHOD, {"op": op}, idempotent=idempotent)


def _view(binding: Any, live: Any) -> dict[str, Any]:
    """The engine binding joined with its live generation, shape-checked."""
    if not isinstance(binding, Mapping) or not isinstance(live, Mapping):
        raise unavailable("engine binding malformed")
    try:
        return BindingView.model_validate({**binding, **live}).model_dump(mode="json")
    except ValidationError:
        raise unavailable("engine binding malformed") from None


async def _read_back(context: Any, binding_id: str) -> dict[str, Any]:
    binding = await _op(context, "binding", {"binding_id": binding_id})
    live = await _op(context, "live_generation", {"binding_id": binding_id})
    return _view(binding, live)


async def handle_bindings_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The bindings of one table, a page at a time, each with its live generation."""
    # PIN-LAG (MEDULLA-FEDERATED-QUERY-R077.2): remove after the re-pin.
    guard_field("SemanticIndexOpListBindings", "table_id")
    body: dict[str, Any] = {"table_id": params["table_id"], "limit": params["limit"]}
    if params.get("cursor") is not None:
        body["cursor"] = params["cursor"]
    answer = await _op(context, "list_bindings", body)
    rows = answer.get("bindings") if isinstance(answer, Mapping) else None
    if not isinstance(rows, list):
        raise unavailable("engine bindings malformed")
    views = []
    for row in rows:
        binding_id = row.get("binding_id") if isinstance(row, Mapping) else None
        if not isinstance(binding_id, str):
            raise unavailable("engine binding malformed")
        live = await _op(context, "live_generation", {"binding_id": binding_id})
        views.append(_view(row, live))
    cursor = answer.get("next_cursor")
    if cursor is not None and not isinstance(cursor, str):
        raise unavailable("engine bindings malformed")
    return {"value": {"bindings": views, "next_cursor": cursor}}


def binding_id_for(tenant: str, params: Mapping[str, Any]) -> str:
    """The stable id of one column's binding for one model: a repeat names the same binding."""
    seed = "\0".join(
        (tenant, params["table_id"], params["column_id"], params["model_id"])
    )
    return "binding-" + hashlib.sha256(seed.encode()).hexdigest()[:32]


async def handle_bindings_bind(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Admit one column binding; the engine refuses an unknown or non-embeddable column."""
    # PIN-LAG (MEDULLA-FEDERATED-QUERY-R077.2): remove after the re-pin.
    guard_field("SemanticBindingDraft", "model_id")
    binding_id = binding_id_for(_tenant(context), params)
    draft = {
        "source_selector": {
            "kind": "sql_column_ref",
            "table_id": params["table_id"],
            "column_id": params["column_id"],
        },
        "model_id": params["model_id"],
    }
    await _op(
        context,
        "admit_binding",
        {
            "binding_id": binding_id,
            "draft": draft,
            "idempotency_key": params["idempotency_key"],
        },
        idempotent=True,
    )
    return {"value": await _read_back(context, binding_id)}


async def handle_bindings_unbind(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Drop one binding at the generation the caller saw; the read-back shows the result."""
    binding_id = params["binding_id"]
    await _op(
        context,
        "drop_binding",
        {
            "binding_id": binding_id,
            "expected_generation": params["expected_generation"],
            "idempotency_key": params["idempotency_key"],
        },
        idempotent=True,
    )
    return {"value": await _read_back(context, binding_id)}


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.semantic_bindings"
    return (
        build_read_op(
            op_id="semantic.bindings.list",
            summary="List the vector bindings of a table's columns",
            examples=("which columns of this table are vector indexed",),
            params=BindingsListParams,
            result=BindingsResult,
            handler=f"{module}.handle_bindings_list",
            scope=READ_SCOPE,
        ),
        build_write_op(
            verb=Verb.ACT,
            op_id="semantic.bindings.bind",
            summary="Bind one column to an embedding model for semantic search",
            examples=("index this column for semantic search",),
            params=BindingsBindParams,
            result=BindingsResult,
            handler=f"{module}.handle_bindings_bind",
            scope=WRITE_SCOPE,
            confirm=Confirm.PLAN,
        ),
        build_write_op(
            verb=Verb.ACT,
            op_id="semantic.bindings.unbind",
            summary="Drop one column vector binding",
            examples=("stop indexing this column",),
            params=BindingsUnbindParams,
            result=BindingsResult,
            handler=f"{module}.handle_bindings_unbind",
            scope=WRITE_SCOPE,
            confirm=Confirm.PLAN,
        ),
    )


specs = operations

__all__ = [
    "BindingsBindParams",
    "BindingsListParams",
    "BindingsUnbindParams",
    "BindingView",
    "NATIVE_IDEMPOTENCY",
    "handle_bindings_bind",
    "handle_bindings_list",
    "handle_bindings_unbind",
    "operations",
    "specs",
]
