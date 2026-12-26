"""Install the agent runtime's process-wide decide consumers at serving start.

Arbora owns the policy inputs the consumers need. Each install step is
guarded: a missing input logs a reason and skips that consumer. A failure here
never stops serving (ARBORA-HOST-R020, ARBORA-HOST-R021, ARBORA-HOST-R022).
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from arbora.api.errors import not_served

if TYPE_CHECKING:
    from arbora.access.action_policy import ActionPolicy

logger = logging.getLogger(__name__)


def _reason(exc: Exception) -> str:
    """The skip reason a fault carries: a refusal's message, else its text."""
    return str(getattr(exc, "message", "") or exc)


def mutation_context(session: Any, purpose_id: str) -> dict[str, Any]:
    """A best-effort ``AgentLibraryMutationContext`` for one assembly step.

    EG's admitted-context step replaces the policy fields with its own
    current owner policy digest before any durable commit or publish (see
    ``arbora.api.contracts.provisioning``); this context only has to carry the
    verified session's identity and scope, not a pre-validated policy
    decision.
    """
    actor_id = str(session.actor.actor_id)
    return {
        "request_id": secrets.randbits(63),
        "principal": actor_id,
        "caller_principal": actor_id,
        "attempt_nonce": secrets.token_hex(32),
        "tenant_id": str(session.tenant),
        "actor_scope": actor_id,
        "purpose_id": purpose_id,
        "policy_revision": str(session.policy_version),
        "policy_digest": f"sha256:{session.policy_version}",
        "policy_decision_id": "",
        "idempotency_key": secrets.token_hex(16),
        "expected_revision": None,
        "trace_id": str(session.trace_context),
        "created_at_ms": int(time.time() * 1000),
    }


def _commit_context(session: Any) -> Callable[[Mapping[str, Any]], Any]:
    """The assembler's ``commit_context`` provider, bound to ``session``."""

    async def provider(_record: Mapping[str, Any]) -> Mapping[str, Any]:
        return mutation_context(session, "agent_library.assembly_commit")

    return provider


def _publish_context(session: Any) -> Callable[[Mapping[str, Any]], Any]:
    """The assembler's ``publish_context`` provider, bound to ``session``."""

    async def provider(_graph: Mapping[str, Any]) -> Mapping[str, Any]:
        return mutation_context(session, "agent_library.assembly_publish")

    return provider


def _install_assembler(
    eg_client: Any, session: Any, engine: Any, run: Callable[[Any], Any]
) -> Any:
    raise not_served("decide.consumers.assembly", "MEDULLA-DECISION-ENGINE-R036")


def _published_templates() -> list[dict[str, Any]]:
    raise not_served("decide.topology.templates", "MEDULLA-DECISION-ENGINE-R105")


def _install_topology(assembler: Any, run: Callable[[Any], Any]) -> None:
    raise not_served("decide.consumers.topology", "MEDULLA-DECISION-ENGINE-R036")


async def _search_agent_cards(eg_client: Any, session: Any) -> Any:
    """Search the session's graph for registered A2A agent cards through EG."""
    import importlib

    component = importlib.import_module("medulla.generated.agent_component")
    storage = importlib.import_module("medulla.generated.storage")
    graph = str(getattr(session, "graph", "")).strip()
    if not graph:
        raise LookupError("the verified session is not bound to a graph")
    request = component.AgentComponentSearchRequest(
        tenant_id=session.tenant,
        kinds=[component.AgentComponentKind.A2A_AGENT_CARD],
        limit=64,
        cursor=None,
    )
    return await storage.send_agent_component_search(eg_client, request, graph)


def _capability_search(eg_client: Any, session: Any) -> Callable[[Sequence[str]], Any]:
    """The planner's reuse lookup: registered A2A agent cards, served from EG."""

    async def lookup(_task_iris: Sequence[str]) -> list[dict[str, Any]]:
        try:
            result = await _search_agent_cards(eg_client, session)
        except Exception as exc:
            logger.warning("capability search unavailable: %s", exc, exc_info=True)
            return []
        rows = getattr(result, "components", None)
        if rows is None:
            rows = result if isinstance(result, Sequence) else []
        hits: list[dict[str, Any]] = []
        for row in rows:
            component_id = (
                row.get("component_id")
                if isinstance(row, Mapping)
                else getattr(row, "component_id", None)
            )
            if component_id:
                hits.append({"kind": "a2a_agent", "id": str(component_id)})
        return hits

    return lookup


def _guardrail_source(policy: ActionPolicy) -> Callable[[Sequence[str]], Any]:
    """The planner's policy rules: one side-effect-free AU action-policy
    verdict per task (never raises; fails closed -- MERISTEM-CONTROL-R017)."""
    from arbora.access.action_policy import ActionRequest

    async def lookup(tasks: Sequence[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for task in tasks:
            decision = policy.evaluate(
                ActionRequest(kind="agent_execute", target=task, source="task_planner")
            )
            rows.append(
                {
                    "id": f"action-policy:{task}",
                    "requirement": "MERISTEM-CONTROL-R017",
                    "rule": f"{decision.decision} at tier {decision.tier} "
                    f"({decision.reason})",
                }
            )
        return rows

    return lookup


def _workflow_lookup(
    client_factory: Callable[[], Any], session: Any
) -> Callable[[Sequence[str]], Any]:
    """The planner's compiled-workflow lookup: the engine ``WorkflowRegistry`` read.

    The engine client is built on the first lookup, once (ARBORA-HOST-R022.1).
    """
    from arbora.api.domain.mcp_server.workflow_registry import workflow_lookup

    return workflow_lookup(client_factory, str(getattr(session, "graph", "")))


def _install_workflow_lookup(
    client_for_session: Callable[[Any], Any], session: Any
) -> bool:
    """Build the lookup without reading the registry or creating a client."""
    try:
        _workflow_lookup(lambda: client_for_session(session), session)
    except Exception as exc:
        logger.warning(
            "workflow lookup install skipped: %s", _reason(exc), exc_info=True
        )
        return False
    return True


def _install_planner(
    assembler: Any,
    run: Callable[[Any], Any],
    eg_client: Any,
    session: Any,
    engine: Any,
) -> None:
    """Bind the served task planner to the engine's ``TaskPlan`` decision.

    Arbora holds no planner (MEDULLA-CQ-ORCH-R001). A run of several agents asks the
    engine for each plan over the caller's own authenticated client and
    verifies the receipt before running it (ARBORA-RELEASE-R003.4.1). This
    step only proves the installed engine facade serves ``TaskPlan``; an engine
    release without it refuses here, so the consumer is logged as skipped.
    """
    from arbora.api.ops.plans import engine_task_plan

    engine_task_plan(eg_client)


def _ontology_provider(eg_client: Any) -> Any:
    sparql = getattr(eg_client, "sparql", None)
    if not callable(sparql):
        return None
    raise not_served(
        "knowledge_graph.virtual_graph.ontology", "MEDULLA-UNIFIED-DATA-PLANE-R037"
    )


def _install_cross_source(eg_client: Any) -> bool:
    raise not_served(
        "knowledge_graph.virtual_graph.federation", "MEDULLA-UNIFIED-DATA-PLANE-R037"
    )


def install_decide_consumers(
    client_for_session: Callable[[Any], Any],
    session: Any,
    engine: Any,
    *,
    run: Callable[[Any], Any] = asyncio.run,
) -> dict[str, bool]:
    """Install the assembler, topology asker, task planner and cross-source
    report.

    Returns which consumers were installed. Each step logs and skips on fault.
    """
    installed = {
        "assembler": False,
        "topology": False,
        "task_planner": False,
        "cross_source": False,
        "workflow_lookup": False,
    }
    assembler = None
    try:
        eg_client = client_for_session(session) if session is not None else None
    except Exception as exc:
        logger.warning(
            "decide consumers skipped: no engine client: %s", exc, exc_info=True
        )
        return installed
    if eg_client is None:
        logger.info("decide consumers skipped: no engine client or session")
        return installed
    try:
        assembler = _install_assembler(eg_client, session, engine, run)
        installed["assembler"] = True
    except Exception as exc:
        logger.warning("assembler install skipped: %s", _reason(exc), exc_info=True)
    if assembler is not None:
        try:
            _install_topology(assembler, run)
            installed["topology"] = True
        except Exception as exc:
            logger.warning(
                "topology asker install skipped: %s", _reason(exc), exc_info=True
            )
        try:
            _install_planner(assembler, run, eg_client, session, engine)
            installed["task_planner"] = True
        except Exception as exc:
            logger.warning(
                "task planner install skipped: %s", _reason(exc), exc_info=True
            )
    installed["workflow_lookup"] = _install_workflow_lookup(client_for_session, session)
    try:
        installed["cross_source"] = _install_cross_source(eg_client)
    except Exception as exc:
        logger.warning("cross-source install skipped: %s", _reason(exc), exc_info=True)
    return installed


__all__ = ["install_decide_consumers"]
