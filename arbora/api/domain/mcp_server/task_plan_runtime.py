"""Compose a model proposal with EG admission and AU's existing run loop."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import replace
from importlib import import_module
from typing import Any

from meristem.graph.run_clock import ClockedModel, RunClock, place_of
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_ai import Agent
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage, UsageLimits

from arbora.api.domain.agent_host.graph_plan import plan_of_graph, proposal_of_graph
from arbora.api.invoke.bootstrap import caller_dispatch_graph
from arbora.api.invoke.executor import execution_context
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.pipeline_authority import authorize
from arbora.api.mcp.caller import caller_from_session
from arbora.core.claims import claim_values
from arbora.core.run_bounds import lower
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.run_graph import RunGraph
from arbora.security.operation_result import OpError


class ProposedTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task_id: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1)
    depends_on: list[str] = Field(default_factory=list)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tasks: list[ProposedTask] = Field(min_length=1)
    output_task_id: str = Field(min_length=1, max_length=128)


#: The planner asks for text that is the plan's JSON object. The plan's own schema is
#: in the request, so every id (``task_id``, ``depends_on`` items, ``output_task_id``)
#: is a string; nothing coerces another type to text (ARBORA-A2A-R026).
PLANNER_INSTRUCTIONS = (
    "Return only a JSON object with tasks and output_task_id. Each task has task_id, "
    "prompt, depends_on. Produce a finite dependency DAG, all tasks contributing to the "
    "output. Do not include authority, budgets, policy or limits. Every id is a JSON "
    "string. The object must satisfy this JSON schema: "
    + json.dumps(Proposal.model_json_schema(), sort_keys=True, separators=(",", ":"))
)


def _contracts() -> tuple[Any, Any]:
    try:
        au = import_module("meristem.graph")
        eg = import_module("medulla.generated.coordination")
        models = import_module("medulla.generated.models")
        if not all(
            hasattr(au, name)
            for name in ("DependencyPlan", "RunTask", "RunPlanFailure", "RunFailed")
        ):
            raise ImportError("AU dependency runtime")
        if not all(
            name in au.RunPlan.__dataclass_fields__
            for name in ("initial_usage", "initial_elapsed_seconds")
        ):
            raise ImportError("AU initial consumption accounting")
        if (
            "task_plan" not in models.CurrentPlanSnapshot.model_fields
            or "task_plan_proposal" not in models.PublishCurrentPlanRequest.model_fields
        ):
            raise ImportError("EG executable publication")
        for name in (
            "send_publish_current_plan",
            "decode_publish_current_plan",
            "send_get_current_plan",
            "decode_get_current_plan",
        ):
            if not callable(getattr(eg, name, None)):
                raise ImportError(name)
    except (ImportError, AttributeError) as exc:
        raise OperationRefused(
            "UPGRADE_REQUIRED", {"capability": "admitted_task_plan_runtime"}
        ) from exc
    return au, eg


async def admit(host: Any, caller: Any, op_id: str) -> Any:
    op = host.services.registry.get(op_id)
    if op is None:
        raise OperationRefused("UPGRADE_REQUIRED", {"operation": op_id})
    verdict = await authorize(op, {}, caller, host.services, None)
    if isinstance(verdict, OpError):
        raise OperationRefused(verdict.code, verdict.details)
    return op


async def _sent_by_the_holder(
    owner: Any, send: Any, client: Any, payload: dict[str, Any]
) -> Any:
    """Send the plan as the worker that holds the run, or as the process's own run."""
    if owner.worker is not None:
        return await owner.worker.record(send, payload)
    return await send(client, {"request": payload}, owner.owner_graph)


async def _publish(
    host: Any, caller: Any, owner: Any, plan: Any, proposal: Any, eg: Any
) -> Any:
    publish = "eg.coordination.PublishCurrentPlan"
    read = "eg.coordination.GetCurrentPlan"
    op = await admit(host, caller, publish)
    await admit(host, caller, read)
    now = int(time.time() * 1000)
    lease_expires_at_ms = owner.claim.get("lease_expires_at_ms")
    if type(lease_expires_at_ms) is not int or lease_expires_at_ms <= now:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "native task-plan lease unavailable"}
        )
    # The time of the run is no bound here: a run that waits is open for longer.
    expires_at_ms = lease_expires_at_ms
    snapshot = {
        "run_id": owner.run_id,
        "revision": 0,
        "observed_at_ms": now,
        "expires_at_ms": expires_at_ms,
        "items": [],
        "task_plan": claim_values(plan),
    }
    payload = {
        "tenant": caller.tenant,
        "worker_id": owner.claim["lease_holder_ref"],
        "lease_epoch": owner.claim["lease_epoch"],
        "fencing_token": owner.claim["fencing_token"],
        "idempotency_key": f"task-plan:{owner.run_id}:{plan['plan_digest']}",
        "snapshot": snapshot,
        "task_plan_proposal": proposal,
    }
    # One immutable attempt payload. Do not regenerate timestamps on retry.
    async with execution_context(op, caller, host.services.runtime) as context:
        # Revalidate the same caller, but route to the graph that admitted the
        # native owner. The EG client retains all caller graph capability checks.
        await caller_dispatch_graph(context)
        graph = owner.owner_graph
        if not isinstance(graph, str) or not graph or graph != graph.strip():
            raise OperationRefused("UNAVAILABLE", {"capability": "native_owner_graph"})
        existing = eg.decode_get_current_plan(
            await eg.send_get_current_plan(
                context.client, {"run_id": owner.run_id, "tenant": caller.tenant}, graph
            )
        )
        await admit(host, caller, publish)
        snapshot["revision"] = _publication_revision(
            existing, owner.run_id, snapshot["task_plan"]
        )
        receipt = eg.decode_publish_current_plan(
            await _sent_by_the_holder(
                owner, eg.send_publish_current_plan, context.client, payload
            )
        )
        await admit(host, caller, publish)
        await admit(host, caller, read)
        if receipt.run_id != owner.run_id or receipt.revision != snapshot["revision"]:
            raise OperationRefused("INVALID_TASK_PLAN_RECEIPT")
        stored = eg.decode_get_current_plan(
            await eg.send_get_current_plan(
                context.client, {"run_id": owner.run_id, "tenant": caller.tenant}, graph
            )
        )
        await admit(host, caller, read)
        return _verified_readback(stored, owner.run_id, snapshot["task_plan"], receipt)


def _is_plan(stored: BaseModel | None, plan: Any) -> bool:
    """Whether the engine holds exactly ``plan``.

    The engine's reader names every field of its contract, also those that the plan leaves
    out, so both sides are compared as that contract reads them.
    """
    return stored is not None and stored == type(stored).model_validate(plan)


def _publication_revision(existing: Any, run_id: str, plan: Any) -> Any:
    """Advance scaffolds, but never reconstruct an immutable publication retry."""
    if existing is None:
        return 0
    previous = existing.model_dump(mode="json")
    if previous["run_id"] != run_id:
        raise OperationRefused("INVALID_TASK_PLAN_RECEIPT")
    if previous.get("task_plan") is not None:
        if not _is_plan(existing.task_plan, plan):
            raise OperationRefused("TASK_PLAN_CONFLICT")
        raise OperationRefused("TASK_PLAN_RETRY_REQUIRES_ORIGINAL_PUBLICATION")
    return previous["revision"] + 1


def _verified_readback(stored: Any, run_id: str, plan: Any, receipt: Any) -> Any:
    """Execution requires the published content at or beyond its receipt revision."""
    if stored is None:
        raise OperationRefused("INVALID_TASK_PLAN_RECEIPT")
    if (
        stored.run_id != run_id
        or stored.revision < receipt.revision
        or not _is_plan(stored.task_plan, plan)
    ):
        raise OperationRefused("INVALID_TASK_PLAN_RECEIPT")
    return plan


def _unique_proposal_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate proposal key")
        value[key] = item
    return value


def _validated_proposal(output: str) -> dict[str, Any]:
    try:
        return Proposal.model_validate(
            json.loads(output, object_pairs_hook=_unique_proposal_fields)
        ).model_dump()
    except ValidationError as invalid:
        # Field paths only: the model's values never reach the refusal (R026).
        paths = sorted(
            ".".join(str(part) for part in e["loc"]) for e in invalid.errors()
        )
        raise OperationRefused("TASK_PLAN_INVALID", {"fields": paths}) from None


def _decode_proposal(output: str) -> dict[str, Any]:
    """Bound untrusted model output and reject duplicate keys before validation."""
    if len(output.encode("utf-8")) > 524288:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "task_plan"})
    return _validated_proposal(output)


def _planning_limits(config: Any, budget: Any) -> tuple[int | None, int | None]:
    """Reserve a model request without expanding the caller or operator budgets."""
    requests = lower(config.request_limit, budget.request_limit)
    tokens = lower(config.total_tokens_limit, budget.total_tokens_limit)
    if requests is not None and requests < 2:
        raise OperationRefused("BUDGET_EXHAUSTED")
    return requests, tokens


def _worked(clock: RunClock, started: float) -> float:
    """The seconds of planning, without the time in which it only waited for a place."""
    return time.monotonic() - started - clock.held_s


def _planner_settings(tokens: int | None) -> ModelSettings:
    """Without a token bound the model's own limit of one answer counts."""
    return ModelSettings() if tokens is None else ModelSettings(max_tokens=tokens)


def _require_fit(owner: Any, base: Any, config: Any, steps: int) -> None:
    """End a run whose plan has more steps than the operator allows."""
    most = lower(config.max_steps, base.stop.max_steps)
    if steps > most:
        detail = f"the plan has {steps} steps, and the operator allows {most}"
        raise owner.end(RunEnded(RunEnd.PLAN_TOO_LONG, detail=detail))


def _admitting_host(request: Any, owner: Any, current: Callable[[Any], Any]) -> Any:
    """The host that admits the plan of ``owner``; only the live scope of the run has one."""
    if current(request) is not owner or owner is None:
        raise OperationRefused("UNAVAILABLE", {"capability": "task_plan"})
    host = owner.hosted_invocation
    if host.task_plan_config is None:
        raise OperationRefused("UNAVAILABLE", {"capability": "task_plan"})
    return host


async def admitted_graph_plan(
    request: Any,
    base: Any,
    owner: Any,
    graph: RunGraph,
    *,
    current_native_run: Callable[[Any], Any],
) -> Any:
    """The plan of a run whose graph is fixed: the engine admits it, and no model plans."""
    _au, eg = _contracts()
    host = _admitting_host(request, owner, current_native_run)
    config = host.task_plan_config
    caller = caller_from_session(owner.session, credential_kind="session")
    await admit(host, caller, "agents.run")
    _require_fit(owner, base, config, len(graph.steps))
    proposal = proposal_of_graph(graph)
    plan = await host.evaluate_task_plan(caller, f"task-plan:{owner.run_id}", proposal)
    bounded = {**proposal, **config.engine_bounds(len(graph.steps))}
    canonical = await _publish(host, caller, owner, plan, bounded, eg)
    current_native_run(request)
    await admit(host, caller, "agents.run")
    return plan_of_graph(base, graph, canonical)


async def admitted_run_plan(
    request: Any,
    base: Any,
    owner: Any,
    *,
    current_native_run: Callable[[Any], Any],
    resolve_model: Callable[[str], Any],
) -> Any:
    """Only the private host scope may enable this execution path.

    The run that calls it passes its own native-run reader and model provider.
    """
    au, eg = _contracts()
    current = current_native_run(request)
    if current is None or current is not owner:
        raise OperationRefused("UNAVAILABLE", {"capability": "task_plan"})
    owner = current
    host = owner.hosted_invocation
    config = host.task_plan_config
    if config is None:
        raise OperationRefused("UNAVAILABLE", {"capability": "task_plan"})
    caller = caller_from_session(owner.session, credential_kind="session")
    await admit(host, caller, "agents.run")
    requests, tokens = _planning_limits(config, base.budget)
    started = time.monotonic()
    timeout = lower(config.timeout_seconds, base.budget.timeout_seconds)
    clock = RunClock(max_held_s=base.budget.max_held_seconds)
    measured_usage = None
    try:
        async with clock.limited(asyncio.timeout(timeout)):
            model, place = place_of(resolve_model(base.model))
            # Text output, no tools/toolsets or structured-output tools, no retries.
            planner = Agent(
                ClockedModel(model, clock, place),
                output_type=str,
                retries=0,
                instructions=PLANNER_INSTRUCTIONS,
                model_settings=_planner_settings(tokens),
            )
            result = await planner.run(
                request.task,
                usage_limits=UsageLimits(
                    request_limit=1, tool_calls_limit=0, total_tokens_limit=tokens
                ),
            )
            measured_usage = usage = result.usage
            owner.planning_usage.update(
                {
                    key: int(getattr(usage, key, 0))
                    for key in (
                        "requests",
                        "tool_calls",
                        "input_tokens",
                        "output_tokens",
                        "total_tokens",
                    )
                }
            )
            proposal = _decode_proposal(result.output)
            _require_fit(owner, base, config, len(proposal["tasks"]))
            if tokens is not None and owner.planning_usage["total_tokens"] >= tokens:
                raise OperationRefused("BUDGET_EXHAUSTED")
            plan = await host.evaluate_task_plan(
                caller, f"task-plan:{owner.run_id}", proposal
            )
            bounded_proposal = {
                **proposal,
                **config.engine_bounds(len(proposal["tasks"])),
            }
            canonical = await _publish(host, caller, owner, plan, bounded_proposal, eg)
            current_native_run(request)
            await admit(host, caller, "agents.run")
        budget = replace(
            base.budget,
            request_limit=requests,
            total_tokens_limit=tokens,
            timeout_seconds=timeout,
            max_concurrent_requests=min(
                base.budget.max_concurrent_requests, config.max_concurrency
            ),
        )
        return replace(
            base,
            steps=(),
            budget=budget,
            initial_usage=RunUsage(
                requests=owner.planning_usage.get("requests", 0),
                tool_calls=owner.planning_usage.get("tool_calls", 0),
                input_tokens=owner.planning_usage.get("input_tokens", 0),
                output_tokens=owner.planning_usage.get("output_tokens", 0),
            ),
            initial_elapsed_seconds=_worked(clock, started),
            stop=replace(
                base.stop, max_steps=lower(config.max_steps, base.stop.max_steps)
            ),
            dependency_plan=au.DependencyPlan(
                tasks=tuple(
                    au.RunTask(
                        task_id=t["task_id"],
                        prompt=t["prompt"],
                        depends_on=tuple(t["depends_on"]),
                    )
                    for t in canonical["tasks"]
                ),
                output_task_id=canonical["output_task_id"],
                max_concurrency=canonical["max_concurrency"],
                plan_id=canonical["plan_digest"],
            ),
        )
    except BaseException as error:
        if measured_usage is None:
            raise
        raise au.RunPlanFailure(
            error,
            initial_usage=measured_usage,
            initial_elapsed_seconds=_worked(clock, started),
        ) from error
