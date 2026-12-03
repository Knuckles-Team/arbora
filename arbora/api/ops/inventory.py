"""Served inventory operations (ARBORA-OPS-R959).

``inventory.describe`` reads one machine back from the tenant graph with one
fixed ``Sparql`` request and renders it as Markdown. It writes nothing.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import json
import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

import medulla.engine as machine
from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import (
    AuditClass,
    Composite,
    Effect,
    Idempotency,
    OpSpec,
    Verb,
)
from arbora.inventory.build import build_machines, normalized_hosts
from arbora.inventory.describe import (
    MACHINE_PATTERN,
    facts_from_rows,
    machine_query,
    render_machine_markdown,
    term_value,
)
from arbora.inventory.ingest import InventoryIngestWriter
from arbora.inventory.observations import build_observations
from arbora.inventory.probes import collect_bundle
from arbora.inventory.refusal import InventoryRefused
from arbora.inventory.snapshot import InventoryBundle, verify_bundle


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


class InventoryBuildParams(_common.Params):
    hosts_yaml: str = Field(min_length=1, max_length=1_048_576)
    probes: tuple[Literal["system", "management", "orchestrator"], ...] = Field(
        default=("system", "management", "orchestrator"), min_length=1, max_length=3
    )
    allow_unreachable: bool = False
    deadline_s: int = Field(default=60, ge=1, le=600)
    replay: InventoryBundle | None = None


class InventoryBuildResult(_common.Params):
    mode: Literal["live", "replay"]
    records_digest: str
    entities: int
    relationships: int
    machines: list[dict[str, Any]]
    written: dict[str, int]
    snapshot: InventoryBundle


def _now() -> str:
    moment = _dt.datetime.now(_dt.UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


async def handle_inventory_build(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Build the machine records of a hosts file; an inventory refusal is a served refusal."""
    try:
        return await _build(context, params)
    except InventoryRefused as refused:
        raise OperationRefused(refused.code, refused.details) from refused


async def _build(context: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """Build the machine records of a hosts file and reconcile them into the tenant graph."""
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
        fleet = _common.FleetCaller(context)
        prior = await _prior_states(context)
        try:
            async with asyncio.timeout(params["deadline_s"]):
                bundle = await collect_bundle(
                    fleet,
                    hosts,
                    params["probes"],
                    params["allow_unreachable"],
                    prior,
                    _now,
                    hosts_digest,
                )
        except TimeoutError:
            raise OperationRefused(
                "TIMEOUT", {"deadline_s": params["deadline_s"]}
            ) from None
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


#: A repeat of the same build reconciles the same ids, so the engine ingest owns replay.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"inventory.build": "medulla:SourceIngest"}
)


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
    )


specs = operations

__all__ = [
    "InventoryBuildParams",
    "InventoryBuildResult",
    "InventoryDescribeParams",
    "InventoryDescribeResult",
    "NATIVE_IDEMPOTENCY",
    "handle_inventory_build",
    "handle_inventory_describe",
    "operations",
    "specs",
]
