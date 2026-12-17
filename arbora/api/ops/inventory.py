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
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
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
    CORE_NAMESPACE,
    MACHINE_IRI_PATTERN,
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
    #: Whether the enabled host reached the machine graph (ARBORA-OPS-R959.14).
    machine_ingest: dict[str, Any] | None = None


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
    result = {
        "host": model.host,
        "service": model.service,
        "state": target.value,
        "previous_state": entry.state,
        "state_since": today(),
        "inventory_digest": inventory_digest(changed),
    }
    return await _with_enablement(context, result, target, changed)


async def _with_enablement(
    context: Any, result: dict[str, Any], target: EndpointState, changed: bytes
) -> dict[str, Any]:
    """Land the host in the machine graph when the move enabled it (R959.14)."""
    if target is not EndpointState.SERVING:
        return result
    ingest = await _ingest_enabled_host(context, changed.decode(), result["host"])
    return {**result, "machine_ingest": ingest}


async def _ingest_enabled_host(
    context: Any, hosts_yaml: str, host: str
) -> dict[str, Any]:
    """Land an enabled host in the machine graph, as the operator who enabled it.

    The trigger is the operator's own verified transition, never connector
    onboarding. The ingest runs through the caller's own context, so the graph
    write is theirs. A refusal never undoes the inventory record: it is returned as a
    named gap, and the host stays enabled.
    """
    try:
        built = await _build(
            context,
            {
                "hosts_yaml": hosts_yaml,
                "probes": ("system", "management", "orchestrator"),
                "allow_unreachable": True,
                "deadline_s": 60,
            },
        )
    except (OperationRefused, BuildRefused) as refused:
        return {
            "status": "gap",
            "host": host,
            "code": refused.code,
            "details": dict(refused.details),
        }
    named = [m for m in built["machines"] if m.get("name") == host]
    if not named:
        return {"status": "gap", "host": host, "code": "NO_MACHINE_IDENTITY"}
    return {"status": "ingested", "host": host, "machine": named[0]}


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
        context.client,
        context.services.get("fleet_declarations"),
        str(context.caller.tenant),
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
        # The snapshot crosses two surfaces (HTTP and MCP); the wire shape is
        # the bundle's own canonical dump, plain JSON all the way down.
        "snapshot": bundle.dump(),
    }


#: A repeat of the same build reconciles the same ids, so the engine ingest owns replay.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"inventory.build": "medulla:SourceIngest"}
)


# -------------------------------------------------------- inventory.machines.list

#: The one fixed read: a page of canonical machines by IRI, each machine's own
#: triples, its parts and its observation records. ``{cursor}`` pages after a
#: validated IRI; ``{limit}`` is a validated integer, never a spliced string.
MACHINES_QUERY = (
    f"PREFIX core: <{CORE_NAMESPACE}>\n"
    "SELECT ?m ?s ?p ?o WHERE {{\n"
    "  {{ SELECT ?m WHERE {{ ?m a core:Machine . ?m core:identityTier ?tier . {cursor}"
    "ORDER BY ?m LIMIT {limit} }} }}\n"
    "  {{ {{ BIND(?m AS ?s) ?s ?p ?o }}\n"
    "    UNION {{ ?m ?owns ?s . ?s ?p ?o .\n"
    "      VALUES ?owns {{ core:hasProcessor core:hasMemoryModule core:hasStorageDevice"
    " core:hasNetworkInterface core:hasNetworkBond core:hasAccelerator"
    " core:hasManagementController }} }}\n"
    "    UNION {{ ?s core:observesMachine ?m . ?s ?p ?o }} }}\n"
    "}}\n"
    "ORDER BY ?m"
)

#: The class of each owned part, as the result's part kind.
_PART_KIND: Mapping[str, str] = MappingProxyType(
    {
        "CentralProcessor": "processor",
        "MemoryModule": "memory",
        "StorageDevice": "storage",
        "NetworkInterface": "nic",
        "NetworkBond": "bond",
        "Accelerator": "accelerator",
        "ManagementController": "management",
    }
)

_OBSERVED_AT = "observedAt"


def _one_float(values: Sequence[Any]) -> float | None:
    """The one numeric value, or None when the record names none."""
    return None if not values else float(values[0])


def _many_ints(values: Sequence[Any]) -> list[int] | None:
    """Every value as an integer, or None when the record names none."""
    return [int(value) for value in values] if values else None


#: Each observation property, its result key and how its values cast.
_OBSERVATION_METRICS: Mapping[str, tuple[str, Callable[[Sequence[Any]], Any]]] = (
    MappingProxyType(
        {
            "diskUsedFraction": ("disk_used_fraction", _one_float),
            "fanRpm": ("fan_rpm", _many_ints),
            "temperatureC": ("temperature_c", _one_float),
            "load1m": ("load_1m", _one_float),
        }
    )
)


def machines_query(after: str | None, limit: int) -> str:
    """``MACHINES_QUERY`` for one page, after a validated machine IRI when given."""
    cursor = f"FILTER(?m > <{after}>) " if after else ""
    return MACHINES_QUERY.format(cursor=cursor, limit=limit)


class MachinesListParams(Params):
    """One page of machines by IRI; ``after`` is the last IRI of the previous page."""

    limit: int = Field(default=200, ge=1, le=500)
    after: str | None = None


class MachinePart(Params):
    kind: str
    model: str | None = None


class MachineObservations(Params):
    disk_used_fraction: float | None = None
    fan_rpm: list[int] | None = None
    temperature_c: float | None = None
    load_1m: float | None = None
    observed_at: str | None = None


class MachineCapacity(Params):
    cpu_cores: int | None = None
    memory_bytes: int | None = None
    accelerators: int | None = None


class MachineListRow(Params):
    id: str
    name: str
    lifecycle: str
    parts: list[MachinePart]
    observations: MachineObservations | None = None
    capacity: MachineCapacity
    site: str | None = None


class MachinesListResult(Params):
    machines: list[MachineListRow]
    next: str | None = None


def _property(term: Any) -> str:
    """The local name of a predicate or class IRI; any other value as text."""
    text = str(term)
    for separator in ("#", "/", ":"):
        if separator in text:
            text = text.rsplit(separator, 1)[1]
    return text


def _first(values: Sequence[Any] | None) -> Any:
    """The one value of a single-valued property, or None."""
    return values[0] if values else None


def _fold(
    rows: Sequence[Any],
) -> tuple[dict[str, dict[str, list[Any]]], dict[str, str], dict[str, set[str]]]:
    """Each subject's values and class, and the subjects each machine owns.

    A row's ``?m`` is the machine the row was reached from; any other
    subject is that machine's part or observation record, so one machine's
    parts and records never leak into another's row on the same page.
    """
    by_subject: dict[str, dict[str, list[Any]]] = defaultdict(lambda: defaultdict(list))
    types: dict[str, str] = {}
    owned: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        machine_id, subject, predicate, obj = (term_value(term) for term in row)
        subject, machine_id = str(subject), str(machine_id)
        if subject != machine_id:
            owned[machine_id].add(subject)
        name = _property(predicate)
        if name == "type":
            types[subject] = _property(obj)
        else:
            by_subject[subject][name].append(obj)
    return by_subject, types, owned


def _model_of(
    subject: str, by_subject: Mapping[str, Mapping[str, list[Any]]]
) -> str | None:
    """A part's model, or None when its record names none."""
    model = _first(by_subject.get(subject, {}).get("model"))
    return None if model is None else str(model)


def _part_rows(
    machine_id: str,
    by_subject: Mapping[str, Mapping[str, list[Any]]],
    types: Mapping[str, str],
    owned: Mapping[str, set[str]],
) -> list[dict[str, Any]]:
    """The machine's parts: the subjects it owns that are typed a part class."""
    parts: list[dict[str, Any]] = []
    for subject in sorted(owned.get(machine_id, ())):
        kind = _PART_KIND.get(types.get(subject, ""))
        if kind is None:
            continue
        parts.append({"kind": kind, "model": _model_of(subject, by_subject)})
    return sorted(parts, key=lambda part: (part["kind"], part["model"] or ""))


def _observed_by(
    by_subject: Mapping[str, Mapping[str, list[Any]]],
    machine_id: str,
    owned: Mapping[str, set[str]],
) -> dict[str, Mapping[str, list[Any]]]:
    """The machine's own observation records: subjects it owns that observe it."""
    return {
        subject: by_subject[subject]
        for subject in sorted(owned.get(machine_id, ()))
        if subject in by_subject and "observesMachine" in by_subject[subject]
    }


def _newest_time(observed: Mapping[str, Mapping[str, list[Any]]]) -> str:
    """The newest ``observedAt`` among the records; "" when none names one."""
    return max(
        (
            str(_first(properties.get(_OBSERVED_AT)) or "")
            for properties in observed.values()
        ),
        default="",
    )


def _metrics_at(
    observed: Mapping[str, Mapping[str, list[Any]]], newest: str
) -> dict[str, list[Any]]:
    """Every metric value the records at ``newest`` name."""
    metrics: dict[str, list[Any]] = defaultdict(list)
    for properties in observed.values():
        if str(_first(properties.get(_OBSERVED_AT)) or "") == newest:
            for name, values in properties.items():
                if name in _OBSERVATION_METRICS:
                    metrics[name].extend(values)
    return metrics


def _observation_rows(
    machine_id: str,
    by_subject: Mapping[str, Mapping[str, list[Any]]],
    owned: Mapping[str, set[str]],
) -> dict[str, Any] | None:
    """The newest observation: metrics merged from the records at the one time."""
    observed = _observed_by(by_subject, machine_id, owned)
    if not observed:
        return None
    newest = _newest_time(observed)
    metrics = _metrics_at(observed, newest)
    reply: dict[str, Any] = {key: None for key, _ in _OBSERVATION_METRICS.values()}
    reply["observed_at"] = newest
    for name, (key, cast) in _OBSERVATION_METRICS.items():
        if metrics.get(name):
            reply[key] = cast(metrics[name])
    return reply


def _int_or_none(value: Any) -> int | None:
    """A stored count as an integer, or None when the record holds no value."""
    return None if value is None or value == "" else int(value)


def _site(groups: Sequence[Any]) -> str | None:
    """The machine's site: the first group it names — the ontology names no site."""
    return min((str(group) for group in groups), default=None)


def _machine_row(
    machine_id: str,
    by_subject: Mapping[str, Mapping[str, list[Any]]],
    types: Mapping[str, str],
    owned: Mapping[str, set[str]],
) -> dict[str, Any]:
    """One machine's row: identity, lifecycle, parts, capacity, site, observations."""
    own = by_subject.get(machine_id, {})
    parts = _part_rows(machine_id, by_subject, types, owned)
    name = _first(own.get("machineName"))
    lifecycle = _first(own.get("machineLifecycleState"))
    return {
        "id": machine_id,
        "name": str(name or ""),
        "lifecycle": str(lifecycle or "commissioned"),
        "parts": parts,
        "observations": _observation_rows(machine_id, by_subject, owned),
        "capacity": {
            "cpu_cores": _int_or_none(_first(own.get("coreCount"))),
            "memory_bytes": _int_or_none(_first(own.get("memoryTotalBytes"))),
            "accelerators": sum(1 for part in parts if part["kind"] == "accelerator")
            or None,
        },
        "site": _site(own.get("machineGroup", [])),
    }


def _list_rows(answer: Any) -> list[Any]:
    """The ``?m ?s ?p ?o`` rows of a ``Sparql`` answer; an empty page stays empty."""
    rows = answer.get("rows") if isinstance(answer, Mapping) else None
    if not isinstance(rows, list) or not all(
        isinstance(row, (list, tuple)) and len(row) == 4 for row in rows
    ):
        raise unavailable("engine result malformed")
    return rows


async def handle_inventory_machines_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Page the canonical machines by IRI; nothing is written."""
    model = MachinesListParams.model_validate(dict(params))
    after = model.after
    if after is not None and not re.fullmatch(MACHINE_IRI_PATTERN, after):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "after"})
    answer = await engine_send(
        context, "Sparql", {"query": machines_query(after, model.limit)}
    )
    rows = _list_rows(answer)
    by_subject, types, owned = _fold(rows)
    machines = [
        _machine_row(machine_id, by_subject, types, owned)
        for machine_id in dict.fromkeys(str(term_value(row[0])) for row in rows)
    ]
    return {
        "machines": machines,
        "next": machines[-1]["id"] if len(machines) >= model.limit else None,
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
            op_id="inventory.machines.list",
            summary="Page the canonical machines with lifecycle, parts, capacity, site and newest observations",
            examples=("list the machines with their capacity",),
            params=MachinesListParams,
            result=MachinesListResult,
            handler=h + "inventory_machines_list",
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
    "MachinesListParams",
    "MachinesListResult",
    "NATIVE_IDEMPOTENCY",
    "handle_inventory_build",
    "handle_inventory_describe",
    "handle_inventory_machines_list",
    "EndpointTransitionParams",
    "handle_endpoint_check",
    "handle_endpoint_transition",
    "operations",
    "specs",
]
