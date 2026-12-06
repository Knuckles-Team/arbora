"""Service endpoint check and transition over the host inventory (ARBORA-DEPLOY-R604.4).

``inventory.endpoints.check`` reads the endpoint entries and the routing rule
violations; with a host, service and event it also previews the transition.
``inventory.endpoints.transition`` applies one event through the plan gate: apply
re-reads the file, refuses a changed digest, and writes only ``state`` and
``state_since``. No reply carries an endpoint value.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

import medulla.engine as machine
from pydantic import Field, model_validator

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    Idempotency,
    OpSpec,
    Verb,
)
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
from arbora.inventory.build import build_machines, normalized_hosts
from arbora.inventory.describe import (
    MACHINE_PATTERN,
    MachineFacts,
    facts_from_rows,
    machine_query,
    render_machine_markdown,
    term_value,
)
from arbora.inventory.ingest import InventoryIngestWriter
from arbora.inventory.observations import build_observations
from arbora.inventory.probes import collect_bundle
from arbora.inventory.refusal import InventoryRefused as BuildRefused
from arbora.inventory.snapshot import InventoryBundle, verify_bundle
from arbora.pin_lag.medulla import PinLagUnavailable, require_machine_functions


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


class InventoryBuildParams(Params):
    """One hosts file, the probe kinds to collect and the bound they run under."""

    hosts_yaml: str = Field(min_length=1, max_length=1_048_576)
    probes: tuple[Literal["system", "management", "orchestrator"], ...] = Field(
        default=("system", "management", "orchestrator"), min_length=1, max_length=3
    )
    allow_unreachable: bool = False
    deadline_s: int = Field(default=60, ge=1, le=600)
    replay: InventoryBundle | None = None

    @model_validator(mode="after")
    def _unique_probes(self) -> InventoryBuildParams:
        if len(set(self.probes)) != len(self.probes):
            raise ValueError("probes must be unique")
        return self


class InventoryBuildResult(Params):
    mode: Literal["live", "replay"]
    records_digest: str
    entities: int
    relationships: int
    machines: list[dict[str, Any]]
    written: dict[str, int]
    snapshot: InventoryBundle


def _now() -> str:
    """The bundle clock: RFC 3339 UTC with milliseconds."""
    moment = _dt.datetime.now(_dt.UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _clock() -> float:
    """The operation clock: the running loop's monotonic time (tests replace it)."""
    return asyncio.get_running_loop().time()


async def _collect(
    context: Any,
    hosts: list[dict[str, Any]],
    params: Mapping[str, Any],
    hosts_digest: str,
) -> InventoryBundle:
    """The live bundle: the stored states, then one deadline-bounded collection."""
    fleet = _common.FleetCaller(context)
    prior = await _prior_states(context)
    deadline = _clock() + params["deadline_s"]
    remaining = deadline - _clock()
    if remaining <= 0:
        raise OperationRefused("TIMEOUT", {"deadline_s": params["deadline_s"]})
    try:
        return await asyncio.wait_for(
            collect_bundle(
                fleet,
                hosts,
                params["probes"],
                params["allow_unreachable"],
                prior,
                _now,
                hosts_digest,
            ),
            timeout=remaining,
        )
    except TimeoutError:
        raise OperationRefused(
            "TIMEOUT", {"deadline_s": params["deadline_s"]}
        ) from None


async def _prior_states(context: Any) -> dict[str, str]:
    """The stored lifecycle state of each machine, by host name, from the tenant graph."""
    query = (
        "SELECT ?n ?s WHERE { ?m a <https://knuckles-team.github.io/ontology/core#Machine> ; "
        "<https://knuckles-team.github.io/ontology/core#machineName> ?n ; "
        "<https://knuckles-team.github.io/ontology/core#machineLifecycleState> ?s }"
    )
    try:
        answer = await engine_send(context, "Sparql", {"query": query})
    except OperationRefused as refused:
        if refused.code == "UNAVAILABLE":
            return {}
        raise
    rows = answer.get("rows") if isinstance(answer, Mapping) else None
    return {
        str(term_value(row[0])): str(term_value(row[1]))
        for row in rows or ()
        if isinstance(row, (list, tuple)) and len(row) == 2
    }


async def handle_inventory_build(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Build the machine records of a hosts file; an inventory refusal is a served refusal."""
    try:
        return await _build(context, params)
    except BuildRefused as refused:
        raise OperationRefused(refused.code, refused.details) from refused


async def _build(context: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """Build the machine records of a hosts file and reconcile them into the tenant graph."""
    try:
        require_machine_functions()
    except PinLagUnavailable as missing:
        raise OperationRefused("UNAVAILABLE", {"missing": missing.missing}) from missing
    yaml = params["hosts_yaml"]
    hosts = normalized_hosts(yaml)
    try:
        hosts_digest = str(machine.machine_hosts_digest(yaml))
    except ValueError as refused:
        raise OperationRefused(
            "HOSTS_FILE_INVALID", {"reason": str(refused)}
        ) from refused
    replay = params.get("replay")
    if replay is not None:
        bundle = (
            replay
            if isinstance(replay, InventoryBundle)
            else InventoryBundle.model_validate(replay)
        )
        verify_bundle(bundle, hosts_digest)
        mode = "replay"
    else:
        bundle = await _collect(context, hosts, params, hosts_digest)
        mode = "live"
    records, built = build_machines(str(context.caller.tenant), yaml, bundle)
    writer = context.services.get("inventory_ingest") or InventoryIngestWriter(
        context.client, context.services.get("fleet_declarations")
    )
    written = await writer.write(records)
    observed = await writer.write_observations(
        build_observations([(m.name, m.iri) for m in built], bundle)
    )
    written = {**written, "observations": observed["affected"]}
    return {
        "mode": mode,
        "records_digest": records.digest(),
        "entities": len(records.entities),
        "relationships": len(records.relationships),
        "machines": [m.summary() for m in built],
        "written": written,
        "snapshot": bundle,
    }


#: A repeat of the same build reconciles the same ids, so the engine ingest owns replay.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"inventory.build": "medulla:SourceIngest"}
)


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
        OpSpec(
            id="inventory.build",
            verb=Verb.ACT,
            summary="Build machine records from a hosts file and fleet probes, and write them",
            examples=("build the machine inventory from this hosts file",),
            params=InventoryBuildParams,
            result=InventoryBuildResult,
            binding=Composite(
                handler="arbora.api.ops.inventory.handle_inventory_build"
            ),
            scopes=frozenset({"ingest:write", "mcp:delegate"}),
            effect=Effect.WRITE,
            idempotency=Idempotency.NATURAL,
            audit=AuditClass.EVENT,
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
    "InventoryBuildParams",
    "InventoryBuildResult",
    "InventoryDescribeParams",
    "InventoryDescribeResult",
    "NATIVE_IDEMPOTENCY",
    "handle_inventory_build",
    "handle_inventory_describe",
    "EndpointTransitionParams",
    "handle_endpoint_check",
    "handle_endpoint_transition",
    "operations",
    "specs",
]
