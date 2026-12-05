"""Service endpoint check and transition over the host inventory (ARBORA-DEPLOY-R604.4).

``inventory.endpoints.check`` reads the endpoint entries and the routing rule
violations; with a host, service and event it also previews the transition.
``inventory.endpoints.transition`` applies one event through the plan gate: apply
re-reads the file, refuses a changed digest, and writes only ``state`` and
``state_since``. No reply carries an endpoint value.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import Field, model_validator

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import Confirm, OpSpec
from arbora.core.service_endpoints import (
    EndpointEntry,
    EndpointEvent,
    EndpointState,
    IllegalEndpointTransition,
    InventoryRefused,
    RoutingViolation,
    endpoint_entries,
    inventory_digest,
    load_inventory,
    read_inventory_bytes,
    replace_atomically,
    routing_violations,
    today,
    transition,
    write_endpoint_state,
)
from arbora.inventory.describe import (
    MACHINE_PATTERN,
    MachineFacts,
    facts_from_rows,
    machine_query,
    render_machine_markdown,
    term_value,
)


class EndpointCheckParams(Params):
    """With all three of host, service and event, the reply previews that transition."""

    host: str | None = Field(default=None, min_length=1, max_length=256)
    service: str | None = Field(default=None, min_length=1, max_length=256)
    event: EndpointEvent | None = None

    @model_validator(mode="after")
    def _all_or_none(self) -> EndpointCheckParams:
        given = (self.host, self.service, self.event)
        if any(v is not None for v in given) and any(v is None for v in given):
            raise ValueError("give host, service and event together, or none")
        return self


class EndpointCheckResult(Params):
    entries: list[dict[str, Any]]
    violations: list[dict[str, str]]
    inventory_digest: str
    preview: dict[str, Any] | None = None


class EndpointTransitionParams(Params):
    host: str = Field(min_length=1, max_length=256)
    service: str = Field(min_length=1, max_length=256)
    event: EndpointEvent
    inventory_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class EndpointTransitionResult(Params):
    host: str
    service: str
    state: str
    previous_state: str
    state_since: str
    inventory_digest: str


def _inventory_path(context: Any) -> str | None:
    bound = context.services.get("inventory_path")
    if bound:
        return str(bound)
    from arbora.core.settings import ArboraConfig

    return ArboraConfig().infra_inventory_path


def _refused(error: InventoryRefused) -> OperationRefused:
    return OperationRefused(error.code, error.details)


def _row(entry: EndpointEntry) -> dict[str, Any]:
    return {
        "host": entry.host,
        "service": entry.service,
        "kind": entry.kind,
        "state": entry.state,
        "state_since": entry.state_since,
        "role": entry.role or None,
        "endpoint_set": bool(entry.endpoint),
    }


def _violation_rows(items: list[RoutingViolation]) -> list[dict[str, str]]:
    return [{"host": v.host, "service": v.service, "code": v.code} for v in items]


def _find(entries: list[EndpointEntry], host: str, service: str) -> EndpointEntry:
    for entry in entries:
        if entry.host == host and entry.service == service:
            return entry
    raise OperationRefused("ENDPOINT_NOT_FOUND", {"host": host, "service": service})


def _next_state(entry: EndpointEntry, event: EndpointEvent) -> EndpointState:
    try:
        return transition(EndpointState(entry.state), event)
    except ValueError as exc:
        raise OperationRefused("STATE_UNKNOWN", {"state": entry.state}) from exc
    except IllegalEndpointTransition as exc:
        raise OperationRefused(
            exc.code,
            {
                "machine": exc.machine,
                "from_state": exc.from_state.value,
                "event": exc.event.value,
                "allowed": list(exc.allowed),
            },
        ) from exc


def _after(
    raw: bytes, host: str, service: str, state: EndpointState
) -> tuple[bytes, list[RoutingViolation]]:
    """The bytes with the new state, and the violations those bytes carry."""
    changed = write_endpoint_state(raw, host, service, state, today())
    return changed, routing_violations(load_inventory(changed))


def _read(context: Any) -> tuple[str, bytes]:
    path = _inventory_path(context)
    try:
        return str(path), read_inventory_bytes(path)
    except InventoryRefused as error:
        raise _refused(error) from error


async def handle_endpoint_check(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the endpoint entries and violations; preview one transition when named."""
    model = EndpointCheckParams.model_validate(dict(params))
    _path, raw = _read(context)
    inventory = load_inventory(raw)
    entries = endpoint_entries(inventory)
    reply: dict[str, Any] = {
        "entries": [_row(e) for e in entries],
        "violations": _violation_rows(routing_violations(inventory)),
        "inventory_digest": inventory_digest(raw),
        "preview": None,
    }
    if model.event is not None:
        assert model.host is not None and model.service is not None
        entry = _find(entries, model.host, model.service)
        target = _next_state(entry, model.event)
        try:
            _bytes, after = _after(raw, model.host, model.service, target)
        except InventoryRefused as error:
            raise _refused(error) from error
        reply["preview"] = {
            "current_state": entry.state,
            "next_state": target.value,
            "violations": _violation_rows(after),
            "inventory_digest": reply["inventory_digest"],
        }
    return reply


async def handle_endpoint_transition(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Apply one event: re-read, refuse a changed file, refuse a broken rule, write."""
    from arbora.api.domain.deployment.assembly import require_confirmed_plan

    require_confirmed_plan(op)
    model = EndpointTransitionParams.model_validate(dict(params))
    path, raw = _read(context)
    if inventory_digest(raw) != model.inventory_digest:
        raise OperationRefused("INVENTORY_STALE", {"reason": "the inventory changed"})
    entries = endpoint_entries(load_inventory(raw))
    entry = _find(entries, model.host, model.service)
    target = _next_state(entry, model.event)
    try:
        changed, after = _after(raw, model.host, model.service, target)
    except InventoryRefused as error:
        raise _refused(error) from error
    before = routing_violations(load_inventory(raw))
    broken = [v for v in after if v not in before]
    if broken:
        raise OperationRefused(
            "ROUTING_RULE_BROKEN", {"violations": _violation_rows(broken)}
        )
    replace_atomically(Path(path), changed)
    return {
        "host": model.host,
        "service": model.service,
        "state": target.value,
        "previous_state": entry.state,
        "state_since": today(),
        "inventory_digest": inventory_digest(changed),
    }


class InventoryDescribeParams(Params):
    machine: str = Field(
        min_length=1, max_length=128, pattern=f"^(?:{MACHINE_PATTERN})$"
    )


class InventoryDescribeResult(Params):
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


def _rows_of(answer: Any) -> list[Any]:
    """The ``?s ?p ?o`` rows of a ``Sparql`` answer, or the refusal for a bad one."""
    rows = answer.get("rows") if isinstance(answer, Mapping) else None
    if not isinstance(rows, list) or not all(
        isinstance(row, (list, tuple)) and len(row) == 3 for row in rows
    ):
        raise unavailable("engine result malformed")
    if not rows:
        raise OperationRefused("MACHINE_NOT_FOUND", {})
    return rows


def _machine_facts(rows: list[Any]) -> MachineFacts:
    triples = [
        (str(term_value(s)), str(term_value(p)), term_value(o)) for s, p, o in rows
    ]
    try:
        return facts_from_rows(triples)
    except ValueError:
        raise OperationRefused("MACHINE_NOT_FOUND", {}) from None


async def handle_inventory_describe(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Describe one machine from graph facts with one fixed read; nothing is written."""
    machine = params["machine"]
    if not isinstance(machine, str) or not re.fullmatch(MACHINE_PATTERN, machine):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "machine"})
    answer = await engine_send(context, "Sparql", {"query": machine_query(machine)})
    rows = _rows_of(answer)
    facts = _machine_facts(rows)
    return {
        "machine_iri": facts.iri,
        "name": str(facts.machine.get("machineName", "")),
        "markdown": render_machine_markdown(facts),
        "facts_digest": _facts_digest([list(row) for row in rows]),
    }


def operations() -> tuple[OpSpec, ...]:
    h = "arbora.api.ops.inventory.handle_"
    return (
        build_read_op(
            op_id="inventory.describe",
            summary="Describe one machine from the facts in the graph",
            examples=("describe the machine alpha",),
            params=InventoryDescribeParams,
            result=InventoryDescribeResult,
            handler=h + "inventory_describe",
            scope="sparql:read",
        ),
        build_read_op(
            op_id="inventory.endpoints.check",
            summary="Check the service endpoints of the host inventory against the routing rules",
            examples=("check the inventory endpoints",),
            params=EndpointCheckParams,
            result=EndpointCheckResult,
            handler=h + "endpoint_check",
            scope="ops:read",
        ),
        build_write_op(
            op_id="inventory.endpoints.transition",
            summary="Move one service endpoint of the host inventory along its lifecycle",
            examples=("drain the old embedder endpoint",),
            params=EndpointTransitionParams,
            result=EndpointTransitionResult,
            handler=h + "endpoint_transition",
            scope="fleet:control",
            confirm=Confirm.PLAN,
        ),
    )


specs = operations

__all__ = [
    "EndpointCheckParams",
    "InventoryDescribeParams",
    "InventoryDescribeResult",
    "handle_inventory_describe",
    "EndpointTransitionParams",
    "handle_endpoint_check",
    "handle_endpoint_transition",
    "operations",
    "specs",
]
