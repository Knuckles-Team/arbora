"""Native swarm supervisory plane (CONCEPT:MERISTEM-OS.safety.ontological-guardrail).

CONCEPT:MERISTEM-OS.state.fleet-supervisory-plane-at — Fleet supervisory plane at scale — SQL
aggregation, paginated and filtered session queries, and desired-state pause and kill
reconciliation across hosts

A single pane of glass over the running fleet, exposed through the API gateway —
no separate supervisor service. Everything here surfaces state the ecosystem
*already* maintains:

* **topology / health** — the durable session registry and goal registry in
  :mod:`meristem.core.sessions` (per-host SQLite by default, the shared
  Postgres state store when ``state_db_uri`` is set —
  CONCEPT:MERISTEM-OS.state.unified-durable-state-externalization).
  Aggregations run in SQL (``COUNT``/``GROUP BY``) and listings are paginated
  + status-filterable, so the handlers stay O(page), not O(fleet)
  (CONCEPT:MERISTEM-OS.state.fleet-supervisory-plane-at).
* **pause / kill** — emergency containment as *desired-state writes*: targets
  local to this gateway are cancelled in-process (fast path) and finalized;
  sessions owned by another host get ``pause_requested``/``kill_requested``,
  which the owning host's goal loop reconciles on its next tick
  (CONCEPT:MERISTEM-OS.state.fleet-supervisory-plane-at).
* **approvals** — pending mutation/risk approvals stored as engine ``action.approval`` control leases,
  read and decided through the parity-covered ``graph_query`` / ``graph_governance``
  tools.

These handlers are plain Starlette callables mounted by the gateway; the
``overstory`` Fleet Dashboard consumes them.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse

from arbora.api.domain.fleet.catalog_machine import CatalogState
from arbora.api.errors import not_served
from arbora.core.environment import read_env
from arbora.fleet.health import (
    AuthorityNotServed,
    FleetAuthorities,
    collect_fleet_health,
    domain_sql,
    health_payload,
    mark_dependency_failure,
    with_catalog_generation,
)
from arbora.fleet.ingest_worker_unit import (
    ingest_worker_health_snapshot,
)
from arbora.gateway.state import GatewayState, gateway_of
from arbora.security.error_surface import public_error_payload

logger = logging.getLogger(__name__)

_MAX_PAGE = 1000


def catalog_serving_state(gateway: GatewayState) -> CatalogState:
    """The catalog serving state; an unbound reader is ``cold``, never ready."""
    source = gateway.catalog_state.get()
    return CatalogState.COLD if source is None else source()


def collect_health(gateway: GatewayState) -> Any:
    """One fleet health collection with the readiness flags derived from state."""
    return collect_fleet_health(
        _fleet_authorities(gateway),
        scope_resolver=_tenant_scope,
        catalog_state=catalog_serving_state(gateway),
    )


async def _health_snapshot(gateway: GatewayState) -> Any:
    """The fleet health snapshot with this replica's catalog generation published."""
    snapshot = await ingest_worker_health_snapshot(
        collect_health(gateway), gateway.ingest_worker.get()
    )
    source = gateway.catalog_generation.get()
    if source is None:
        return snapshot
    try:
        status = await source()
    except Exception as exc:  # an unreadable generation is reported, never hidden
        logger.warning("gateway boundary failed", exc_info=True)
        return mark_dependency_failure(
            snapshot, "catalog_generation", "catalog generation read", exc
        )
    return with_catalog_generation(snapshot, status)


def _connect(gateway: GatewayState) -> Any:
    connect = _fleet_authorities(gateway).connect
    if connect is None:
        raise AuthorityNotServed("session store is not served in this process")
    return connect()


def _tenant_sql(dialect: str) -> str:
    """SQL expression extracting a session's tenant from its metadata."""
    if dialect == "postgres":
        return (
            "CASE WHEN pg_input_is_valid(metadata_json, 'jsonb') "
            "THEN NULLIF(metadata_json::jsonb ->> 'tenant', '') ELSE NULL END"
        )
    return (
        "CASE WHEN json_valid(metadata_json) "
        "THEN NULLIF(json_extract(metadata_json, '$.tenant'), '') ELSE NULL END"
    )


def _tenant_scope(dialect: str) -> tuple[str, list[Any]]:
    """Return an ``(sql_predicate, params)`` restricting rows to the caller's org.

    The tenant-scoped supervisory plane (CONCEPT:MERISTEM-OS.safety.ontological-guardrail +
    OS-5.14): an org's
    caller sees only its own sessions/agents; a verified platform admin sees
    the whole fleet. Missing or tenantless identity fails closed.
    """
    exc = not_served("knowledge_graph.core.tenant_sharing", "MEDULLA-IDENTITY-R610")
    raise PermissionError("Fleet supervision authority is unavailable") from exc


def _page_params(
    request: Request, default_limit: int = 200
) -> tuple[int, int, str | None]:
    """Parse ``limit``/``offset``/``status`` query params with sane bounds."""
    params = getattr(request, "query_params", {}) or {}
    try:
        limit = max(1, min(int(params.get("limit", default_limit)), _MAX_PAGE))
    except (TypeError, ValueError):
        limit = default_limit
    try:
        offset = max(0, int(params.get("offset", 0)))
    except (TypeError, ValueError):
        offset = 0
    status = params.get("status") or None
    return limit, offset, status


def _fetch_sessions(
    gateway: GatewayState,
    status: str | None = None,
    domain: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Read a filtered, paginated page of sessions tagged with their domain."""
    conn = _connect(gateway)
    try:
        dom = domain_sql(conn.dialect)
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status = ?")
            params.append(status)
        if domain:
            where.append(f"{dom} = ?")
            params.append(domain)
        scope_sql, scope_params = _tenant_scope(conn.dialect)
        if scope_sql:
            where.append(scope_sql)
            params.extend(scope_params)
        sql = " ".join(("SELECT *,", dom, "AS domain FROM sessions"))
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY updated_at DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        cur = conn.cursor()
        cur.execute(sql, params)
        return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _multi_host_state() -> bool:
    """True when sessions may be owned by other hosts (state externalized)."""

    uri = str(read_env("STATE_DB_URI") or "")
    return uri.startswith(("postgresql://", "postgres://"))


def _fleet_authorities(gateway: GatewayState) -> FleetAuthorities:
    """The supervisory readers the gateway holds; unbound readers fail closed."""
    return gateway.fleet_authorities.get_or_build(FleetAuthorities)


async def fleet_health(request: Request) -> JSONResponse:
    """Aggregate swarm health from the shared fail-closed evidence collector."""

    snapshot = await _health_snapshot(gateway_of(request))
    return JSONResponse(
        health_payload(snapshot),
        status_code=200 if snapshot.evidence.ready else 503,
        headers={"Cache-Control": "no-store"},
    )


async def fleet_topology(request: Request) -> JSONResponse:
    """Live agent/team topology grouped by enterprise domain (paginated)."""
    gateway = gateway_of(request)
    snapshot = collect_health(gateway)
    limit, offset, status = _page_params(request)
    snapshot, rows = _topology_rows(gateway, snapshot, status, limit, offset)
    domains = _group_sessions(rows)

    # Totals come from the same SQL aggregate evidence, never from the returned
    # page. ``None`` is intentional when the authoritative read was not safe.
    total_sessions = (
        snapshot.sessions.get("total") if snapshot.sessions is not None else None
    )
    goals = snapshot.goals
    workers = snapshot.dispatch_workers
    payload = {
        "generated_at": snapshot.evidence.generated_at,
        "domains": list(domains.values())
        if snapshot.evidence.convergence_ready
        else None,
        "goals": goals,
        "dispatch_workers": workers,
        "totals": {
            "domains": len(domains) if snapshot.evidence.convergence_ready else None,
            "sessions": total_sessions,
            "dispatch_workers": len(workers) if workers is not None else None,
        },
        "page": {
            "limit": limit,
            "offset": offset,
            "returned": len(rows) if snapshot.evidence.convergence_ready else None,
        },
        "evidence": snapshot.evidence.model_dump(mode="json"),
    }
    return JSONResponse(
        payload,
        status_code=200 if snapshot.evidence.ready else 503,
        headers={"Cache-Control": "no-store"},
    )


def _topology_rows(
    gateway: GatewayState, snapshot: Any, status: str | None, limit: int, offset: int
) -> tuple[Any, list[dict[str, Any]]]:
    if not snapshot.evidence.convergence_ready:
        return snapshot, []
    try:
        return snapshot, _fetch_sessions(
            gateway, status=status, limit=limit, offset=offset
        )
    except PermissionError:
        raise
    except Exception as exc:
        logger.warning("gateway boundary failed", exc_info=True)
        failed = mark_dependency_failure(
            snapshot, "control_store", "control_store.topology_page", exc
        )
        return failed, []


def _group_sessions(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    domains: dict[str, dict[str, Any]] = {}
    for session in rows:
        domain = session["domain"]
        bucket = domains.setdefault(domain, {"domain": domain, "sessions": []})
        bucket["sessions"].append(
            {
                "id": session.get("id"),
                "status": session.get("status"),
                "background": bool(session.get("background", 0)),
                "needs_input": bool(session.get("needs_input", 0)),
                "updated_at": session.get("updated_at"),
            }
        )
    return domains


def _cancel_session_tasks(session_id: str) -> bool:
    """Arbora runs no in-process goal loops, so no local task is cancelled."""
    del session_id
    return False


async def _set_fleet_status(request: Request, new_status: str) -> JSONResponse:
    """Shared pause/kill: desired-state writes + local fast-path cancel (OS-5.18).

    Body accepts either ``{"session_ids": [...]}`` or ``{"domain": "finance"}``
    (whole-domain containment). Sessions whose goal loop runs in THIS process
    are cancelled immediately and set to the final status. With durable state
    externalized (``state_db_uri``), sessions owned by other hosts instead get
    ``pause_requested``/``kill_requested``, which the owning host's session
    loop reconciles (see ``core.sessions._desired_session_action``). Under the
    single-host SQLite default every session is local, so the final status is
    applied directly — unchanged behavior.
    """
    try:
        body = await request.json()
    except ValueError:
        body = {}

    gateway = gateway_of(request)
    target_ids = _target_session_ids(gateway, body)

    if not target_ids:
        return JSONResponse(
            {
                "status": "error",
                "message": "Provide session_ids or a domain to target.",
            },
            status_code=400,
        )

    multi_host = _multi_host_state()
    requested_status = "pause_requested" if new_status == "paused" else "kill_requested"

    affected, applied = _write_fleet_status(
        gateway, target_ids, new_status, requested_status, multi_host
    )

    return JSONResponse(
        {
            "status": "success",
            "action": new_status,
            "affected": affected,
            "applied": applied,
            "count": len(affected),
        }
    )


def _target_session_ids(gateway: GatewayState, body: dict[str, Any]) -> list[str]:
    target_ids = list(body.get("session_ids") or [])
    domain = body.get("domain")
    if domain and not target_ids:
        return [
            session["id"]
            for session in _fetch_sessions(gateway, domain=domain, limit=_MAX_PAGE)
            if session.get("id")
        ]
    return target_ids


def _write_fleet_status(
    gateway: GatewayState,
    target_ids: list[str],
    new_status: str,
    requested_status: str,
    multi_host: bool,
) -> tuple[list[str], dict[str, str]]:
    applied: dict[str, str] = {}
    conn = _connect(gateway)
    try:
        cur = conn.cursor()
        for session_id in target_ids:
            local = _cancel_session_tasks(session_id)
            status = new_status if local or not multi_host else requested_status
            cur.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?",
                (status, time.time(), session_id),
            )
            applied[session_id] = status
        conn.commit()
    finally:
        conn.close()
    return list(applied), applied


async def fleet_pause(request: Request) -> JSONResponse:
    """Pause sessions (by ids or whole domain) — sets status='paused', halts loops."""
    return await _set_fleet_status(request, "paused")


async def fleet_kill(request: Request) -> JSONResponse:
    """Cancel sessions by id or domain for blast-radius containment."""
    return await _set_fleet_status(request, "cancelled")


#: The HTTP status of a refused approval call; any other refusal answers 403.
_APPROVAL_STATUS: Mapping[str, int] = MappingProxyType(
    {
        "INVALID_ARGUMENT": 400,
        "NOT_FOUND": 409,
        "ALREADY_DECIDED": 409,
        "PLAN_EXPIRED": 409,
        "PLAN_MISMATCH": 409,
        "REVISION_CONFLICT": 409,
        "UNAVAILABLE": 503,
    }
)


async def _approval_call(
    request: Request, op_id: str, params: Mapping[str, Any], key: str | None = None
) -> Any:
    """One ``approvals.*`` operation as the verified caller of ``request``."""
    application = gateway_of(request).application()
    return await application.invoke_operation(
        op_id, params, request=request, idempotency_key=key
    )


async def fleet_approvals(request: Request) -> JSONResponse:
    """List the pending approval items the caller may see (``approvals.list``)."""

    payload: dict[str, Any] = {"status": "success", "pending": []}
    try:
        page = await _approval_call(request, "approvals.list", {"state": "pending"})
        payload["pending"] = [
            {**item, "id": item["approval_id"]} for item in page["items"]
        ]
    except Exception as exc:
        logger.warning("Fleet approval source unavailable: %s", exc, exc_info=True)
        payload["note"] = "approval_source_unavailable"
    return JSONResponse(payload)


def _refused_decision(exc: Any) -> JSONResponse:
    """The answer to a refused decision, with its code and next step."""
    status = getattr(exc, "status_code", None) or _APPROVAL_STATUS.get(exc.code, 403)
    details = dict(getattr(exc, "details", None) or {})
    return JSONResponse(
        {"status": "error", "message": exc.code, "details": details}, status_code=status
    )


async def _decide_item(request: Request, body: dict[str, Any]) -> Any:
    """Send one decision; the digest is the caller's, or that of the item as it is now."""
    approval_id = str(body.get("job_id") or body.get("approval_id"))
    decision = str(body.get("decision") or "approved")
    found = await _approval_call(request, "approvals.get", {"approval_id": approval_id})
    return await _approval_call(
        request,
        "approvals.decide",
        {
            "approval_id": approval_id,
            "decision": decision,
            "plan_digest": body.get("plan_digest") or found["item"]["plan_digest"],
            "reason": body.get("reason") or f"{decision} in the fleet view",
        },
        f"fleet-approval:{approval_id}:{decision}",
    )


async def fleet_grant_approval(request: Request) -> JSONResponse:
    """Approve or deny one item through ``approvals.decide`` as the signed-in person."""
    from arbora.api.http.auth import HTTPAuthenticationError
    from arbora.api.invoke.pipeline import OperationRefused

    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not (body.get("job_id") or body.get("approval_id")):
        return JSONResponse(
            {"status": "error", "message": "job_id is required"}, status_code=400
        )
    try:
        result = await _decide_item(request, body)
    except (HTTPAuthenticationError, OperationRefused) as exc:
        return _refused_decision(exc)
    except Exception as exc:
        logger.warning("gateway boundary failed", exc_info=True)
        return JSONResponse(public_error_payload(exc, logger=logger), status_code=500)
    return JSONResponse({"status": "success", "result": result})


async def fleet_verify_action(request: Request) -> JSONResponse:
    """Pre-execution assurance check for a proposed ActionPolicy payload.

    CONCEPT:MERISTEM-OS.governance.assurance-state-machine-verifier — the REST twin of the
    ``graph_governance action=verify_action`` MCP tool; both dispatch into the same
    ``ActionPolicy.evaluate()`` core. POST body: ``{kind, target, params, source,
    reason, actor_id}``. Read-only — runs the same deterministic role/schema/
    precondition/reference invariants ``ActionPolicy.decide()`` enforces for real,
    without writing an ``ActionDecision`` node or an approval lease, so a caller can
    validate a routing payload before proposing it for real execution.
    """
    import json

    from arbora.gateway.state import gateway_of

    try:
        body = await request.json()
    except ValueError:
        body = {}
    kind = str(body.get("kind") or "")
    if not kind:
        return JSONResponse(
            {"status": "error", "message": "kind is required"}, status_code=400
        )
    try:
        res = (
            await gateway_of(request)
            .application()
            .execute_tool(
                "graph_governance",
                action="verify_action",
                kind=kind,
                target_id=str(body.get("target") or ""),
                params_json=json.dumps(body.get("params") or {}, default=str),
                source=str(body.get("source") or "manual"),
                reason=str(body.get("reason") or ""),
                actor_id=str(body.get("actor_id") or ""),
            )
        )
        return JSONResponse({"status": "success", "result": res})
    except Exception as exc:
        logging.getLogger(__name__).debug("canonical safe error surface", exc_info=True)
        return JSONResponse(public_error_payload(exc, logger=logger), status_code=500)


async def fleet_trace(request: Request) -> JSONResponse:
    """Swarm-wide cross-agent correlation query
    (CONCEPT:MERISTEM-OS.observability.run-wide-correlation-id).

    ``GET /api/fleet/trace?correlation_id=<cid>`` returns every durable node
    stamped with that correlation id — fleet events, executed tasks, and any
    other effect that carried the id — so "what did this agent run touch?" is
    answerable from the graph instead of only from external traces.
    """
    cid = request.query_params.get("correlation_id")
    if not cid:
        return JSONResponse(
            {"status": "error", "message": "correlation_id is required"},
            status_code=400,
        )
    try:
        limit = min(int(request.query_params.get("limit", 500)), _MAX_PAGE)
    except (TypeError, ValueError):
        limit = 500
    try:
        from arbora.gateway.state import gateway_of

        rows = (
            gateway_of(request)
            .application()
            .engine()
            .query_cypher(
                "MATCH (n) WHERE n.correlation_id = $cid RETURN n LIMIT $limit",
                {"cid": cid, "limit": limit},
            )
        )
        nodes = [row.get("n") if isinstance(row, dict) else row for row in (rows or [])]
        return JSONResponse(
            {"status": "success", "correlation_id": cid, "nodes": nodes}
        )
    except Exception as exc:
        logging.getLogger(__name__).debug(
            "degrade gracefully when engine cold", exc_info=True
        )
        return JSONResponse(public_error_payload(exc, logger=logger), status_code=500)


async def fleet_touched(request: Request) -> JSONResponse:
    """Blast-radius query: which agents/events touched a resource
    (CONCEPT:MERISTEM-OS.observability.run-wide-correlation-id).

    ``GET /api/fleet/touched?resource=<id>`` returns the fleet events whose
    subject is that resource, with their correlation ids and originating
    actors — the queryable "who touched X" the supervisory plane previously
    lacked (it existed only in Langfuse traces / ad-hoc Cypher).
    """
    resource = request.query_params.get("resource")
    if not resource:
        return JSONResponse(
            {"status": "error", "message": "resource is required"}, status_code=400
        )
    try:
        from arbora.gateway.state import gateway_of

        rows = (
            gateway_of(request)
            .application()
            .engine()
            .query_cypher(
                "MATCH (e:FleetEvent) WHERE e.subject = $res "
                "RETURN e ORDER BY e.received_at DESC LIMIT $limit",
                {"res": resource, "limit": _MAX_PAGE},
            )
        )
        events = [
            row.get("e") if isinstance(row, dict) else row for row in (rows or [])
        ]
        actors = sorted(
            {e["actor_id"] for e in events if isinstance(e, dict) and e.get("actor_id")}
        )
        return JSONResponse(
            {
                "status": "success",
                "resource": resource,
                "events": events,
                "actors": actors,
            }
        )
    except Exception as exc:
        logging.getLogger(__name__).debug(
            "degrade gracefully when engine cold", exc_info=True
        )
        return JSONResponse(public_error_payload(exc, logger=logger), status_code=500)


def mount_fleet_routes(app, prefix: str = "") -> None:
    """Mount the supervisory plane onto a Starlette/FastAPI ``app``."""
    # Webhook ingress for monitoring events (CONCEPT:MERISTEM-OS.config.fleet-event-ingress) —
    # sibling module
    # so alert normalization/persistence stays out of the supervisory handlers.
    from arbora.gateway.fleet_events import fleet_events_receive

    def route(path: str, handler, methods: list[str]) -> None:
        app.add_route(prefix + path, handler, methods=methods)

    route("/fleet/health", fleet_health, ["GET"])
    route("/fleet/events", fleet_events_receive, ["POST"])
    route("/fleet/topology", fleet_topology, ["GET"])
    route("/fleet/pause", fleet_pause, ["POST"])
    route("/fleet/kill", fleet_kill, ["POST"])
    route("/fleet/approvals", fleet_approvals, ["GET"])
    route("/fleet/approvals/grant", fleet_grant_approval, ["POST"])
    route("/fleet/actions/verify", fleet_verify_action, ["POST"])
    route("/fleet/trace", fleet_trace, ["GET"])
    route("/fleet/touched", fleet_touched, ["GET"])
