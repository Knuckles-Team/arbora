"""Ask the engine for the plan of explicit tasks, and run it with the caller's own ports.

Arbora never plans: the plan is the engine's ``Decide``/``TaskPlan`` decision over tasks
that the caller of :func:`decide_task_plan` names (MEDULLA-CQ-ORCH-R001). The receipt is
checked against the request and the verified principal before anything uses the plan, and
a refusal of the engine is passed on unchanged.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.policy import policy_guard
from arbora.api.ops.ports import port_of

#: The engine release that serves ``TaskPlan`` (ARBORA-RELEASE-R003.4.3).
TASK_PLAN_ENGINE_RELEASE = "medulla>=2.27.5"


@dataclass(frozen=True)
class TaskPlanEngine:
    """The engine's task-plan surface, bound to one authenticated client."""

    build_request: Callable[..., dict[str, Any]]
    decide: Callable[[dict[str, Any]], Awaitable[Any]]
    verify: Callable[..., dict[str, Any]]


def engine_task_plan(client: Any, graph: str | None = None) -> TaskPlanEngine:
    """Bind the engine facade's task-plan helpers to ``client``.

    Refuses with ``UNAVAILABLE`` when the installed engine predates TaskPlan.
    """
    import importlib

    try:
        facade = importlib.import_module("medulla.decision_client")
        DecisionClient = facade.DecisionClient
        task_plan_request = facade.task_plan_request
        verify_task_plan_receipt = facade.verify_task_plan_receipt
    except (ImportError, AttributeError) as exc:
        raise OperationRefused(
            "UNAVAILABLE",
            {
                "reason": "the engine does not serve TaskPlan decisions",
                "requires": TASK_PLAN_ENGINE_RELEASE,
                "spec": "MEDULLA-CQ-ORCH-R001",
            },
        ) from exc
    decisions = DecisionClient(client, graph)

    return TaskPlanEngine(
        build_request=task_plan_request,
        decide=decisions.decide,
        verify=verify_task_plan_receipt,
    )


def _single_record(batch: Any) -> Mapping[str, Any]:
    records = batch.get("records") if isinstance(batch, Mapping) else None
    if not isinstance(records, list) or len(records) != 1:
        raise OperationRefused(
            "RECEIPT_MISMATCH", {"reason": "expected exactly one decision record"}
        )
    record = records[0]
    if not isinstance(record, Mapping):
        raise OperationRefused("RECEIPT_MISMATCH", {"reason": "malformed record"})
    return record


async def decide_task_plan(
    engine: TaskPlanEngine,
    proposal: Mapping[str, Any],
    *,
    tenant: str,
    principal: str,
    feature_schema: Mapping[str, Any],
    question_id: str,
) -> tuple[dict[str, Any], Mapping[str, Any]]:
    """Ask the engine for the plan and verify its receipt; return plan + record.

    Engine refusals propagate unchanged. A proposal the engine facade rejects
    locally is ``INVALID_ARGUMENT`` with the facade's message.
    """
    try:
        request = engine.build_request(
            tenant, question_id, dict(proposal), dict(feature_schema)
        )
    except ValueError as exc:
        raise OperationRefused("INVALID_ARGUMENT", {"message": str(exc)}) from exc
    with policy_guard():
        answered = await engine.decide(request)
    record = _single_record(answered)
    try:
        plan = engine.verify(record, request, expected_principal=principal)
    except ValueError as exc:
        raise OperationRefused("RECEIPT_MISMATCH", {"message": str(exc)}) from exc
    return dict(plan), record


class LateStepInvoke:
    """The served invoke pipeline, bound once the invocation services exist."""

    def __init__(self) -> None:
        self._services: Any = None

    def bind(self, services: Any) -> None:
        if self._services is not None:
            raise RuntimeError("the step invoke pipeline is already bound")
        self._services = services

    async def __call__(
        self, op_id: str, params: Mapping[str, Any], caller: Any, key: str
    ) -> Any:
        from arbora.api.invoke.pipeline import invoke
        from arbora.api.registry import Surface

        if self._services is None:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the invoke pipeline is not bound"}
            )
        return await invoke(
            op_id,
            params,
            caller,
            Surface.MCP,
            services=self._services,
            idempotency_key=key,
        )


def _plan_model(context: Any) -> Any:
    model = context.services.get("task_plan_model")
    if model is not None:
        return model
    settings = port_of(context, "run_settings")
    config = context.services["config"]
    model_id = settings.run_config(config).get("agent_model")
    if not model_id:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "no agent model is configured for task plans"}
        )
    return settings.resolve_model(model_id, context=context)


async def _feature_schema(context: Any, tenant: str) -> Mapping[str, Any]:
    """The tenant's published task-plan schema pin (ARBORA-RELEASE-R003.4.4).

    Read-only: the server lifespan publishes the pin under the process
    authority, and a request never publishes it.
    """
    fixed = context.services.get("task_plan_feature_schema")
    if isinstance(fixed, Mapping):
        return fixed
    from arbora.api.task_plan_schema import published_pin

    return published_pin(context.services.get("task_plan_schema_pins"), tenant)


__all__ = [
    "TASK_PLAN_ENGINE_RELEASE",
    "LateStepInvoke",
    "TaskPlanEngine",
    "decide_task_plan",
    "engine_task_plan",
]
