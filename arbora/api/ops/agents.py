"""Governed agent, durable A2A task, and RLM operation declarations."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import replace
from operator import methodcaller
from types import MappingProxyType
from typing import Any, Literal, NamedTuple

from pydantic import Field, TypeAdapter, ValidationError, field_validator

from arbora.api.contracts.provisioning_capacity import ProvisionRequest
from arbora.api.contracts.running_agents import (
    WHERE_THE_RUN_ID_STANDS,
    RunControlParams,
    RunControlResult,
)
from arbora.api.domain.a2a.models import (
    TRANSITION_PAGE_LIMIT,
    A2AMessage,
    A2ARouteDecision,
)
from arbora.api.invoke.certification_gate import MAX_RUN_SKILLS, SkillRef
from arbora.api.ops._common import Params, bound_service
from arbora.api.ops.engine_calls import engine_send
from arbora.api.ops.ports import port_of
from arbora.api.registry import (
    AuditClass,
    Composite,
    Effect,
    Idempotency,
    OpSpec,
    Verb,
)
from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.core.foreign_words import ForeignWords, Unknown
from arbora.core.own_run_fields import named_own_field
from arbora.core.run_graph import GraphInvalid
from arbora.core.run_limit_fields import RUN_LIMIT_NOT_ENFORCED, named_run_limit
from arbora.core.tree_budget import TreeBudget


class WorkflowStart(Params):
    """A workflow that a person starts by its name (ARBORA-FLEET-R100.4)."""

    #: ``usecase/<id>``, the name of the prompt of a use case.
    id: str = Field(min_length=1, max_length=256, examples=["usecase/find-a-paper"])
    #: What the person says for each input step of the workflow, by the id of the step.
    inputs: dict[str, str] = Field(default_factory=dict, max_length=32)


class AgentRunParams(Params):
    message: dict[str, Any] = Field(
        examples=[
            {
                "role": "user",
                "messageId": "message-1",
                "parts": [{"kind": "text", "text": "Which services are running?"}],
            }
        ]
    )
    #: The template of a connector, ``<connector>/<prompt>``, that a person starts as an
    #: agent (ARBORA-BUILTIN-R096). Names the agent instead of ``metadata.agent_name``.
    template: str | None = Field(default=None, min_length=1, max_length=256)
    #: A workflow whose steps are done by the agents that it names. The assistant only leads
    #: it, so neither ``template`` nor ``metadata.agent_name`` goes with it.
    workflow: WorkflowStart | None = None
    #: The reference of a plan that ``agents.plan`` showed to the same person for the same
    #: words. Exactly that plan starts, or none (ARBORA-A2A-R045.5).
    plan: str | None = Field(default=None, min_length=1, max_length=128)
    #: What the run and all agents below it may use together. Without it the operator's
    #: setting holds, and without that one there is no limit (ARBORA-A2A-R043.4).
    budget: TreeBudget | None = None
    context_budget_tokens: int | None = Field(default=None, ge=256, le=1_000_000)
    #: ``false`` answers at once with the task of the run, as ``message/send`` does
    #: (ARBORA-A2A-R001.6). ``agents.tasks`` then follows, leads and stops the run.
    blocking: bool = True
    #: An assistant profile for the run (ARBORA-OPS-R897.6). Arbora forwards it
    #: in the message metadata and reads nothing of the profile: admission has
    #: already run, and the engine checks the profile-use grant.
    assistant_profile_ref: str | None = Field(
        default=None, min_length=1, max_length=256
    )
    #: Instances the run needs; allocated through the SDK provisioner before dispatch
    #: (ARBORA-FLEET-R024.6). The replay key of the allocation is the request's own.
    provision: ProvisionRequest | None = None
    #: The atomic skills the run uses. Each needs its current stored attestation before
    #: the run starts (ARBORA-OPS-R872); a missing, stale or mismatched one refuses.
    skills: list[SkillRef] = Field(default_factory=list, max_length=MAX_RUN_SKILLS)

    @field_validator("message")
    @classmethod
    def _is_a_message(cls, value: dict[str, Any]) -> dict[str, Any]:
        """A message that the run could not read is refused before anything starts."""
        A2AMessage.model_validate(value)
        return value


class TaskRefParams(Params):
    task_id: str = Field(min_length=1, max_length=80)


class TaskCancelParams(Params):
    task_id: str = Field(
        min_length=1, max_length=80, description=WHERE_THE_RUN_ID_STANDS
    )


#: ``record`` is the closed record of arbora; ``protocol`` is the task as A2A words it.
TaskView = Literal["record", "protocol"]


class TaskGetParams(TaskRefParams):
    view: TaskView = "record"
    #: These four only add to the ``protocol`` view.
    include_committed_event: bool = False
    include_transition_history: bool = False
    history_cursor: str | None = Field(default=None, min_length=1, max_length=512)
    history_limit: int = Field(
        default=TRANSITION_PAGE_LIMIT, ge=1, le=TRANSITION_PAGE_LIMIT
    )


class TaskListParams(Params):
    view: TaskView = "record"
    cursor: str | None = Field(default=None, max_length=1024)
    limit: int = Field(default=50, ge=1, le=100)


class ChildMessageParams(Params):
    conversation_target: str = Field(min_length=1, max_length=512)
    expected_revision: int = Field(ge=0)
    content: str = Field(min_length=1)


class ContinuationParams(Params):
    conversation_target: str = Field(min_length=1, max_length=512)
    history_revision: int = Field(ge=0)
    content: str = Field(min_length=1, max_length=100_000)


class RlmParams(Params):
    request: dict[str, Any]
    #: What all its model requests may use together. Without it the operator's setting
    #: holds. An agent can not name one; its own budget counts (ARBORA-A2A-R043.4).
    budget: TreeBudget | None = None


TaskState = Literal[
    "queued",
    "pending_approval",
    "active",
    "open_questions",
    #: It ended, and a person has to look at what it did (ARBORA-A2A-R039.1).
    "needs_check",
    "done",
    "failed",
]

_TASK_STATE: Mapping[str, TaskState] = MappingProxyType(
    {
        "submitted": "queued",
        "input-required": "pending_approval",
        "working": "active",
        "completed": "done",
        "failed": "failed",
        "rejected": "failed",
        "canceled": "failed",
    }
)


class MadeOf(Params):
    """The template of a connector that a run was made of, in the version it started with."""

    template_id: str = Field(min_length=1, max_length=512)
    entry_revision: int | None = Field(default=None, ge=0)
    definition_digest: str = Field(min_length=1, max_length=128)
    source_digest: str = Field(max_length=128)
    #: What the pack did not deliver, so the agent works without it.
    missing_tools: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)


class OpenQuestion(Params):
    """One question that a run waits for or left when it ended (ARBORA-A2A-R039)."""

    approval_id: str = Field(min_length=1, max_length=256)
    #: ``open`` waits for the person; ``approved`` was not sent yet.
    state: Literal["open", "approved"]
    op: str = Field(max_length=256)
    server: str = Field(max_length=256)
    tool: str = Field(max_length=256)


class CallNames(Params):
    """The operation and the connector tool of one call."""

    op: str = Field(max_length=256)
    server: str = Field(max_length=256)
    tool: str = Field(max_length=256)


class StepInGraph(Params):
    """One step of the graph that a run follows, and the agent that does it."""

    step_id: str = Field(min_length=1, max_length=256)
    label: str = Field(min_length=1, max_length=1024)
    after: list[str] = Field(default_factory=list, max_length=1_000)
    #: Empty when the run does the step itself, without any tool.
    agent_id: str | None = Field(default=None, min_length=1, max_length=256)
    #: The run of that agent; it exists from the start of the step on.
    run_id: str | None = Field(default=None, min_length=1, max_length=512)
    changes: bool = False


class FollowedGraph(Params):
    """The graph that a run follows; each step with an agent is a run of its own."""

    workflow_id: str = Field(min_length=1, max_length=256)
    #: The room of the durable record bounds a graph, long before this number.
    steps: list[StepInGraph] = Field(max_length=1_000)


class ComparedWith(Params):
    """One workflow or agent that the engine compared with a request."""

    id: str = Field(min_length=1, max_length=256)
    #: The likeness, from 0 to 1.
    score: float = Field(ge=0, le=1)


class ChoiceMade(Params):
    """Who does a request, and why (ARBORA-A2A-R045.1)."""

    way: Literal["name", "workflow", "parts", "agent", "assistant"]
    #: The workflow or the agent.
    id: str = Field(min_length=1, max_length=256)
    reason: str = Field(min_length=1, max_length=1024)
    candidates: list[ComparedWith] = Field(default_factory=list, max_length=8)
    #: How many more the engine compared.
    more: int = Field(default=0, ge=0, strict=True)
    #: The plan that the person was shown and started.
    plan: str | None = Field(default=None, min_length=1, max_length=128)


class PlanParams(Params):
    """A question how something can be done, in the words of the person."""

    question: str = Field(min_length=1, max_length=16_384)


class BudgetUsed(Params):
    """What a run and all agents below it used until now."""

    tokens: int = Field(ge=0, strict=True)
    cost: float = Field(ge=0)
    seconds: float = Field(ge=0)
    #: Requests to a model without a price; their cost is not known and not in ``cost``.
    requests_without_price: int = Field(ge=0, strict=True)


class BudgetLeft(Params):
    """The part of each limit that nobody used or holds."""

    tokens: int | None = Field(default=None, ge=0, strict=True)
    cost: float | None = Field(default=None, ge=0)
    seconds: float | None = Field(default=None, ge=0)


class BudgetShown(Params):
    """The budget of a run and of all agents below it."""

    #: ``no limit set`` for a run without a budget.
    text: str | None = Field(default=None, min_length=1, max_length=64)
    limit: TreeBudget | None = None
    #: Only one task that is read by its id says what was used.
    spent: BudgetUsed | None = None
    #: A budget is used up when the next request needs more than this.
    left: BudgetLeft | None = None
    used_up: bool | None = None


class BudgetRaise(Params):
    """A higher budget for a run that the caller started."""

    run_id: str = Field(
        min_length=1, max_length=512, description=WHERE_THE_RUN_ID_STANDS
    )
    #: The new limits. Each one is higher than the present one of the run.
    budget: TreeBudget


class BudgetRaised(Params):
    #: The run that works now; a new one when the named one had ended.
    run_id: str = Field(min_length=1, max_length=512)
    #: Its task, by which ``agents.tasks.get`` reads it.
    task_id: str = Field(min_length=1, max_length=512)
    budget: BudgetShown


class MoreChanges(Params):
    """How far a program of a run may go on with its changes."""

    run_id: str = Field(
        min_length=1, max_length=512, description=WHERE_THE_RUN_ID_STANDS
    )
    tool: str = Field(
        min_length=1, max_length=256, description="The tool of the next change."
    )
    sent: int = Field(ge=0, description="How many changes the program sent so far.")
    up_to: int = Field(ge=1, description="How many it may send in all after a yes.")


class MoreChangesAllowed(Params):
    up_to: int = Field(ge=1)


class PlanShown(Params):
    """The plan that would run for a question. Nothing of it has started.

    ``agents.run`` with the same words and with ``plan`` starts exactly this one. Without
    ``plan`` it plans anew, and a question may then be split in another way.
    """

    choice: ChoiceMade
    graph: FollowedGraph
    #: What keeps an agent of the plan from starting now, one sentence for each.
    missing: list[str] = Field(default_factory=list, max_length=1_000)
    #: The budget of a start that names none.
    budget: BudgetShown
    #: The reference that starts this plan, for the person who asked; none when something
    #: is missing. It confirms nothing.
    plan: str | None = Field(default=None, min_length=1, max_length=128)
    expires_at_ms: int | None = Field(default=None, ge=0, strict=True)


class ParentStep(Params):
    """The place of a run in the graph of the run that started it."""

    run_id: str = Field(min_length=1, max_length=512)
    plan_digest: str = Field(min_length=1, max_length=128)
    task_id: str = Field(min_length=1, max_length=256)
    label: str = Field(min_length=1, max_length=1024)


class TaskRecord(Params, ForeignWords):
    """One agent task as list and get both serve it (ARBORA-OPS-R967)."""

    task_id: str = Field(min_length=1, max_length=80)
    agent_id: str | None = Field(default=None, min_length=1, max_length=256)
    state: TaskState | Unknown
    step: int = Field(ge=0, strict=True)
    updated_at_ms: int | None = Field(default=None, ge=0, strict=True)
    error_code: str | None = Field(default=None, min_length=1, max_length=128)
    run_id: str | None = Field(default=None, min_length=1, max_length=512)
    #: Set for a run that a person started from a template (ARBORA-BUILTIN-R096).
    template: MadeOf | None = None
    #: The graph that the run follows, or its place in one (ARBORA-A2A-R043).
    graph: FollowedGraph | None = None
    parent: ParentStep | None = None
    choice: ChoiceMade | None = None
    #: The model that the person chose for this run (ARBORA-A2A-R016.6). Without one the
    #: run works with the default model.
    model: str | None = Field(default=None, min_length=1, max_length=512)
    budget: BudgetShown | None = None
    #: The ended run whose finished steps this one took over (ARBORA-A2A-R043.4).
    goes_on_from: str | None = Field(default=None, min_length=1, max_length=512)
    #: What a working run waits for now, or a finished one left open. The state of the
    #: finished one is then ``open_questions``.
    open_questions: list[OpenQuestion] = Field(default_factory=list, max_length=20)
    #: The calls whose end nobody knows, and whether arbora could read what the run did.
    #: With one of both the state of a finished run is ``needs_check``.
    unknown_calls: list[CallNames] = Field(default_factory=list, max_length=20)
    record_unread: bool = False
    #: Whether arbora could not store all that the run did, so its events have a gap.
    events_incomplete: bool = False
    #: The same as a sentence for the person.
    message: str | None = Field(default=None, min_length=1, max_length=256)


def _left_over(arbora: Mapping[str, Any]) -> str | None:
    """The state of a finished run that left something; a doubt counts before a question."""
    if arbora.get("unknownCalls") or arbora.get("recordUnread"):
        return "needs_check"
    return "open_questions" if arbora.get("openQuestions") else None


def _task_state(word: str, arbora: Mapping[str, Any]) -> str:
    """A run that ended with a doubt or with an open question is not done."""
    left = _left_over(arbora)
    if word == "completed" and left:
        return left
    return _TASK_STATE.get(word, word)


def task_record(task: Any) -> dict[str, Any]:
    """The closed record of one A2A task; ``error_code`` is set only when it failed."""
    body = task.model_dump(mode="json", by_alias=True)
    arbora = (body.get("metadata") or {}).get("arbora") or {}
    routing = arbora.get("routing") or {}
    state = _task_state(body["status"]["state"], arbora)
    record = TaskRecord.model_validate(
        {
            "task_id": body["id"],
            "agent_id": routing.get("agentName"),
            "state": state,
            "step": arbora.get("step", 0),
            "updated_at_ms": arbora.get("updatedAtMs"),
            "error_code": (
                (arbora.get("errorCode") or "FAILED") if state == "failed" else None
            ),
            "run_id": arbora.get("runId"),
            "template": arbora.get("template"),
            "graph": arbora.get("graph"),
            "parent": arbora.get("parent"),
            "choice": arbora.get("choice"),
            "model": arbora.get("model"),
            "budget": arbora.get("budget"),
            "goes_on_from": arbora.get("goesOnFrom"),
            "open_questions": arbora.get("openQuestions", []),
            "unknown_calls": arbora.get("unknownCalls", []),
            "record_unread": arbora.get("recordUnread", False),
            "events_incomplete": arbora.get("eventsIncomplete", False),
            "message": arbora.get("message"),
        }
    )
    return record.model_dump(mode="json")


class AgentResult(Params):
    value: dict[str, Any]


async def admit_workflow(context: Any, message: Mapping[str, Any]) -> Mapping[str, Any]:
    """Resolve a named workflow to its registry identity before any engine starts.

    An unknown workflow refuses ``WORKFLOW_IDENTITY_UNKNOWN`` with no start
    (ARBORA-OPS-R873). A known one is read from the engine ``WorkflowRegistry`` by its
    identity, and the run carries that identity (ARBORA-OPS-R874).
    """
    from arbora.api.domain.agent_host.agent_refusal import refuse_named_workflow

    metadata = message.get("metadata") or {}
    # Only arbora writes the resolved identity, so a caller can not vouch for one.
    refuse_named_workflow(metadata, "workflow_identity")
    workflow_id = metadata.get("workflow_id")
    if not workflow_id:
        return message
    host = bound_service(
        context, "workflow_host", reason="workflow host is not composed"
    )
    identity = host.resolve(str(workflow_id), metadata.get("workflow_version"))
    wire = identity.model_dump(mode="json")
    await engine_send(context, "WorkflowRegistry", {"op": "read", "identity": wire})
    host.engine()
    return {**message, "metadata": {**metadata, "workflow_identity": wire}}


def _refuse_run_limits(params: Mapping[str, Any]) -> None:
    """Refuse a run with a limit before anything is read or created for it.

    Nothing holds a run to these fields yet, and an ignored limit would give the run more
    than its caller asked for (ARBORA-A2A-R034).
    """
    metadata = params["message"].get("metadata")
    field = named_run_limit(metadata) if isinstance(metadata, Mapping) else None
    if field is None and params.get("assistant_profile_ref") is not None:
        field = "assistant_profile_ref"
    if field is not None:
        from arbora.api.invoke.pipeline import OperationRefused

        raise OperationRefused(RUN_LIMIT_NOT_ENFORCED, {"field": field})


def _refuse_own_fields(params: Mapping[str, Any]) -> None:
    """Refuse a caller who writes what only arbora writes about a run (ARBORA-A2A-R042.2).

    The check is before everything else, so no field that arbora adds is ever judged.
    """
    metadata = params["message"].get("metadata")
    field = named_own_field(metadata) if isinstance(metadata, Mapping) else None
    if field is None:
        return
    from arbora.api.invoke.pipeline import OperationRefused

    reason = "only arbora writes this field"
    details = {"field": "message.metadata", "reason": reason}
    raise OperationRefused("INVALID_ARGUMENT", details)


async def _with_role_profile(context: Any, message: Mapping[str, Any]) -> Any:
    """A role run needs the tenant business profile and carries its reference.

    The profile is one tenant-shared engine record; a tenant with none refuses
    ``PROFILE_UNSET`` before any run is admitted (ARBORA-OPS-R917.3).
    """
    metadata = message.get("metadata") or {}
    if not metadata.get("role_instance_id"):
        return message
    from arbora.api.ops.operator_surface import read_profile
    from arbora.api.ops.role_settings import PLACES

    _profile, version = await read_profile(context)
    reference = "/".join(PLACES["business_profile"]) + f"@{version}"
    allowlist = await _binding_tools(context, str(metadata["role_instance_id"]))
    requested = metadata.get("tool_allowlist")
    if requested is not None:
        if not isinstance(requested, list) or not all(
            isinstance(tool, str) for tool in requested
        ):
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused("INVALID_ARGUMENT", {"field": "tool_allowlist"})
        # A request may only narrow the binding, never widen it.
        allowlist = [tool for tool in requested if tool in set(allowlist)]
    scopes = sorted(getattr(context.caller, "effective_scopes", ()) or ())
    from arbora.api.model_route import http_probe, resolve_route

    route = await resolve_route(
        context,
        str(metadata["role_instance_id"]),
        metadata.get("escalate"),
        probe=context.services.get("model_probe") or http_probe,
    )
    admitted: dict[str, Any] = {
        **metadata,
        "profile_ref": reference,
        "tool_allowlist": allowlist,
        "tool_routes": {tool: _tool_route(tool) for tool in allowlist},
        "scope_ceiling": scopes,
    }
    admitted.pop("escalate", None)
    if route is not None:
        admitted["model_route"] = route
    return {**message, "metadata": admitted}


def _tool_route(tool: str) -> str:
    """Whether a tool is a deterministic engine operation or a fleet or other tool.

    The run trace counts calls by this route, so a tenant sees how much work
    the engine took from the model (ARBORA-OPS-R919.3).
    """
    return "engine" if tool.startswith("eg.") else "tool"


async def _binding_tools(context: Any, instance_id: str) -> list[str]:
    """The tool ids the role instance binding names (ARBORA-OPS-R917.3).

    The instance is the engine library entry; an absent or foreign instance is
    one ``NOT_FOUND``. The binding already cannot widen its template, so the
    run's tool ceiling is exactly this list intersected with the caller scopes.
    """
    from arbora.api.ops.agent_library import _current

    entry = await _current(context, instance_id)
    return [
        str(tool["component_id"])
        for tool in entry.get("tools", [])
        if isinstance(tool, Mapping) and tool.get("component_id")
    ]


def _bearer_session_ref(caller: Any) -> str:
    session = getattr(caller, "session", None)
    return str(getattr(getattr(session, "actor", None), "session_ref", None) or "")


def _claimed_session_ref(caller: Any) -> str:
    claims = getattr(caller, "engine_claims", None) or {}
    return str(claims.get("session_ref") or "") if hasattr(claims, "get") else ""


def _mcp_session_id(reference: str) -> str:
    parts = reference.split(":", 2)
    return parts[1] if len(parts) == 3 and parts[0] == "mcp" and parts[1] != "-" else ""


def _provider_sign_in(caller: Any) -> str:
    actor = getattr(getattr(caller, "session", None), "actor", None)
    return str(getattr(actor, "person_sign_in", None) or "")


def client_session_id(caller: Any) -> str:
    """The opening session of a caller: its session claim, its bearer session, the MCP
    session, else the sign-in of a person whose session the provider keeps."""
    reference = _claimed_session_ref(caller) or _bearer_session_ref(caller)
    if reference:
        return reference
    from arbora.api.mcp.caller import mcp_request_ref

    return _mcp_session_id(mcp_request_ref()) or _provider_sign_in(caller)


#: What a client reads that signed in as a service (ARBORA-IDENTITY-R026.11).
_NO_SESSION = MappingProxyType(
    {
        "reason": "service_sign_in",
        "next_step": "Nothing was started. A service sign-in can not start agents in this "
        "version. The sign-in of a person works. Other operations take this sign-in.",
    }
)


def _with_client_session(context: Any, message: Mapping[str, Any]) -> Mapping[str, Any]:
    """Attribute a run to the session that opened it (ARBORA-IDENTITY-R026.3)."""
    caller = context.caller
    if not getattr(caller, "authenticated", False):
        return message
    session_id = client_session_id(caller)
    if not session_id:
        from arbora.api.invoke.pipeline import OperationRefused

        raise OperationRefused("CLIENT_SESSION_MISSING", dict(_NO_SESSION))
    return {
        **message,
        "metadata": {
            **(message.get("metadata") or {}),
            "client_session_id": session_id,
            "client_principal": str(caller.principal),
        },
    }


async def _audit_run(
    context: Any,
    op: OpSpec,
    params: Mapping[str, Any],
    result: Any,
    *,
    failed: bool = False,
) -> None:
    """One audit event for the orchestrated run (ARBORA-IDENTITY-R026.4)."""
    services = context.operation_services
    if services is None:
        return
    from arbora.api.invoke.audit import run_audit_event
    from arbora.api.registry import AuditClass

    event = run_audit_event(
        result,
        context.caller,
        op=op,
        params=params,
        result_status="failed" if failed else "ok",
        surface=getattr(context, "surface", ""),
    )
    await _write_run_event(services, event, context.caller, AuditClass.EVENT)


async def _write_run_event(
    services: Any, event: dict[str, str], caller: Any, audit_class: Any
) -> None:
    """The run event is its own audit entry: reserve it, then write against that
    reservation (the pipeline's one audit path)."""
    if event.get("surface"):
        from arbora.api.invoke.audit import run_event_caller

        caller = run_event_caller(caller)
        event["audit_ref"] = await services.audit_preflight(event, audit_class, caller)
    await services.audit_write(event, audit_class, caller)


async def _provision_for_run(
    context: Any, service: Any, params: Mapping[str, Any], message: Mapping[str, Any]
) -> Mapping[str, Any]:
    """Allocate the run's instances first; every refusal is typed and allocates nothing."""
    request = params.get("provision")
    if request is None:
        return message
    import asyncio

    if not isinstance(request, ProvisionRequest):
        request = ProvisionRequest.model_validate(request)

    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.core.provision_errors import ProvisionRefused

    if request.tenant != str(context.caller.tenant):
        raise OperationRefused("PROVISION_GRANT_DENIED", {})
    try:
        result = await asyncio.to_thread(service.authority.provision_capacity, request)
    except ProvisionRefused as refused:
        raise OperationRefused(refused.code, dict(refused.details)) from None
    return {
        **message,
        "metadata": {
            **(message.get("metadata") or {}),
            "provisioned_instances": list(result.instance_ids),
            "allocation_receipt_digest": result.allocation_receipt_digest,
        },
    }


def _declared_skills(params: Mapping[str, Any]) -> Sequence[Any]:
    """The skills the caller declares on a run; none when the field is absent."""
    return params.get("skills") or ()


async def _attest_run(
    context: Any, service: Any, params: Mapping[str, Any], message: Mapping[str, Any]
) -> None:
    """Check the run's agent, and its workflow's skills, before anything is written.

    A run that names no agent runs on the default agent. A skill the caller declares must
    be one of the agent, at the same digest, or one of the workflow; any other refuses.
    """
    from arbora.api.invoke.certification_gate import require_run_attestation

    metadata = message.get("metadata") or {}
    checked = await _checked_agent(context, service, metadata)
    workflow = metadata.get("workflow_identity")
    others = _skills_beside(checked, _declared_skills(params), workflow)
    await require_run_attestation(context, others, workflow=workflow)


def _asked_route(metadata: Mapping[str, Any]) -> A2ARouteDecision:
    """The agent or the template that a message names, before the engine routes it."""
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.core.agent_names import named_start

    try:
        name, mode = named_start(metadata)
    except ValueError:
        raise OperationRefused(
            "INVALID_ARGUMENT", {"field": "message.metadata.agent_name"}
        ) from None
    return A2ARouteDecision(agent_name=name, selection_mode=mode)


async def _checked_agent(
    context: Any, service: Any, metadata: Mapping[str, Any]
) -> Any:
    route = _asked_route(metadata)
    return await service.authority.agents.check_start(route, context.caller.session)


def _with_template(params: Mapping[str, Any]) -> Mapping[str, Any]:
    """The message of the run, naming the template that the call names."""
    message: Mapping[str, Any] = params["message"]
    template = params.get("template")
    if template is None:
        return message
    metadata = {**(message.get("metadata") or {})}
    if metadata.setdefault("agent_template", template) != template:
        from arbora.api.invoke.pipeline import OperationRefused

        raise OperationRefused("INVALID_ARGUMENT", {"field": "template"})
    return {**message, "metadata": metadata}


def _skills_beside(
    checked: Any, declared: Sequence[Mapping[str, Any]], workflow: Any
) -> list[Mapping[str, Any]]:
    """The declared skills that are not the agent's own; only a workflow can hold them."""
    from arbora.api.invoke.pipeline import OperationRefused

    own = [skill for skill in declared if skill["id"] in checked.skills]
    if any(checked.skills[skill["id"]] != skill["digest"] for skill in own):
        raise OperationRefused("POLICY_DENIED", {"reason": "attestation_mismatch"})
    others = [skill for skill in declared if skill not in own]
    if others and workflow is None:
        raise OperationRefused("POLICY_DENIED", {"reason": "attestation_missing"})
    return others


async def _task_or_none(service: Any, task_id: str, **parts: Any) -> Any:
    """The task, or ``None`` also for a text that can be no task id."""
    from arbora.core.a2a_errors import A2ATaskIdInvalid

    try:
        return await service.get_task(task_id, **parts)
    except A2ATaskIdInvalid:
        return None


def _readable(task: Any) -> Any:
    """The task; an administrator can stop the run of another person, but not read it."""
    from arbora.api.invoke.pipeline import OperationRefused

    if task is None:
        raise OperationRefused("NOT_FOUND")
    return task


async def _cancel_task(service: Any, task_id: str) -> Any:
    """The task after its cancel; one that had ended is answered as it is.

    A call that never reached the queue says why (ARBORA-OPS-R989.2).
    """
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.core.a2a_errors import A2ATaskEnded, A2ATaskIdInvalid, A2ATaskUnknown

    try:
        return _readable(await service.cancel_task(task_id))
    except A2ATaskIdInvalid:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "task_id"}) from None
    except A2ATaskUnknown:
        raise OperationRefused("NOT_FOUND") from None
    except A2ATaskEnded:
        return _readable(await _task_or_none(service, task_id))


_TASK_PARTS = (
    "include_committed_event",
    "include_transition_history",
    "history_cursor",
    "history_limit",
)


async def _read_task(service: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    from arbora.api.invoke.pipeline import OperationRefused

    view = _VIEWS[params.get("view", "record")]
    task = await _task_or_none(service, params["task_id"], **view.asked(params))
    if task is None:
        raise OperationRefused("NOT_FOUND")
    return view.task(task)


async def _list_tasks(service: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    listed = await service.list_tasks(
        cursor=params.get("cursor"), limit=params["limit"]
    )
    return _VIEWS[params.get("view", "record")].page(listed)


def _record_page(listed: Any) -> dict[str, Any]:
    return {
        "items": [task_record(task) for task in listed.tasks],
        "next_cursor": listed.next_cursor,
    }


async def _show_plan(service: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    shown = await service.show_plan(params["question"])
    return PlanShown.model_validate(shown).model_dump(mode="json")


class _View(NamedTuple):
    """How a caller reads tasks: one, a page of them, and what a read may add."""

    task: Callable[[Any], dict[str, Any]]
    page: Callable[[Any], dict[str, Any]]
    parts: tuple[str, ...] = ()

    def asked(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return {name: params[name] for name in self.parts if name in params}


_VIEWS: Mapping[str, _View] = MappingProxyType(
    {
        "record": _View(task_record, _record_page),
        "protocol": _View(
            methodcaller("document"), methodcaller("document"), _TASK_PARTS
        ),
    }
)


_TASK_READS = MappingProxyType(
    {
        "agents.plan": _show_plan,
        "agents.tasks.get": _read_task,
        "agents.tasks.list": _list_tasks,
    }
)


async def _graph_of(
    context: Any, service: Any, params: Mapping[str, Any], message: Mapping[str, Any]
) -> Any:
    """The graph of the workflow that a start names, with every agent pinned."""
    from arbora.api.invoke.pipeline import OperationRefused

    asked = params.get("workflow")
    if asked is None:
        return None
    if _asked_route(message.get("metadata") or {}).selection_mode != "default-agent":
        raise OperationRefused("INVALID_ARGUMENT", {"field": "workflow"})
    asked = WorkflowStart.model_validate(asked)
    graphs = bound_service(
        context, "run_graphs", reason="the workflows are not composed"
    )
    said = "\n".join(
        str(part.get("text") or "")
        for part in message.get("parts") or ()
        if isinstance(part, Mapping)
    )
    graph = replace(graphs.graph(asked.id, asked.inputs), said=said.strip())
    pinned = await service.authority.agents.pinned(graph, context.caller.session)
    try:
        pinned.record()
    except GraphInvalid as refused:
        # Only the words of the person can make it too large for the record of its run.
        details = {"field": "message", "reason": refused.reason}
        raise OperationRefused("INVALID_ARGUMENT", details) from refused
    return pinned


def _plan_named(params: Mapping[str, Any]) -> dict[str, Any]:
    """The plan and the budget that a start names; nothing without them."""
    plan = {} if params.get("plan") is None else {"plan": params["plan"]}
    return {**plan, **_budget_named(params.get("budget"))}


def _budget_named(budget: Any) -> dict[str, Any]:
    return {} if budget is None else {"budget": TreeBudget.model_validate(budget)}


async def handle_agent(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Use the serving A2A authority, which owns task and idempotency state."""
    from arbora.security.session import use_session

    if context.caller.session is None:
        raise RuntimeError("agent operation requires a verified session")
    service = context.services.get("a2a")
    if service is None:
        raise RuntimeError("A2A authority is not bound")
    with use_session(context.caller.session):
        if op.id == "agents.run":
            if not context.idempotency_key:
                raise ValueError("Idempotency-Key is required")
            from arbora.modality.models import ModalityRefused

            _refuse_own_fields(params)
            _refuse_run_limits(params)
            message = await _with_role_profile(context, _with_template(params))
            message = await admit_workflow(context, message)
            await _attest_run(context, service, params, message)
            if params.get("assistant_profile_ref"):
                message = {
                    **message,
                    "metadata": {
                        **(message.get("metadata") or {}),
                        "assistant_profile_ref": params["assistant_profile_ref"],
                    },
                }
            graph = await _graph_of(context, service, params, message)
            message = _with_client_session(context, message)
            message = await _provision_for_run(context, service, params, message)
            try:
                async with _source_grant_scope(context):
                    result = await service.send_message(
                        message=message,
                        idempotency_key=context.idempotency_key,
                        context_budget_tokens=params.get("context_budget_tokens"),
                        blocking=params.get("blocking", True),
                        graph=graph,
                        **_plan_named(params),
                    )
            except ModalityRefused as refusal:
                # ARBORA-OPS-R899.3: a typed refusal on MCP, HTTP and A2A alike.
                from arbora.api.invoke.pipeline import OperationRefused

                await _audit_run(context, op, params, {}, failed=True)
                raise OperationRefused(refusal.arbora_code, refusal.details()) from None
            except Exception:
                await _audit_run(context, op, params, {}, failed=True)
                raise
            await _audit_run(context, op, params, result)
        elif op.id in _TASK_READS:
            return {"value": await _TASK_READS[op.id](service, params)}
        elif op.id in ("agents.tasks.message", "agents.tasks.continue"):
            if not context.idempotency_key:
                raise ValueError("Idempotency-Key is required")
            authority = service.authority
            from arbora.api.invoke.pipeline import OperationRefused
            from arbora.core.a2a_errors import A2AIdempotencyConflict

            try:
                if op.id == "agents.tasks.message":
                    receipt = await authority.admit_child_message(
                        conversation_target=params["conversation_target"],
                        expected_revision=params["expected_revision"],
                        content=params["content"],
                        idempotency_key=context.idempotency_key,
                    )
                else:
                    receipt = await authority.admit_continuation(
                        conversation_target=params["conversation_target"],
                        history_revision=params["history_revision"],
                        content=params["content"],
                        idempotency_key=context.idempotency_key,
                    )
            except A2AIdempotencyConflict:
                raise OperationRefused("IDEMPOTENCY_CONFLICT", {}) from None
            return {"value": receipt}
        elif op.id == "agents.tasks.cancel":
            result = await _cancel_task(service, params["task_id"])
        else:
            raise ValueError("unknown agent operation")
    return {"value": result.model_dump(mode="json", by_alias=True)}


def _go_on(context: Any, agent: Any, op_id: str) -> None:
    """Take up a resumed tree that no process works on since a restart (R756.2)."""
    if op_id != "agents.tasks.resume" or agent.parent_run_id is not None:
        return
    service = context.services.get("a2a")
    if service is not None:
        service.authority.goes_on(agent.work_item_id, context.caller.session)


async def handle_run_control(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Pause or resume one agent the caller owns and that is running (ARBORA-CAPACITY-R756).

    The pause is the run's durable record (see ``arbora.run_pauses``). A run the
    caller does not own answers ``NOT_FOUND`` exactly like one that no longer runs.
    """
    agent = await port_of(context, "running_agents").control(
        context,
        identity=port_of(context, "run_identity"),
        run_id=params["run_id"],
        pause=op.id == "agents.tasks.pause",
    )
    _go_on(context, agent, op.id)
    return {"value": {"run_id": agent.run_id, "state": agent.state}}


async def handle_budget(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Raise the budget of an own run, and go on with it when that had ended it."""
    from arbora.security.session import use_session

    del op
    service = bound_service(context, "a2a", reason="agents are not composed")
    budget = TreeBudget.model_validate(params["budget"])
    with use_session(context.caller.session):
        raised = await service.raise_budget(
            params["run_id"], budget, context.idempotency_key
        )
    return {"value": raised}


async def handle_more_changes(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The yes is the whole effect: the harness counts the changes of the program."""
    del context, op
    return {"value": {"up_to": params["up_to"]}}


@contextlib.asynccontextmanager
async def _source_grant_scope(context: Any) -> AsyncIterator[None]:
    """Bind the verified caller's source grant for one admission; none when not composed."""
    grants = context.services.get("source_grants")
    if grants is None:
        yield
        return
    async with grants.admission_scope(context):
        yield


def _program_of(params: Mapping[str, Any]) -> Any:
    from arbora.api.contracts import GraphRlmRequest

    try:
        return TypeAdapter(GraphRlmRequest).validate_python(params["request"])
    except ValidationError as wrong:
        raise _wrong_program(wrong) from None


def _wrong_program(wrong: ValidationError) -> Exception:
    """The first wrong field of a program and its limit, without what the caller sent."""
    from arbora.api.invoke.pipeline import OperationRefused

    first = wrong.errors(include_url=False, include_input=False, include_context=False)[
        0
    ]
    field = ".".join(["request", *map(str, first["loc"])])
    return OperationRefused(
        "INVALID_ARGUMENT", {"field": field, "reason": str(first["msg"])}
    )


async def handle_rlm(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Compose AU's public RLM control plane with the verified caller context."""
    from arbora.api.contracts import compose_agent_control_plane
    from arbora.security.run_rights import run_session

    if context.caller.session is None:
        raise RuntimeError("RLM operation requires a verified session")
    request = _program_of(params)
    action = op.id.rsplit(".", 1)[-1]
    if request.action != action:
        raise ValueError("RLM action does not match operation")
    origins = bound_service(
        context, "run_origins", reason="run origin registry is not composed"
    )
    ports = context.services.get("run_ports")
    executor = port_of(context, "run_executors")(
        origins=origins, ports=ports, config=context.services["config"]
    )
    host = bound_service(context, "a2a", reason="the host of agents is not composed")
    with run_session(context.caller.session) as session:
        control_plane = compose_agent_control_plane(
            context.client,
            session,
            origins=origins,
            agent_executor=executor,
            ports=ports,
        )

        async def work() -> tuple[Any, dict[str, Any]]:
            done = await control_plane.graph_rlm(request)
            return done, await host.authority.budget_here()

        result, spent = await host.authority.beside_runs(
            session,
            work,
            **_budget_named(params.get("budget")),
        )
    return {"value": {**result.model_dump(mode="json"), "budget": spent}}


#: Operations whose idempotency the A2A WorkItem authority owns: the
#: idempotency key derives the task id, so a replay returns the same task.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "agents.run": "arbora.a2a.authority:WorkItemA2AAuthority",
        "agents.tasks.message": "arbora.a2a.authority:WorkItemA2AAuthority",
        "agents.tasks.continue": "arbora.a2a.authority:WorkItemA2AAuthority",
    }
)


def _run_control_ops() -> tuple[OpSpec, ...]:
    """The pause and resume operations of one running agent (ARBORA-CAPACITY-R756)."""
    return tuple(
        OpSpec(
            id=f"agents.tasks.{action}",
            verb=Verb.ACT,
            summary=f"{action.capitalize()} one running agent the caller owns",
            examples=(f"{action} this running agent",),
            params=RunControlParams,
            result=RunControlResult,
            binding=Composite(handler="arbora.api.ops.agents.handle_run_control"),
            scopes=frozenset({OWN_WORK_SCOPE}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        )
        for action in ("pause", "resume")
    )


def _budget_op() -> OpSpec:
    return OpSpec(
        id="agents.tasks.raise_budget",
        verb=Verb.ACT,
        summary="Raise the budget of an agent run, and go on when it was used up",
        examples=("give this run more budget and go on",),
        params=BudgetRaise,
        result=BudgetRaised,
        binding=Composite(handler="arbora.api.ops.agents.handle_budget"),
        scopes=frozenset({OWN_WORK_SCOPE}),
        effect=Effect.WRITE,
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.EVENT,
    )


#: Asks the person of a run whether its program may change more (ARBORA-PTE-R005).
MORE_CHANGES_OP = "agents.tasks.more_changes"


def _more_changes_op() -> OpSpec:
    return OpSpec(
        id=MORE_CHANGES_OP,
        verb=Verb.ACT,
        summary="Let the program of a running agent make more changes",
        examples=("let this agent change more",),
        params=MoreChanges,
        result=MoreChangesAllowed,
        binding=Composite(handler="arbora.api.ops.agents.handle_more_changes"),
        scopes=frozenset({OWN_WORK_SCOPE}),
        # It stands for many changes at once, so a person is always asked.
        effect=Effect.DESTRUCTIVE,
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.EVENT,
    )


def operations() -> tuple[OpSpec, ...]:
    """Operation records consumed by the central registry and all projections."""
    handler = Composite(handler="arbora.api.ops.agents.handle_agent")
    rlm_handler = Composite(handler="arbora.api.ops.agents.handle_rlm")
    return (
        OpSpec(
            id="agents.run",
            verb=Verb.ACT,
            summary="Run a governed agent task",
            examples=("run an agent to investigate this issue",),
            params=AgentRunParams,
            result=AgentResult,
            binding=handler,
            scopes=frozenset({OWN_WORK_SCOPE}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="agents.plan",
            verb=Verb.ASK,
            summary="Show which agents would do a task, in which steps, and start nothing",
            examples=("how can I move my playlists",),
            params=PlanParams,
            result=AgentResult,
            binding=handler,
            scopes=frozenset({"kg:read"}),
        ),
        OpSpec(
            id="agents.tasks.get",
            verb=Verb.ASK,
            summary="Get an owned agent task",
            examples=("show the status of this agent task",),
            params=TaskGetParams,
            result=AgentResult,
            binding=handler,
            scopes=frozenset({"kg:read"}),
        ),
        OpSpec(
            id="agents.tasks.list",
            verb=Verb.ASK,
            summary="List owned agent tasks",
            examples=("list my agent tasks",),
            params=TaskListParams,
            result=AgentResult,
            binding=handler,
            scopes=frozenset({"kg:read"}),
        ),
        *_run_control_ops(),
        _budget_op(),
        _more_changes_op(),
        OpSpec(
            id="agents.tasks.cancel",
            verb=Verb.ACT,
            summary="Cancel an owned agent task",
            examples=("cancel this agent task",),
            params=TaskCancelParams,
            result=AgentResult,
            binding=handler,
            scopes=frozenset({OWN_WORK_SCOPE}),
            effect=Effect.WRITE,
            stays_inside=True,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="agents.tasks.message",
            verb=Verb.ACT,
            summary="Send one message to an active child run",
            examples=("send this message to the running child agent",),
            params=ChildMessageParams,
            result=AgentResult,
            binding=handler,
            scopes=frozenset({OWN_WORK_SCOPE}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
        OpSpec(
            id="agents.tasks.continue",
            verb=Verb.ACT,
            summary="Continue a completed child run with a new turn",
            examples=("continue the completed child agent conversation",),
            params=ContinuationParams,
            result=AgentResult,
            binding=handler,
            scopes=frozenset({OWN_WORK_SCOPE}),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
        *(
            OpSpec(
                id=f"rlm.{action}",
                verb=Verb.ACT,
                summary=f"Execute governed RLM {action.replace('_', ' ')}",
                examples=(f"{action.replace('_', ' ')} with RLM",),
                params=RlmParams,
                result=AgentResult,
                binding=rlm_handler,
                scopes=frozenset({"kg:write"}),
                effect=Effect.WRITE,
                audit=AuditClass.EVENT,
            )
            for action in ("run",)
        ),
    )


specs = operations
