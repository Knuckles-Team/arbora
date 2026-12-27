"""Governed direct fleet call; dynamic effect comes from gateway_ops.

ARBORA-FLEET-R015/R018: the registry-facing fleet operation family. These
operations declare typed, scoped access to the dynamic fleet catalog (the
four resident tools: ``fleet.catalog.search``/``fleet.catalog.list`` project
``find_tools``'s browse and query modes, ``fleet.tools.load``/
``fleet.tools.unload`` are ``load_tools``/``unload_tools``, and
``fleet.status`` is ``multiplexer_status``) plus ``fleet.call`` — a direct,
governed child call whose effect classification is derived from the target
item's own annotations rather than from caller-supplied arguments (see
:mod:`arbora.fleet.gateway_ops`).

Fleet supervision (``fleet.health``/``fleet.topology``/``fleet.pause``/
``fleet.kill``) is a separate concern that projects the existing HTTP-only
``arbora.gateway.fleet`` surface and is intentionally not declared here
yet: that surface is Starlette-request-shaped on this repository's current
``main`` and has no caller-parametrized read functions for these operations
to call through without changing files outside this lane's fleet-catalog
scope.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.access.approval_decision import ApprovalRefusal
from arbora.api.domain.finance.order_outlet import guard_child_call
from arbora.api.domain.fleet.approval_meta import checked_approval_ref
from arbora.api.domain.fleet.approval_proof_models import ProofRefused
from arbora.api.domain.fleet.approval_scope import approval_scope
from arbora.api.domain.fleet.catalog_reader import ReplicaState
from arbora.api.domain.fleet.service_child import ServiceChildOutcomeUnknown
from arbora.api.ops.fleet_names import with_declared_names
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    HttpShape,
    OpSpec,
    PrincipalRule,
    Surface,
    Verb,
)
from arbora.core.call_texts import beside_the_loop
from arbora.core.fleet_errors import FleetServerNotFound


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FleetCatalogParams(_Params):
    query: str = Field(default="", max_length=4_096)
    kinds: tuple[str, ...] = ()
    servers: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    browse: bool = False
    #: ``fleet.catalog.list`` only: page the fleet census by server name
    #: instead of items (ARBORA-FLEET-R040.3).
    summary: bool = False
    cursor: str | None = Field(default=None, max_length=1_024)
    limit: int = Field(default=50, ge=1, le=100)
    context_budget_tokens: int | None = Field(default=None, ge=256, le=1_000_000)
    #: ``fleet.catalog.search`` only: the job whose tools the engine selects
    #: (ARBORA-FLEET-R037.3).
    job_text: str | None = Field(default=None, min_length=1, max_length=4_096)
    required_capabilities: tuple[str, ...] = ()


#: The registry write is a create or a compare-and-set on the engine record, replayed by
#: the record's revision; a repeated call finds the revision moved and refuses ``CONFLICT``.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        f"fleet.server.{action}": "medulla:CompareAndSetNodeFields"
        for action in (
            "register",
            "update",
            "disable",
            "enable",
            "remove",
            "admit",
            "approve_endpoint",
        )
    }
)


class FleetServerAuth(_Params):
    """The upstream auth an operator declares for one server: none, a header secret reference or OAuth."""

    kind: str = Field(default="none", pattern="^(none|header|oauth)$")
    header: str | None = Field(default=None, max_length=128)
    secret_ref: str | None = Field(default=None, max_length=512)
    oauth_provider: dict[str, Any] | None = None


class FleetServerRegisterParams(_Params):
    """``fleet.server.register``: add one server to a running arbora (ARBORA-FLEET-R101.10).

    arbora's login is sent only to addresses that the deployment declares
    (ARBORA-FLEET-R101.21). The scope ``fleet:control`` equals administrator rights: a
    registered command runs with the rights of arbora's own process.
    """

    name: str = Field(min_length=1, max_length=128)
    transport: str = Field(
        default="streamable-http", pattern="^(streamable-http|sse|stdio)$"
    )
    url: str = Field(default="", max_length=8_192)
    command: str = Field(default="", max_length=4_096)
    args: tuple[str, ...] = Field(default=(), max_length=128)
    env: dict[str, str] = Field(default_factory=dict, max_length=64)
    auth: FleetServerAuth = Field(default_factory=FleetServerAuth)
    allowed_private_hosts: tuple[str, ...] = Field(default=(), max_length=16)
    kind: str = Field(default="pending", pattern="^(connector|pending)$")


class FleetServerUpdateParams(_Params):
    """``fleet.server.update``: change one registration; only the named fields change."""

    name: str = Field(min_length=1, max_length=128)
    transport: str | None = Field(default=None, pattern="^(streamable-http|sse|stdio)$")
    url: str | None = Field(default=None, max_length=8_192)
    command: str | None = Field(default=None, max_length=4_096)
    args: tuple[str, ...] | None = Field(default=None, max_length=128)
    env: dict[str, str] | None = Field(default=None, max_length=64)
    auth: FleetServerAuth | None = None
    allowed_private_hosts: tuple[str, ...] | None = Field(default=None, max_length=16)


class FleetServerNameParams(_Params):
    """``fleet.server.disable``, ``.enable``, ``.remove`` and ``.release_hold``: one server by name."""

    name: str = Field(min_length=1, max_length=128)


class FleetServerAdmitParams(_Params):
    """``fleet.server.admit``: approve one server as external, with the effect of each tool."""

    name: str = Field(min_length=1, max_length=128)
    definitions_digest: str = Field(min_length=1, max_length=128)
    effects: dict[str, str] = Field(default_factory=dict, max_length=2_048)
    unattended: tuple[str, ...] = Field(default=(), max_length=2_048)


class FleetServerApproveEndpointParams(_Params):
    """``fleet.server.approve_endpoint``: approve exactly the command or endpoint shown."""

    name: str = Field(min_length=1, max_length=128)
    endpoint: str = Field(min_length=1, max_length=1_100_000)
    endpoint_digest: str = Field(min_length=1, max_length=128)


class FleetServersParams(_Params):
    """``fleet.servers``: every configured fleet server (ARBORA-FLEET-R095)."""

    query: str = Field(default="", max_length=4_096)
    cursor: str | None = Field(default=None, max_length=1_024)
    limit: int = Field(default=50, ge=1, le=100)


class FleetToolsParams(_Params):
    """``fleet.tools``: page one server's tools (ARBORA-FLEET-R095)."""

    server: str = Field(min_length=1, max_length=128)
    query: str = Field(default="", max_length=4_096)
    cursor: str | None = Field(default=None, max_length=1_024)
    limit: int = Field(default=50, ge=1, le=100)


class FleetSurfaceListParams(_Params):
    query: str = Field(default="", max_length=4_096)
    servers: tuple[str, ...] = ()
    cursor: str | None = Field(default=None, max_length=1_024)
    limit: int = Field(default=50, ge=1, le=100)


class FleetPromptGetParams(_Params):
    server: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=1_024)
    arguments: dict[str, str] = Field(default_factory=dict)


class FleetResourceReadParams(_Params):
    server: str = Field(min_length=1, max_length=128)
    uri: str = Field(min_length=1, max_length=8_192)


class FleetStatusParams(_Params):
    servers: tuple[str, ...] = ()
    require_full_coverage: bool = False


class FleetConnectionStateParams(_Params):
    servers: tuple[str, ...] = Field(default=(), max_length=64)


class FleetLoadParams(_Params):
    items: tuple[str, ...] = Field(default=(), max_length=256)
    groups: tuple[str, ...] = ()
    auto_unload: bool = False
    evict: str | None = Field(default=None, pattern="^lru$")


class FleetUnloadParams(_Params):
    items: tuple[str, ...] = ()
    servers: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    all_items: bool = False
    include_pinned: bool = False


class FleetPinParams(_Params):
    items: tuple[str, ...] = Field(min_length=1, max_length=32)


class FleetPinsListParams(_Params):
    # No ``principal`` filter: the invoke pipeline rejects caller-asserted
    # identity fields (FORBIDDEN_AUTHORITY) before dispatch, and the tenant's
    # admins page per principal with cursor instead (R059.8 deviation, filed
    # in the wave PR).
    cursor: str | None = Field(default=None, max_length=1_024)
    limit: int = Field(default=50, ge=1, le=100)


class FleetCatalogRefreshParams(_Params):
    servers: tuple[str, ...] = Field(min_length=1, max_length=32)


class FleetCallParams(_Params):
    server: str = Field(min_length=1, max_length=128)
    tool: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    #: A playbook write step cites the committed ``ConnectorWriteBack`` record (R871).
    playbook_step_id: str | None = Field(default=None, min_length=1, max_length=256)
    decision_record_digest: str | None = Field(default=None, max_length=128)


class FleetPackStatusParams(_Params):
    connector: str = Field(min_length=1, max_length=128)


class FleetAcceptanceParams(_Params):
    connectors: tuple[str, ...] = Field(default=(), max_length=128)
    expected_skip: dict[str, str] = Field(default_factory=dict)
    probes: dict[str, dict[str, Any]] = Field(default_factory=dict)


class FleetResult(BaseModel):
    value: Any


class FleetConvergenceParams(_Params):
    pass


class ReplicaGeneration(BaseModel):
    """One replica's active catalog generation and convergence state."""

    model_config = ConfigDict(extra="forbid")

    replica: str
    state: ReplicaState
    reason: str | None = None
    generation: dict[str, Any] | None = None
    engine_generation: int


class ConvergenceResult(BaseModel):
    """The rows of ``fleet.catalog.convergence``; reading writes nothing."""

    model_config = ConfigDict(extra="forbid")

    replicas: list[ReplicaGeneration]


class ConnectionRow(BaseModel):
    """One running connector's connection state; no endpoint or credential is carried."""

    model_config = ConfigDict(extra="forbid")

    server: str
    state: str | None = None
    breaker: str | None = None
    restart_count: int | None = None
    mounted_tools: int | None = None


class ConnectionStateResult(BaseModel):
    """The rows of ``fleet.connections.state``, ordered by connector name."""

    model_config = ConfigDict(extra="forbid")

    connectors: list[ConnectionRow]


#: The engine method that holds connector packs. Its ``status`` variant is an
#: authenticated, tenant-bound read; every other variant is a governed write
#: served as ``eg.storage.ConnectorPack``.
_CONNECTOR_PACK = "ConnectorPack"


async def handle_pack_status(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Read one connector's durable pack status for the verified caller's tenant.

    ARBORA-FLEET-R041.16: the read is the engine's ``ConnectorPack`` ``status``
    variant, sent as a read. The tenant is the verified caller's, never a
    request field.
    """
    from medulla import EngineResponseError

    from arbora.api.errors import EngineRefusal
    from arbora.api.invoke.bootstrap import dispatch_eg_method
    from arbora.api.registry import EgMethod

    request = {
        "connector": params["connector"],
        "tenant_id": str(context.caller.tenant),
    }
    try:
        result = await dispatch_eg_method(
            EgMethod(service=_CONNECTOR_PACK, op=_CONNECTOR_PACK),
            {"op": {"op": "status", "request": request}},
            context,
        )
    except EngineResponseError as exc:
        raise EngineRefusal(exc.code) from exc
    value = getattr(result, "payload", result)
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return {"value": value}


async def handle_fleet_acceptance(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Run the four acceptance checks per connector (ARBORA-RELEASE-R003.9).

    Read-only. The checks read ``fleet.status``, the engine ``ConnectorPack``
    status, one read-only ``fleet.call`` probe and the onboarding digest
    comparison; Arbora records nothing. ``blocked`` carries
    ``ACCEPTANCE_BLOCKED``.
    """
    from arbora.api.domain.fleet.acceptance import check_fleet
    from arbora.api.domain.fleet.acceptance_ports import ContextAcceptancePorts

    ports = ContextAcceptancePorts(
        context,
        pack_status=handle_pack_status,
        pack_op=op,
        probes={name: dict(probe) for name, probe in params["probes"].items()},
    )
    connectors = tuple(params["connectors"]) or await ports.configured()
    receipt = await check_fleet(ports, connectors, params["expected_skip"])
    if receipt["state"] == "blocked":
        receipt["refusal"] = "ACCEPTANCE_BLOCKED"
    return {"value": receipt}


async def _find_for_job(
    context: Any, gateway: Any, job_text: str, capabilities: tuple[str, ...]
) -> dict[str, Any]:
    """One engine ``LoadSet`` decision for a job; the tenant is the caller's."""
    from medulla.decision_client import load_set_request

    from arbora.api.domain.fleet.job_loads import JobLoadRequest, find_for_job
    from arbora.api.invoke.bootstrap import caller_dispatch_graph
    from arbora.api.ops.engine_calls import engine_send
    from arbora.api.ops.skills_tier import _feature_schema
    from arbora.api.ops.tools_in_answers import tools_of

    tenant = str(context.caller.tenant)
    graph = await caller_dispatch_graph(context)

    async def decide(question: dict[str, Any]) -> Mapping[str, Any]:
        request = load_set_request(
            tenant,
            "job-load-set",
            {**question, "graph": graph},
            _feature_schema(context, tenant),
            **await tools_of(context),
        )
        return await engine_send(context, "Decide", {"request": request})

    return await find_for_job(
        gateway,
        context.caller,
        decide,
        JobLoadRequest(job_text, tuple(capabilities)),
    )


async def handle_fleet_operation(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Project catalog and session operations through the one bound gateway."""
    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        raise RuntimeError("fleet gateway is not bound")
    caller = context.caller
    job_text = params.get("job_text")
    capabilities = params.get("required_capabilities") or ()
    params = {
        k: v
        for k, v in params.items()
        if k not in ("job_text", "required_capabilities")
    }
    if job_text is not None or capabilities:
        if op.id != "fleet.catalog.search" or job_text is None:
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused(
                "INVALID_ARGUMENT", {"field": "job_text", "reason": "search only"}
            )
        return {"value": await _find_for_job(context, gateway, job_text, capabilities)}
    if op.id == "fleet.catalog.search":
        summary = params.get("summary")
        params = {key: value for key, value in params.items() if key != "summary"}
        if summary:
            from arbora.api.invoke.pipeline import OperationRefused

            # ARBORA-FLEET-R040.3: the census is a list, never a search.
            raise OperationRefused(
                "INVALID_ARGUMENT", {"field": "summary", "reason": "list only"}
            )
        # ARBORA-FLEET-R029.1: an unscoped search with no query is a caller
        # error (HTTP 400), refused before the gateway runs.
        if not params.get("query") and not params.get("browse"):
            if not (params.get("servers") or params.get("groups")):
                from arbora.api.invoke.pipeline import OperationRefused

                raise OperationRefused("INVALID_ARGUMENT", {"field": "query"})
        result = await gateway.search(caller, **params)
    elif op.id == "fleet.catalog.list":
        result = await gateway.list(caller, **params)
    elif op.id == "fleet.servers":
        result = await gateway.servers(caller, **params)
    elif op.id == "fleet.tools":
        try:
            result = await gateway.tools(caller, **params)
        except FleetServerNotFound as exc:
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused(
                "NOT_FOUND", {"server": exc.server, "pack": exc.pack_status}
            ) from exc
    elif op.id == "fleet.tools.load":
        if not params.get("items") and not params.get("groups"):
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused(
                "INVALID_ARGUMENT", {"reason": "a load needs items or groups"}
            )
        result = await gateway.load(caller, **params)
    elif op.id == "fleet.tools.unload":
        result = await gateway.unload(caller, **params)
    elif op.id == "fleet.tools.pin":
        result = await gateway.pin(caller, **params)
    elif op.id == "fleet.tools.unpin":
        result = await gateway.unpin(caller, **params)
    elif op.id == "fleet.catalog.refresh":
        result = await gateway.catalog_refresh(caller, **params)
    elif op.id == "fleet.pins.list":
        result = await gateway.pins_list(caller, **params)
    elif op.id == "fleet.prompts.list":
        result = await gateway.prompts_list(caller, **params)
    elif op.id == "fleet.prompts.get":
        result = await gateway.prompts_get(caller, **params)
    elif op.id == "fleet.resources.list":
        result = await gateway.resources_list(caller, **params)
    elif op.id == "fleet.resources.read":
        result = await gateway.resources_read(caller, **params)
    elif op.id == "fleet.status":
        from arbora.api.ops.fleet_source_readers import with_source_readers

        result = with_declared_names(
            context.services.get("tool_declarations"),
            _with_desired_status(context, await gateway.status(caller, **params)),
        )
        result = await with_source_readers(context, result, params.get("servers"))
        if params.get("require_full_coverage"):
            coverage = result.get("coverage")
            if not isinstance(coverage, Mapping) or coverage.get("ok") is not True:
                from arbora.api.invoke.pipeline import OperationRefused

                coverage = coverage if isinstance(coverage, Mapping) else {}
                details: dict[str, Any] = {
                    "missing": list(coverage.get("missing", ())),
                    "zero_tools": list(coverage.get("zero_tools", ())),
                }
                if coverage.get("error"):
                    details["error"] = coverage["error"]
                    details["detail"] = coverage.get("detail", "")
                raise OperationRefused("UNAVAILABLE", details)
    else:
        raise ValueError("unknown fleet operation")
    return {"value": result}


async def handle_fleet_server_operation(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Register, change or admit one fleet server on the running process.

    The registration service is bound by the host with the engine-backed
    registry and the live multiplexer; without it the operation refuses.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    service = context.services.get("server_admin")
    if service is None:
        raise OperationRefused("UNAVAILABLE", {"code": "SERVER_REGISTRY_UNAVAILABLE"})
    data = _plain({k: v for k, v in params.items() if v is not None})
    return {"value": await service.run(context.caller, op.id.rsplit(".", 1)[-1], data)}


def _plain(value: Any) -> Any:
    """Parameters as plain JSON data (the pipeline hands over frozen mappings)."""
    from arbora.core.claims import claim_values

    return claim_values(value)


def _with_desired_status(context: Any, status: Any) -> Any:
    """Add each connector's ``desired_status`` as the control plane reads it (ARBORA-OPS-R973).

    The value is the operator's target (``disabled``, ``enabled`` or ``quarantined``) and is
    never inferred from the connection state. It is null for a connector the bound reader does
    not know, and for every connector while no reader is bound.
    """
    children = status.get("children") if isinstance(status, Mapping) else None
    if not isinstance(children, Mapping):
        return status
    reader = context.services.get("connector_desired_status")
    annotated = {
        name: (
            {**child, "desired_status": _desired(reader, context.caller, name)}
            if isinstance(child, Mapping)
            else child
        )
        for name, child in children.items()
    }
    return {**status, "children": annotated}


def _desired(reader: Any, caller: Any, server: str) -> str | None:
    value = reader(caller, server) if reader is not None else None
    return value if value in ("disabled", "enabled", "quarantined") else None


#: The fields of one child's health a connection-state row carries. Nothing a
#: credential or an endpoint could sit in is projected.
_CONNECTION_FIELDS = ("state", "breaker", "restart_count", "mounted_tools")


async def handle_connection_state(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Per-connector connection state, read from the one child-health producer.

    ARBORA-FLEET-R089: each row is one connector the multiplexer runs, with the
    state the runtime reports. A connector that is only registered and has no
    running child has no row; absence is not a state Arbora invents.
    """
    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        raise RuntimeError("fleet gateway is not bound")
    snapshot = await gateway.status(context.caller, servers=tuple(params["servers"]))
    children = snapshot.get("children") if isinstance(snapshot, Mapping) else None
    if not isinstance(children, Mapping):
        raise RuntimeError("fleet status carries no children")
    rows = [
        {
            "server": name,
            **{key: child[key] for key in _CONNECTION_FIELDS if key in child},
        }
        for name, child in sorted(children.items())
        if isinstance(child, Mapping)
    ]
    return {"connectors": rows}


async def handle_catalog_convergence(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Each replica's catalog generation and state, from the one catalog reader.

    ARBORA-FLEET-R051.2.1: a read of ``FleetCatalogReader.generation_status``.
    A generation of another tenant is refused as ``TENANT_DENIED``.
    """
    from arbora.api.domain.fleet.catalog_reader import generation_payload
    from arbora.api.invoke.pipeline import OperationRefused

    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        raise RuntimeError("fleet gateway is not bound")
    status = await gateway.generation_status(context.caller)
    if status.active is not None and status.active.tenant != str(context.caller.tenant):
        raise OperationRefused("TENANT_DENIED")
    return {"replicas": [generation_payload(status)]}


async def require_step_decision(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> None:
    """A playbook write step needs a committed record of its own step and tenant.

    A missing or mismatched record refuses ``POLICY_DENIED`` with zero connector calls;
    the engine only proposes and arbora keeps execution authority (ARBORA-OPS-R871).
    """
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.api.ops._decide import committed_record

    step = params.get("playbook_step_id")
    if not step or op.effect == Effect.READ:
        return
    digest = params.get("decision_record_digest")
    record = await committed_record(context, digest) if digest else {}
    if record.get("kind") != "ConnectorWriteBack":
        raise OperationRefused("POLICY_DENIED", {"reason": "step_decision_missing"})
    if record.get("step_id") != step or str(record.get("tenant")) != str(
        context.caller.tenant
    ):
        raise OperationRefused("POLICY_DENIED", {"reason": "step_decision_mismatch"})


def _guard_money_call(context: Any, params: Mapping[str, Any]) -> None:
    """Refuse a call that would move money outside the paper door."""
    guard_child_call(
        context.services.get("tool_declarations"),
        str(params.get("server") or ""),
        str(params.get("tool") or ""),
        params.get("arguments"),
    )


async def handle_fleet_call(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Require the injected gateway, which rechecks item authority at call time.

    A durable-dispatch outcome the service child itself cannot confirm
    (:class:`~arbora.api.domain.fleet.service_child.ServiceChildOutcomeUnknown`)
    propagates as-is: translating it into a typed, invoke-pipeline-level
    refusal belongs to the served invocation surface once that surface
    exists on this repository, not to this operation handler.
    """
    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        raise RuntimeError("fleet gateway is not bound")
    _guard_money_call(context, params)
    await require_step_decision(context, params, op)
    with _plan_confirmation(context, params, op):
        return await _gateway_call(gateway, context, params, op)


def _plan_confirmed(context: Any, op: OpSpec) -> bool:
    """A destructive call the pipeline dispatches under a consumed plan.

    The pipeline dispatches a plan-confirmed call with the key ``plan:<ref>``
    only after it validated and consumed that plan; an expired or mismatched
    ``plan_ref`` never reaches dispatch.
    """
    return op.effect == Effect.DESTRUCTIVE and _plan_key(context, op)[0].startswith(
        "plan:"
    )


def _plan_key(context: Any, op: OpSpec) -> tuple[str, str]:
    """The key and the operation of the plan this call runs under; the key may be another.

    The one inner call that an outer plan covers runs under that plan
    (ARBORA-OPS-R918.20).
    """
    covering = getattr(context, "covered_by", None)
    if covering is not None:
        return f"plan:{covering.plan_ref}", covering.binding.op_id
    return str(getattr(context, "idempotency_key", None) or ""), op.id


def _plan_confirmation(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    import contextlib

    from arbora.api.domain.fleet.plan_confirmation import confirmed_plan_call

    if _plan_confirmed(context, op):
        return confirmed_plan_call(str(params["server"]), str(params["tool"]))
    return contextlib.nullcontext()


async def _gateway_call(
    gateway: Any, context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Forward the call, admitted and recorded per partition when capacity is bound."""

    async def forward() -> dict[str, Any]:
        return await _sender(context, op)(gateway, context, params, op)

    return await _capacity_guard(context).run(
        lambda: _capacity_partition(context, params, op), forward
    )


def _capacity_guard(context: Any) -> Any:
    from arbora.api.domain.fleet.throttle_service import UNGUARDED, CapacityGuard
    from arbora.api.invoke.pipeline import OperationRefused

    limiter = context.services.get("partition_limiter")
    recorder = context.services.get("outcome_recorder")
    if limiter is None or recorder is None:
        return UNGUARDED
    return CapacityGuard(
        limiter, recorder, lambda t: OperationRefused(t.code, t.details)
    )


def _capacity_partition(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    """Tenant, child, read or write class and policy revision of one call."""
    from arbora.api.domain.fleet.error_budget import Partition

    effect = getattr(context.fleet_decision, "effect", op.effect)
    return Partition(
        tenant=str(context.caller.tenant),
        child=str(params["server"]),
        operation_class="read" if effect == Effect.READ else "write",
        policy_revision=str(context.caller.policy_revision),
    )


_NOT_COUNTED: Mapping[str, str] = MappingProxyType(
    {
        "reason": "approval_does_not_count_now",
        "next_step": "Nothing was sent. Ask for the call again, and a person decides.",
    }
)


@contextmanager
def _proof_refusals() -> Iterator[None]:
    """A refused approval proof answers with its own closed code."""
    from arbora.api.invoke.pipeline import OperationRefused

    try:
        yield
    except ProofRefused as refusal:
        raise OperationRefused(refusal.code, _NOT_COUNTED) from refusal


async def _forward(
    gateway: Any, context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    approval_ref = await _approval_ref(context, params, op)
    with _proof_refusals():
        result = await gateway.call(
            context.caller,
            params["server"],
            params["tool"],
            params["arguments"],
            expected_effect=op.effect,
            service_identity=context.service_identity,
            owner=context.owner,
            owner_ref=getattr(context, "owner_ref", None),
            fleet_decision=context.fleet_decision,
            registry_digest=context.registry_digest,
            approval_ref=approval_ref,
            approval_scope=await beside_the_loop(
                params, partial(approval_scope, context, params, op, approval_ref)
            ),
        )
    return {"value": result}


def _sent_without_approval(context: Any, op: OpSpec) -> bool:
    """The pipeline runs a destructive tool as a write only to ask its connector."""
    decision = context.fleet_decision
    return (
        getattr(decision, "effect_by_call", False) is True and op.effect == Effect.WRITE
    )


async def _forward_without_approval(
    gateway: Any, context: Any, params: Mapping[str, Any], _op: OpSpec
) -> dict[str, Any]:
    result = await gateway.call_without_approval(
        context.caller, params["server"], params["tool"], params["arguments"]
    )
    return {"value": result}


def _sender(context: Any, op: OpSpec) -> Any:
    """How this call goes out: under its effect, or as a question to its connector."""
    return (
        _forward_without_approval if _sent_without_approval(context, op) else _forward
    )


async def _approval_ref(context: Any, params: Mapping[str, Any], op: OpSpec) -> str:
    """The checked approval of a plan-confirmed call; refuses before the call.

    The plan lease already bound the arguments, so the check compares the
    approval's operation only (ARBORA-OPS-R009.5).
    """
    from arbora.api.ops.approval_host import approvals_of, refused

    key, op_id = _plan_key(context, op)
    if not key.startswith("plan:"):
        return ""
    try:
        return await checked_approval_ref(
            context.client.control_leases,
            lambda: approvals_of(context),
            tenant=context.caller.tenant,
            idempotency_key=key,
            op_id=op_id,
        )
    except ApprovalRefusal as refusal:
        raise refused(refusal) from refusal


#: The authority of the server operations that are more than a plain write. Only a
#: person in the console, with a fresh second factor, approves a command or releases a hold.
_CONSOLE: Mapping[str, Any] = MappingProxyType(
    {
        "effect": Effect.ADMIN,
        "confirm": Confirm.CONSOLE,
        "principals": PrincipalRule.HUMAN_UNDELEGATED,
        # Without the console the page shows the held call and can never carry it out.
        "surfaces": frozenset(
            {Surface.MCP, Surface.HTTP, Surface.A2A, Surface.CONSOLE}
        ),
    }
)
_SERVER_AUTHORITY: Mapping[str, Mapping[str, Any]] = MappingProxyType(
    {
        "remove": {"effect": Effect.DESTRUCTIVE},
        "approve_endpoint": _CONSOLE,
        "release_hold": _CONSOLE,
    }
)


#: A command runs with the rights of arbora's own process, so an administrator approves it.
_SERVER_SCOPES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"approve_endpoint": ("mcp:admin",)}
)


def _server_operations() -> tuple[OpSpec, ...]:
    """The ``fleet.server.*`` operations: each change of one server's record."""
    return tuple(
        OpSpec(
            id=f"fleet.server.{action}",
            verb=Verb.MANAGE,
            summary=summary,
            examples=(example,),
            params=params_cls,
            result=FleetResult,
            binding=Composite(
                handler="arbora.api.ops.fleet.handle_fleet_server_operation"
            ),
            scopes=frozenset({"fleet:control", *_SERVER_SCOPES.get(action, ())}),
            audit=AuditClass.EVENT,
            **_SERVER_AUTHORITY.get(action, {"effect": Effect.WRITE}),
        )
        for action, params_cls, summary, example in (
            (
                "register",
                FleetServerRegisterParams,
                "Register an MCP server on the running arbora; it is pending until admitted. "
                "arbora's login is sent only to addresses that the deployment declares",
                "register this MCP server",
            ),
            (
                "update",
                FleetServerUpdateParams,
                "Change one server's registration: endpoint, declared auth or allowed host",
                "update the url of this server",
            ),
            (
                "disable",
                FleetServerNameParams,
                "Disable a registered server without removing it",
                "disable this server",
            ),
            (
                "enable",
                FleetServerNameParams,
                "Enable a disabled server",
                "enable this server",
            ),
            (
                "remove",
                FleetServerNameParams,
                "Remove a registered server",
                "remove this server",
            ),
            (
                "admit",
                FleetServerAdmitParams,
                "Approve a pending server as external, with the effect of each tool",
                "admit this pending server",
            ),
            (
                "approve_endpoint",
                FleetServerApproveEndpointParams,
                "Approve exactly the command or endpoint of a server before arbora uses it",
                "approve the command of this server",
            ),
            (
                "release_hold",
                FleetServerNameParams,
                "Let a connector judge the effect of its calls again after a hold",
                "release the effect hold of this server",
            ),
        )
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        OpSpec(
            id="fleet.call",
            verb=Verb.ACT,
            summary="Call an authorized fleet child tool without loading it",
            examples=("call this fleet tool with these arguments",),
            params=FleetCallParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_fleet_call"),
            scopes=frozenset({"mcp:delegate"}),
            http=HttpShape(method="POST", path="/api/v1/fleet/call"),
            effect=Effect.WRITE,
            audit=AuditClass.EVENT,
        ),
        *(
            OpSpec(
                id=f"fleet.catalog.{action}",
                verb=Verb.FIND,
                summary=f"{action.capitalize()} caller-visible fleet catalog items",
                examples=("find authorized fleet tools and skills",),
                params=FleetCatalogParams,
                result=FleetResult,
                binding=Composite(
                    handler="arbora.api.ops.fleet.handle_fleet_operation"
                ),
                scopes=frozenset({"mcp:discover"}),
                http=(
                    HttpShape(method="GET", path="/api/v1/fleet/catalog")
                    if action == "search"
                    else None
                ),
                effect=Effect.READ,
            )
            for action in ("search", "list")
        ),
        *(
            OpSpec(
                id=f"fleet.tools.{action}",
                verb=Verb.MANAGE,
                summary=summary,
                examples=(example,),
                params=params_cls,
                result=FleetResult,
                binding=Composite(
                    handler="arbora.api.ops.fleet.handle_fleet_operation"
                ),
                scopes=frozenset({"mcp:delegate"}),
                effect=Effect.WRITE,
                surfaces=frozenset({Surface.MCP}),
                audit=AuditClass.EVENT,
            )
            for action, params_cls, summary, example in (
                (
                    "load",
                    FleetLoadParams,
                    "Load authorized fleet items for this MCP session",
                    "load these tools for this session",
                ),
                (
                    "unload",
                    FleetUnloadParams,
                    "Unload fleet items from this MCP session",
                    "unload my session tools",
                ),
                (
                    "pin",
                    FleetPinParams,
                    "Pin loaded fleet items so they stay loaded across sessions and restarts",
                    "pin these tools for my session",
                ),
                (
                    "unpin",
                    FleetPinParams,
                    "Unpin fleet items so they may be evicted again",
                    "unpin these tools",
                ),
            )
        ),
        OpSpec(
            id="fleet.catalog.refresh",
            verb=Verb.MANAGE,
            summary="Re-read connector tool catalogs now, without an arbora restart",
            examples=("refresh the tool catalog of one connector",),
            params=FleetCatalogRefreshParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_fleet_operation"),
            scopes=frozenset({"fleet:control"}),
            effect=Effect.WRITE,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="fleet.pins.list",
            verb=Verb.ASK,
            summary="List every pin in the caller's tenant with its suspended state",
            examples=("list the pinned fleet tools in this tenant",),
            params=FleetPinsListParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_fleet_operation"),
            scopes=frozenset({"fleet:control", "mcp:admin"}),
            effect=Effect.READ,
            audit=AuditClass.NONE,
        ),
        *(
            OpSpec(
                id=f"fleet.{family}.{action}",
                verb=verb,
                summary=summary,
                examples=(example,),
                params=params_cls,
                result=FleetResult,
                binding=Composite(
                    handler="arbora.api.ops.fleet.handle_fleet_operation"
                ),
                scopes=frozenset({scope}),
                effect=Effect.READ,
                audit=audit,
            )
            for family, action, verb, params_cls, scope, audit, summary, example in (
                (
                    "prompts",
                    "list",
                    Verb.FIND,
                    FleetSurfaceListParams,
                    "mcp:discover",
                    AuditClass.NONE,
                    "List caller-visible connector prompts (prompts/list relay)",
                    "list the prompts a connector serves",
                ),
                (
                    "prompts",
                    "get",
                    Verb.ASK,
                    FleetPromptGetParams,
                    "mcp:delegate",
                    AuditClass.EVENT,
                    "Render one connector prompt (prompts/get relay)",
                    "get this connector prompt",
                ),
                (
                    "resources",
                    "list",
                    Verb.FIND,
                    FleetSurfaceListParams,
                    "mcp:discover",
                    AuditClass.NONE,
                    "List caller-visible connector resources, skill:// included "
                    "(resources/list relay)",
                    "list the resources and ontologies a connector serves",
                ),
                (
                    "resources",
                    "read",
                    Verb.ASK,
                    FleetResourceReadParams,
                    "mcp:delegate",
                    AuditClass.EVENT,
                    "Read one connector resource, such as a skill:// or "
                    "ontology:// URI (resources/read relay)",
                    "read this connector ontology resource",
                ),
            )
        ),
        *_server_operations(),
        OpSpec(
            id="fleet.servers",
            verb=Verb.ASK,
            summary="List every configured fleet server with reachability, tool count and pack status",
            examples=("list servers", "which connectors are connected"),
            params=FleetServersParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_fleet_operation"),
            scopes=frozenset({"mcp:discover"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="fleet.tools",
            verb=Verb.ASK,
            summary="List one fleet server's tools: name, description, verb, schema fingerprint",
            examples=("list tools", "what tools does this server have"),
            params=FleetToolsParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_fleet_operation"),
            scopes=frozenset({"mcp:discover"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="fleet.packs.status",
            verb=Verb.ASK,
            summary="Show one connector's durable pack status in the engine",
            examples=("show the connector pack status of gitlab-mcp",),
            params=FleetPackStatusParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_pack_status"),
            scopes=frozenset({"agent:pack-read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="fleet.acceptance.check",
            verb=Verb.ASK,
            summary="Run the four fleet acceptance checks for each connector",
            examples=("run the fleet acceptance checks",),
            params=FleetAcceptanceParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_fleet_acceptance"),
            scopes=frozenset({"fleet:read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="fleet.catalog.convergence",
            verb=Verb.ASK,
            summary="Show each replica's catalog generation and convergence state",
            examples=("which catalog generation does each replica serve",),
            params=FleetConvergenceParams,
            result=ConvergenceResult,
            binding=Composite(
                handler="arbora.api.ops.fleet.handle_catalog_convergence"
            ),
            scopes=frozenset({"agent:pack-read"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="fleet.connections.state",
            verb=Verb.ASK,
            summary="Show each running connector's connection state, without credentials",
            examples=("which connectors are connected",),
            params=FleetConnectionStateParams,
            result=ConnectionStateResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_connection_state"),
            scopes=frozenset({"mcp:discover"}),
            effect=Effect.READ,
        ),
        OpSpec(
            id="fleet.status",
            verb=Verb.ASK,
            summary="Show child fleet health and this session's loaded items",
            examples=("show my fleet multiplexer status",),
            params=FleetStatusParams,
            result=FleetResult,
            binding=Composite(handler="arbora.api.ops.fleet.handle_fleet_operation"),
            scopes=frozenset({"mcp:discover"}),
            effect=Effect.READ,
        ),
    )


specs = operations


__all__ = [
    "ConvergenceResult",
    "FleetAcceptanceParams",
    "FleetConvergenceParams",
    "ReplicaGeneration",
    "FleetCallParams",
    "FleetConnectionStateParams",
    "FleetCatalogParams",
    "FleetCatalogRefreshParams",
    "FleetLoadParams",
    "FleetPackStatusParams",
    "FleetPinParams",
    "FleetPinsListParams",
    "FleetPromptGetParams",
    "FleetResourceReadParams",
    "FleetResult",
    "NATIVE_IDEMPOTENCY",
    "FleetServerAdmitParams",
    "FleetServerNameParams",
    "FleetServerRegisterParams",
    "FleetServerUpdateParams",
    "FleetServersParams",
    "FleetStatusParams",
    "FleetToolsParams",
    "FleetSurfaceListParams",
    "FleetUnloadParams",
    "ConnectionRow",
    "ConnectionStateResult",
    "ServiceChildOutcomeUnknown",
    "handle_connection_state",
    "handle_fleet_acceptance",
    "handle_fleet_call",
    "handle_fleet_operation",
    "handle_fleet_server_operation",
    "handle_pack_status",
    "operations",
    "specs",
]
