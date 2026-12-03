"""Served inventory operations (ARBORA-OPS-R959).

``inventory.describe`` reads one machine back from the tenant graph with one
fixed ``Sparql`` request and renders it as Markdown. It writes nothing.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import OpSpec
from arbora.inventory.describe import (
    MACHINE_PATTERN,
    facts_from_rows,
    machine_query,
    render_machine_markdown,
    term_value,
)


class InventoryDescribeParams(_common.Params):
    machine: str = Field(
        min_length=1, max_length=128, pattern=f"^(?:{MACHINE_PATTERN})$"
    )


class InventoryDescribeResult(_common.Params):
    machine_iri: str
    name: str
    markdown: str
    facts_digest: str


def _facts_digest(rows: list[list[Any]]) -> str:
    """``sha256:`` over the canonical JSON of the rows read."""
    canonical = json.dumps(
        rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


async def handle_inventory_describe(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Describe one machine from graph facts; nothing is written."""
    machine = params["machine"]
    if not isinstance(machine, str) or not re.fullmatch(MACHINE_PATTERN, machine):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "machine"})
    answer = await engine_send(context, "Sparql", {"query": machine_query(machine)})
    rows = answer.get("rows") if isinstance(answer, Mapping) else None
    if not isinstance(rows, list) or not all(
        isinstance(row, (list, tuple)) and len(row) == 3 for row in rows
    ):
        raise unavailable("engine result malformed")
    if not rows:
        raise OperationRefused("MACHINE_NOT_FOUND", {})
    triples = [
        (str(term_value(s)), str(term_value(p)), term_value(o)) for s, p, o in rows
    ]
    try:
        facts = facts_from_rows(triples)
    except ValueError:
        raise OperationRefused("MACHINE_NOT_FOUND", {}) from None
    return {
        "machine_iri": facts.iri,
        "name": str(facts.machine.get("machineName", "")),
        "markdown": render_machine_markdown(facts),
        "facts_digest": _facts_digest([list(row) for row in rows]),
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        _common.build_read_op(
            op_id="inventory.describe",
            summary="Describe one machine from the facts in the graph",
            examples=("describe the machine alpha",),
            params=InventoryDescribeParams,
            result=InventoryDescribeResult,
            handler="arbora.api.ops.inventory.handle_inventory_describe",
            scope="sparql:read",
        ),
    )


specs = operations

__all__ = [
    "InventoryDescribeParams",
    "InventoryDescribeResult",
    "handle_inventory_describe",
    "operations",
    "specs",
]
