"""Production ``InvokeServices``/``BoundOperationRuntime`` composition.

Assemble the ARBORA-OPS-R009 operation runtime from Arbora's existing
medulla adapter, audit adapter and plan store. The serving process
must separately compose and admit these authorities before mounting them.

Generated caller-bound EG methods use the provider's public ``send_by_id``
entrypoint. The verified session supplies the graph; operation parameters
cannot select the dispatch context. Service-executor operations still require
an explicitly composed subject-access authority; the default denies access.
These adapters do not perform the serving-process cutover or supply missing
policy, audit, plan, or request-identity authorities.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Protocol

from arbora.access.approval_clients import check_approval_clients
from arbora.access.person_clients import check_person_clients
from arbora.api.invoke.eg_audit import EgAuditAdapter, ProcessAudit
from arbora.api.invoke.executor import (
    BoundOperationRuntime,
    ClientFactory,
    ExecutionContext,
    ServiceClaims,
    SubjectCheck,
)
from arbora.api.invoke.hooks import load_hooks
from arbora.api.invoke.owned_namespaces import refuse_idle_rule, refuse_owned_namespace
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.pipeline_services import InvokeServices
from arbora.api.invoke.plan import EgPlanStore
from arbora.api.invoke.steps import RequestCaller, authenticate, freeze_claims
from arbora.api.policy.eunomia import PolicyGate
from arbora.api.registry import EgMethod, Registry
from arbora.core.claims import claim_values
from arbora.core.settings import RuntimeConfig
from arbora.epistemic import ClientContext, EpistemicClientPool, VerifiedActor
from arbora.security.anonymous import admitted_actor, session_context
from arbora.security.person_reading import require_present_rights

__all__ = [
    "SessionRequiredError",
    "build_outbox_consumers",
    "VerifiedSession",
    "build_client_factory",
    "build_invoke_services",
    "build_operation_runtime",
    "build_service_claims",
    "deny_subject_access",
    "dispatch_eg_method",
    "verify_current_from_session",
]


class SessionRequiredError(RuntimeError):
    """``verify_current_from_session`` found no current, matching session."""


class VerifiedSession(Protocol):
    """The ambient session shape :func:`verify_current_from_session` needs."""

    actor: VerifiedActor
    tenant: str

    def engine_verified_context(self) -> Mapping[str, Any]: ...


def build_client_factory(
    pool: EpistemicClientPool,
    *,
    graph: str,
    connect_context: Callable[[str], ClientContext],
) -> ClientFactory:
    """A ``ClientFactory`` over one pool-owned graph, by requested tenant.

    ``connect_context`` builds the :class:`~arbora.epistemic.ClientContext`
    used only for the pool's first connection to ``graph`` under a given
    tenant -- Arbora's own verified process identity, never the per-request
    caller. The per-request caller authority is applied afterward, by
    ``BoundOperationRuntime.as_caller``/``as_service``, through the returned
    client's own ``use_verified_context``.
    """

    async def _client(tenant: str) -> Any:
        return await pool.connected_client(connect_context(tenant), graph)

    return _client


async def verify_current_from_session(caller: RequestCaller) -> RequestCaller:
    """Reconfirm the caller's session is current; refresh its engine claims.

    Mirrors ``arbora.mcp_server.runtime.verified_tool_session_scope``'s own
    actor-consistency check, so the invocation pipeline enforces the same
    authority the MCP/REST transport already bound at request admission --
    a renewed, revoked, or mismatched session is caught here, never assumed
    from the surface adapter's own claims.
    """

    session = caller.session
    if session is None:
        raise SessionRequiredError("invocation caller carries no verified session")
    actor = session.actor
    if actor.actor_id != caller.principal or session.tenant != caller.tenant:
        raise SessionRequiredError("verified session no longer matches this caller")
    await require_present_rights(session)
    claims = session_context(session)
    return replace(caller, engine_claims=freeze_claims(claims))


def build_service_claims(
    process_actor: Callable[[], VerifiedActor],
    *,
    audience: str,
    policy_version: str,
) -> ServiceClaims:
    """Mint exact-scope service claims from Arbora's own verified process actor.

    Reuses :meth:`~arbora.epistemic.ClientContext.from_actor`, which
    refuses a stale credential and rejects a tenant that does not match the
    verified actor -- this never mints authority the process does not
    already hold. ``process_actor`` is read fresh on every call so a renewed
    process credential is picked up without rebuilding the runtime.
    """

    async def _claims(
        tenant: str, required_scopes: frozenset[str]
    ) -> Mapping[str, Any]:
        context = ClientContext.from_actor(
            process_actor(),
            tenant=tenant,
            audience=audience,
            scopes=required_scopes,
            policy_version=policy_version,
        )
        return context.to_claims()

    return _claims


async def deny_subject_access(
    _client: Any, _caller: RequestCaller, _subject: str
) -> bool:
    """Deny service execution until a subject-access authority is composed."""

    return False


def _eg_method_id(binding: EgMethod) -> str:
    from medulla.generated import METHOD_IDS

    if (
        not isinstance(binding, EgMethod)
        or binding.service != binding.op
        or binding.service not in METHOD_IDS
    ):
        raise OperationRefused("UNAVAILABLE", {"reason": "invalid engine binding"})
    return binding.service


async def caller_dispatch_graph(context: ExecutionContext) -> str:
    caller = context.caller
    if context.service_identity:
        raise OperationRefused("PRINCIPAL_NOT_ALLOWED")
    if authenticate(caller) is not None or context.owner != caller.principal:
        raise OperationRefused("UNAUTHENTICATED")
    try:
        current = await verify_current_from_session(caller)
        actor = caller.session.actor
        actor.ensure_credential_current()
    except (
        AttributeError,
        PermissionError,
        SessionRequiredError,
        TypeError,
        ValueError,
    ):
        raise OperationRefused("UNAUTHENTICATED") from None
    if (
        current != caller
        or (actor.authenticated is not True and not admitted_actor(actor))
        or actor.tenant_id != caller.tenant
    ):
        raise OperationRefused("UNAUTHENTICATED")
    return _session_graph(caller.session)


def _session_graph(session: Any) -> str:
    graph = getattr(session, "graph", None)
    if not isinstance(graph, str) or not graph or graph != graph.strip():
        raise OperationRefused("UNAUTHENTICATED")
    return graph


#: The engine's refusal when it has no natural-language planner composed.
_NL_PLANNER_UNCONFIGURED = "NL_PLANNER_UNCONFIGURED"


async def dispatch_eg_method(
    binding: EgMethod, params: Mapping[str, Any], context: ExecutionContext
) -> Any:
    """Send one admitted method under its verified graph authority.

    Owner-bound run reads are stored on the fixed control graph.  They still
    use the caller's verified claims, but must not follow the caller's content
    graph or expose a graph selector in the request.
    """
    from medulla import EngineResponseError
    from medulla.generated import send_by_id

    method = _eg_method_id(binding)
    graph = await caller_dispatch_graph(context)
    payload = claim_values(params)
    refuse_owned_namespace(method, payload)
    refuse_idle_rule(method, payload)
    if method == "GetRunWorkItem":
        # EG's stable owner-read wire contract requires ``tenant``.  Treat it
        # as a correlation field only after the caller session has been
        # revalidated above; a request naming another tenant must never reach
        # the provider.
        if payload.get("tenant") != context.caller.tenant:
            raise OperationRefused("INVALID_ARGUMENT", {"field": "tenant"})
        from arbora.semantic_provisioning import CONTROL_GRAPH

        graph = CONTROL_GRAPH
    if method == "NlQuery":
        if "graph" in payload:
            raise OperationRefused("INVALID_ARGUMENT", {"field": "graph"})
        payload["graph"] = graph
        # The central Medulla planner is an optional composed service.  When
        # absent, preserve the existing direct EG NlQuery operation exactly;
        # Arbora never guesses NL-to-UQL semantics.  When present, the
        # federated adapter consumes only its pinned DTO and routes the
        # resulting foreign execution through the existing source catalog and
        # generated UQL client.
        planner = context.services.get("nl_federation_planner")
        if planner is not None:
            from arbora.api.ops.query_federation import dispatch_federated_nl
            from arbora.security.anonymous import client_scope

            async def send_uql(uql_params: Mapping[str, Any]) -> Any:
                # Foreign reads may await several connector pages.  Recheck
                # the same session immediately before the correlated native
                # query so an expiry/revocation during that wait cannot reuse
                # the initial admission.
                if await caller_dispatch_graph(context) != graph:
                    raise OperationRefused("UNAUTHENTICATED")
                with client_scope(
                    context.client, claim_values(context.caller.engine_claims)
                ):
                    return await send_by_id(
                        context.client,
                        "Uql",
                        dict(uql_params),
                        graph,
                        idempotency_key=context.idempotency_key,
                    )

            return await dispatch_federated_nl(
                planner=planner,
                text=payload["text"],
                graph=graph,
                context=context,
                send_uql=send_uql,
            )
    try:
        return await send_by_id(
            context.client,
            method,
            payload,
            graph,
            idempotency_key=context.idempotency_key,
        )
    except ValueError as exc:
        field = _invalid_request_field(exc)
        if field is None:
            raise
        # The client refused to build the request: the caller's params do not
        # decode as the engine's typed request. A caller fault, never INTERNAL.
        raise OperationRefused(
            "INVALID_ARGUMENT", {"field": field, "reason": "request_invalid"}
        ) from exc
    except EngineResponseError as exc:
        if method == "NlQuery" and exc.code == _NL_PLANNER_UNCONFIGURED:
            # The engine has no planner composed: the one UNAVAILABLE refusal,
            # with no second code and no local fallback.
            raise OperationRefused(
                "UNAVAILABLE",
                {
                    "reason": "the engine has no NL planner: MEDULLA_NL_ENDPOINT is "
                    "not set; retrieval.search finds text without one"
                },
            ) from exc
        raise


_INVALID_REQUEST = re.compile(
    r"is not a valid engine request:.*?(?:missing|unknown|duplicate) field `([A-Za-z0-9_]{1,64})`"
)


def _invalid_request_field(exc: ValueError) -> str | None:
    """The field the engine client named when it refused to build a request.

    ``None`` when the error is not that refusal, so any other ``ValueError`` still
    surfaces as the fault it is.
    """
    text = str(exc)
    if "is not a valid engine request" not in text:
        return None
    found = _INVALID_REQUEST.search(text)
    return found.group(1) if found else "params"


def build_operation_runtime(
    *,
    pool: EpistemicClientPool,
    graph: str,
    connect_context: Callable[[str], ClientContext],
    service_scopes: frozenset[str],
    service_principal: str,
    service_claims: ServiceClaims,
    check_access: SubjectCheck = deny_subject_access,
    eg_dispatch: Callable[[Any, Any, Any], Any] = dispatch_eg_method,
    bindings: Mapping[str, Any] | None = None,
) -> BoundOperationRuntime:
    """Assemble the real caller/service client factories and EG dispatch port."""

    client_factory = build_client_factory(
        pool, graph=graph, connect_context=connect_context
    )

    async def verify_bound_caller(caller: RequestCaller) -> RequestCaller:
        current = await verify_current_from_session(caller)
        if _session_graph(current.session) != graph:
            raise SessionRequiredError("caller graph differs from the runtime graph")
        return current

    async def dispatch_bound_method(
        binding: Any, params: Mapping[str, Any], context: ExecutionContext
    ) -> Any:
        if _session_graph(context.caller.session) != graph:
            raise OperationRefused("UNAUTHENTICATED")
        return await eg_dispatch(binding, params, context)

    return BoundOperationRuntime(
        caller_client=client_factory,
        verify_current=verify_bound_caller,
        service_client=client_factory,
        service_claims=service_claims,
        check_access=check_access,
        eg_dispatch=dispatch_bound_method,
        service_scopes=service_scopes,
        service_principal=service_principal,
        bindings=bindings,
    )


def _seeded_gate_reader(gate_send: Any, seeds: Any, registry: Any) -> Any:
    """Read the gates; the host seeds its own tenant and shares ``seeds`` with it."""
    from arbora.api.invoke.approval_seeding import TenantSeeds
    from arbora.api.invoke.gate_class import engine_gate_reader

    seeds = seeds or TenantSeeds(gate_send, registry)
    return engine_gate_reader(gate_send, seeds.ensure)


def build_invoke_services(
    *,
    registry: Registry,
    runtime: BoundOperationRuntime,
    plans: EgPlanStore,
    policy_gate: PolicyGate,
    process_audit: ProcessAudit,
    config: RuntimeConfig,
    gate_send: Any = None,
    seeds: Any = None,
    admission_sources: tuple[Any, Any] = (None, None),
    **changes: Any,
) -> InvokeServices:
    """Wire the real EG audit adapter (ARBORA-HOST-R024.1); no fake audit sink.

    ``process_audit`` writes each entry as arbora itself and need not share a
    graph with the operation data.
    """

    # ARBORA-OPS-R918.27: a client of arbora itself among the approval clients stops the start.
    check_approval_clients(config)
    check_person_clients(config)
    audit = EgAuditAdapter(process_audit)
    if gate_send is not None:
        reader = _seeded_gate_reader(gate_send, seeds, registry)
        changes = {"gate_reader": reader, **changes}
    # ARBORA-OPS-R009.6: the operator hooks are validated against the registry
    # here; an invalid configuration stops the host start (``hook_invalid``).
    changes.setdefault("hooks", load_hooks(registry))
    # ARBORA-OPS-R867.3: the operator's standing authorizations; invalid stops the start.
    from arbora.api.invoke.standing_authorization import load_standing_authorizations

    changes.setdefault("standing", load_standing_authorizations(registry))
    # ARBORA-FLEET-R034.2: the admission limits come from config.json; an
    # invalid value stops the host start rather than weakening the gate.
    changes.setdefault(
        "admission",
        _admission_gate_from_config(
            gate_send, changes.get("bindings"), admission_sources
        ),
    )
    return InvokeServices(
        registry=registry,
        runtime=runtime,
        plans=plans,
        policy_gate=policy_gate,
        audit_preflight=audit.preflight,
        audit_write=audit.write,
        config=config,
        **changes,
    )


def _admission_gate_from_config(
    gate_send: Any = None,
    bindings: Any = None,
    sources: tuple[Any, Any] = (None, None),
) -> Any:
    from arbora.api.domain.fleet.admission import (
        AdmissionGate,
        CatalogDeclarations,
        CatalogGrants,
    )
    from arbora.api.domain.fleet.admission_policy import AdmissionConfig
    from arbora.core.settings import platform_config_file, read_config_document

    path = platform_config_file("config.json")
    document = read_config_document(path) if path.is_file() else {}
    from arbora.api.domain.fleet.engine_admission import engine_port

    grants, declarations = sources
    # ARBORA-FLEET-R034.8: auto-bind catalog sources when a fleet gateway is present.
    if grants is None or declarations is None:
        if isinstance(bindings, dict) and "fleet_gateway" in bindings:
            grants = grants or CatalogGrants()
            declarations = declarations or CatalogDeclarations()
    return AdmissionGate(
        AdmissionConfig.from_document(document),
        port=engine_port(gate_send, bindings),
        grants=grants,
        declarations=declarations,
    )


def build_outbox_consumers(send: Any, notifier: Any) -> tuple[Any, ...]:
    """The outbox consumers the serving process ticks (R855.3.1, R918.6).

    ``send(method, params)`` is the bound service engine client; each consumer
    reads one topic and notifies through ``notifier``. The engine holds each
    cursor, so the process keeps no state between ticks.
    """
    from arbora.api.domain.fleet.approval_notifier import (
        APPROVALS_TOPIC,
        approval_handler,
        role_holders,
    )
    from arbora.api.domain.fleet.outbox_consumer import (
        TRUST_FLAG_TOPIC,
        OutboxConsumer,
        trust_flag_handler,
    )

    return (
        OutboxConsumer(
            TRUST_FLAG_TOPIC,
            "arbora-trust-flags",
            trust_flag_handler(send, notifier),
            "catalog_trust_flag_unavailable",
        ),
        OutboxConsumer(
            APPROVALS_TOPIC,
            "arbora-approvals",
            approval_handler(role_holders(send), notifier),
            "approvals_pending_unavailable",
        ),
    )
