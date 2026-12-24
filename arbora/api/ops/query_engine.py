"""Engine-method operations for SPARQL, SQL, ontology and federation.

ARBORA-OPS-R018.1 / R019.1: Medulla owns every fact, schema and query
language, so these operations are thin curated names over the engine's
run-time method catalog. Each binds one wire method through the registry's
engine-method passthrough and takes its scope and effect from that method;
Arbora keeps no local ontology store and builds no SQL strings.

``query.sql`` is the one that is not a plain passthrough: the engine packs each
row as MessagePack bytes, which no client reads, so its handler unpacks them, and the
engine's method also changes data, so the handler sends only a text that reads.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from typing import Any

import msgpack
from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.engine_calls import decode, engine_send, unavailable
from arbora.api.ops.sql_read_only import change_in
from arbora.api.registry import (
    AuditClass,
    Effect,
    EgMethod,
    Idempotency,
    OpSpec,
    PrincipalRule,
    Surface,
    Verb,
    eg_method_ref,
)


class SqlParams(Params):
    query: str = Field(min_length=1)


class SqlRows(Params):
    """The rows of one statement; the cells of a row follow ``columns``."""

    columns: list[str]
    rows: list[list[Any]]
    warnings: list[Any] = Field(default_factory=list)


#: Beyond this a JSON number loses digits in a browser, so the cell is its decimal text.
_EXACT_INTEGER = 2**53 - 1


def _cell(value: Any) -> Any:
    """One cell as readable JSON: bytes as base64, a moment as ISO 8601 text."""
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, (msgpack.Timestamp, msgpack.ExtType)):
        return _moment(value)
    if type(value) is int and abs(value) > _EXACT_INTEGER:
        return str(value)
    if isinstance(value, list):
        return [_cell(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _cell(item) for key, item in value.items()}
    return value


def _moment(value: Any) -> str:
    if isinstance(value, msgpack.Timestamp):
        return value.to_datetime().isoformat()
    raise ValueError("a cell of an unknown type")


def _cells(row: Any, width: int) -> list[Any]:
    """The cells of one packed row; a row that is not one is a fault, never empty."""
    cells = decode(bytes(row))
    if not isinstance(cells, list) or len(cells) != width:
        raise ValueError("a row does not match its columns")
    return [_cell(cell) for cell in cells]


def _require_read(text: str) -> None:
    """Refuse a text that is not certainly one read, before the engine sees it."""
    if (reason := change_in(text)) is not None:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "query", "reason": reason})


async def handle_query_sql(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Run one reading statement as the caller and unpack the rows the engine packed."""
    _require_read(params["query"])
    answer = await engine_send(context, "Sql", {"query": params["query"]})
    try:
        columns, packed = answer["columns"], answer["rows"]
        rows = [_cells(row, len(columns)) for row in packed]
    except (KeyError, TypeError, ValueError, msgpack.UnpackException):
        raise unavailable("engine result malformed") from None
    return {
        "columns": columns,
        "rows": rows,
        "warnings": answer.get("warnings") or [],
    }


def _read(op_id: str, method: str, scope: str, summary: str, example: str) -> OpSpec:
    return OpSpec(
        id=op_id,
        verb=Verb.ASK,
        summary=summary,
        examples=(example,),
        params=eg_method_ref(method, "request"),
        result=eg_method_ref(method, "result"),
        binding=EgMethod(service=method, op=method),
        scopes=frozenset({scope}),
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _read(
            "query.sparql",
            "Sparql",
            "sparql:read",
            "Evaluate a SPARQL SELECT over the caller's graph",
            "run a SPARQL query",
        ),
        build_read_op(
            op_id="query.sql",
            summary="Run a SQL read over the caller's graph",
            examples=("run a SQL query",),
            params=SqlParams,
            result=SqlRows,
            handler="arbora.api.ops.query_engine.handle_query_sql",
            scope="query:sql",
        ),
        _read(
            "ontology.inspect",
            "OntologyInspect",
            "validation:read",
            "Inspect ontology documents or the graph's composed schema",
            "inspect this ontology",
        ),
        _read(
            "ontology.schema.classes",
            "GraphSchemaClasses",
            "owl:read",
            "Page the classes and properties the graph's schema declares",
            "list the ontology classes",
        ),
        _read(
            "ontology.validate",
            "ShaclValidate",
            "validation:read",
            "Validate graph data against SHACL shapes",
            "validate the graph against its shapes",
        ),
        _read(
            "federation.sources.columns",
            "QueryForeignColumns",
            "federation:read",
            "Read the columns of a registered foreign source",
            "show the columns of this federated source",
        ),
        OpSpec(
            id="federation.sources.register",
            verb=Verb.MANAGE,
            summary="Register a foreign source with the engine; a graph database is reached through its connector",
            examples=("register a federated source",),
            params=eg_method_ref("RegisterForeignSource", "request"),
            result=eg_method_ref("RegisterForeignSource", "result"),
            binding=EgMethod(
                service="RegisterForeignSource", op="RegisterForeignSource"
            ),
            scopes=frozenset({"federation:admin"}),
            effect=Effect.ADMIN,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
            principals=PrincipalRule.HUMAN_UNDELEGATED,
            surfaces=frozenset(
                {Surface.MCP, Surface.HTTP, Surface.A2A, Surface.CONSOLE}
            ),
        ),
    )


specs = operations
