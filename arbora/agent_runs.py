"""Arbora bindings for the meristem run loop.

The meristem harness owns the run loop (plan, model, tools, steps,
budgets, stop rules). It asks its host for every decision through
``meristem.host_ports``. This module supplies those answers:

* :func:`decide_run` is the run decision provider. The engine serves no run-plan
  decision method today, so it returns the harness's documented default plan
  (``meristem.graph.default_run_plan``) over the Arbora model registry.
* :func:`resolve_model` is the model provider. It builds an OpenAI-compatible
  model for a model id that the Arbora model registry names. Any other id
  passes through, so pydantic-ai resolves it itself.
* :func:`record_run_event` is the run event sink. It writes each run event to
  the engine as one ``RunEvent`` node through the governed typed-batch seam.

:class:`AgentRunPort` adapts ``AgentRunExecutor`` to the Arbora
``AgentExecutionPort`` contract.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import inspect
import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import Context, ContextVar, copy_context
from dataclasses import dataclass, field, replace
from functools import partial
from operator import attrgetter
from types import MappingProxyType
from typing import Any, Literal, cast

from arbora.api.contracts.agent_control_contracts import (
    AgentExecutionRequest,
    AgentExecutionResult,
)
from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.core.answer_json import answer_default
from arbora.core.environment import read_reference
from arbora.core.model_registry import model_entry, model_price
from arbora.core.model_registry import model_registry as _registry
from arbora.core.run_bounds import NO_BOUND, RunBounds, lower, within_bounds
from arbora.core.run_end import RunEnd, RunEnded, end_of, require_completed
from arbora.core.settings import RuntimeConfig
from arbora.core.stored_run_event import stored_event
from arbora.core.tool_work import current_tool_work, waited_time
from arbora.core.tree_budget import ModelPrice
from arbora.core.trust_store import trusted_certificates
from arbora.folder_runs import ClientSide, folder_metadata, folder_plan
from arbora.graph_runs import admitted_plan, asker_of, follows_plan, with_missing
from arbora.run_origin import RunOriginRegistry
from arbora.security.run_limits import NO_LIMITS, bind_run_limits
from arbora.security.run_rights import run_session, without_approvals
from arbora.security.run_tool_subset import bind_run_tool_subset
from arbora.security.session import (
    GraphSession,
    current_session,
    resolve_session,
)

logger = logging.getLogger(__name__)

# Whole JSON, including escaping and metadata; independent of A2A's text bound.
MAX_RUN_EVENT_PAYLOAD_BYTES = 1_048_576
RUN_EVENT_PAYLOAD_ERROR_SCHEMA = "arbora-run-event-payload-error-v1"

__all__ = [
    "AgentRunPort",
    "begin_run_effect",
    "MAX_RUN_EVENT_PAYLOAD_BYTES",
    "RUN_EVENT_PAYLOAD_ERROR_SCHEMA",
    "decide_run",
    "program_beside_the_runs",
    "ignore_event",
    "keep_plan",
    "record_run_event",
    "native_run_scope",
    "require_run_effect",
    "resolve_model",
    "run_config",
    "runs_above",
    "step_gate",
]


@dataclass(frozen=True)
class NativeRunContext:
    """Host-only bindings, never a run request field or an execution grant.

    Publication must still verify native run-owner admission and the live fence.
    A legacy WorkItem claim alone does not establish that admission.
    """

    run_id: str
    task_id: str
    context_id: str
    work_item_id: str
    session: GraphSession = field(repr=False)
    claim: Mapping[str, Any] = field(repr=False)
    owner_graph: str | None = field(default=None, repr=False)
    hosted_invocation: Any = field(default=None, repr=False)
    #: The tool subset the routing decision selected, carried to the harness (R002.2.1).
    tool_subset: tuple[str, ...] = field(default=(), repr=False)
    #: The checked agent of the run: its name, instructions and tools (ARBORA-OPS-R872).
    #: ``None`` for a scope that starts no agent.
    definition: Any = field(default=None, repr=False)
    #: Arbora's process as the worker of a person's run; ``None`` for its own runs.
    worker: Any = field(default=None, repr=False)
    planning_usage: dict[str, int] = field(default_factory=dict, repr=False)
    #: Why arbora ended the run, when it did: the harness hands on only a text.
    ended: list[Any] = field(default_factory=list, repr=False)
    #: Reads the earlier turns of the run's conversation (ARBORA-A2A-R040).
    history: Any = field(default=None, repr=False)
    #: The first run above this one; itself when no run started it.
    root_run: str = ""
    #: The conversation of that run, when another run started this one.
    conversation_above: str = field(default="", repr=False)
    #: Holds the run while a person has paused it or a run above it.
    pauses: Any = field(default=None, repr=False)
    #: The questions that its calls wait for (ARBORA-PTE-R005); ``None`` without an item.
    waits: Any = field(default=None, repr=False)

    def end(self, why: Any) -> Any:
        """Note why the run ends, for its record; the caller raises it."""
        self.ended.append(why)
        return why


@dataclass
class _NativeRunScope:
    ownership: NativeRunContext = field(repr=False)
    active: bool = True
    #: The run whose graph this one is a step of; it ends with that one.
    outer: _NativeRunScope | None = field(default=None, repr=False)
    #: The context of the run before its harness began; the agents of its steps start in
    #: it (ARBORA-A2A-R043).
    around: Context | None = field(default=None, repr=False)


NATIVE_RUN: ContextVar[_NativeRunScope | None] = ContextVar(
    "arbora_native_run", default=None
)


@dataclass(frozen=True)
class NativeRunAdmission:
    """Identities returned and checked by the existing durable task owner."""

    task_id: str
    run_id: str
    context_id: str
    work_item_id: str


@dataclass
class _NativeStreamScope:
    session: GraphSession
    observer: Callable[[Any], Awaitable[None]] | None
    on_admitted: Callable[[NativeRunAdmission], None] | None = None
    admission: NativeRunAdmission | None = None
    protocol: Literal["acp"] | None = None
    run_id: str | None = None
    active: bool = True
    #: The client of a folder run; only the host sets it (ARBORA-ACP-R001.11.3).
    client: ClientSide | None = field(default=None, repr=False)
    #: Keeps the events of a folder run beside the host that shows them.
    kept_by: Callable[[Any], Awaitable[None]] | None = None
    #: What the harness tells the events of the run to, once the run is bound.
    bound: Callable[[Any], Awaitable[None]] | None = field(default=None, repr=False)

    def watcher(self) -> Callable[[Any], Awaitable[None]] | None:
        """Who gets each event: the host, and whoever keeps it beside the host."""
        if self.observer is None or self.kept_by is None:
            return self.observer
        return partial(_shown_and_kept, self.observer, self.kept_by)


async def _shown_and_kept(
    show: Callable[[Any], Awaitable[None]],
    keep: Callable[[Any], Awaitable[None]],
    event: Any,
) -> None:
    """Show an event at once, and keep it also when nobody can be shown it any more."""
    try:
        await show(event)
    finally:
        await keep(event)


_NATIVE_STREAM: ContextVar[_NativeStreamScope | None] = ContextVar(
    "arbora_native_stream", default=None
)


@contextmanager
def native_stream_scope(
    session: GraphSession,
    observer: Callable[[Any], Awaitable[None]] | None,
    *,
    on_admitted: Callable[[NativeRunAdmission], None] | None = None,
    protocol: Literal["acp"] | None = None,
    client: ClientSide | None = None,
) -> Iterator[None]:
    """Observe one admitted run, and with ``client`` let it work in a person's folder.

    ``client`` reaches exactly this run and no run below it. Each of its steps still needs
    the right of the run and the yes of the person.

    Raw native events are trusted host plumbing, not public transcript data.
    The protocol projection must filter thinking and tool secrets. Copied
    contexts share revocation; this scope cannot outlive its awaiting host.
    """
    if _NATIVE_STREAM.get() is not None:
        raise RuntimeError("native stream scope cannot be nested")
    if protocol not in (None, "acp"):
        raise ValueError("unsupported native transport protocol")
    admitted = resolve_session(session, required_scope=OWN_WORK_SCOPE)
    scope = _NativeStreamScope(
        admitted, observer, on_admitted, protocol=protocol, client=client
    )
    token = _NATIVE_STREAM.set(scope)
    try:
        yield
    finally:
        scope.active = False
        _NATIVE_STREAM.reset(token)


def folder_steps(work_item_id: str) -> Any:
    """What the history keeps of the folder steps of exactly the watched run, or nothing."""
    scope = _NATIVE_STREAM.get()
    if scope is None or not scope.active or scope.client is None:
        return None
    receipt = scope.admission
    is_it = receipt is not None and receipt.work_item_id == work_item_id
    return scope.client.steps if is_it else None


def shown_elsewhere(work_item_id: str) -> bool:
    """Whether a host shows this run already, and nothing of it has to be kept."""
    return native_stream_open() and folder_steps(work_item_id) is None


@contextmanager
def kept_stream_scope(
    session: GraphSession, observer: Callable[[Any], Awaitable[None]]
) -> Iterator[None]:
    """Let ``observer`` see the run, beside a host that shows it already."""
    scope = _NATIVE_STREAM.get()
    if scope is None or not scope.active:
        with native_stream_scope(session, observer):
            yield
        return
    scope.kept_by = observer
    try:
        yield
    finally:
        scope.kept_by = None


def unwatched() -> None:
    """Leave the observer behind: a run that starts in this context is not watched by it."""
    _NATIVE_STREAM.set(None)


def native_stream_open() -> bool:
    """Whether an enclosing host already observes the current run."""
    scope = _NATIVE_STREAM.get()
    return scope is not None and scope.active


def native_stream_protocol() -> str | None:
    """Trusted transport provenance, never parsed from caller message metadata."""
    scope = _NATIVE_STREAM.get()
    return scope.protocol if scope is not None and scope.active else None


def native_folder() -> dict[str, str]:
    """The session and the folder label of the run that is being admitted.

    Only the host's scope says them, never a message, and only for the watched run itself:
    a run that is admitted below it says nothing.
    """
    scope = _NATIVE_STREAM.get()
    if scope is None or not scope.active or scope.admission is not None:
        return {}
    return folder_metadata(scope.client)


def _validate_admission_identity(receipt: NativeRunAdmission) -> None:
    if not all(
        isinstance(value, str) and value
        for value in (
            receipt.task_id,
            receipt.run_id,
            receipt.context_id,
            receipt.work_item_id,
        )
    ):
        raise RuntimeError("native admission identity unavailable")


def notify_native_admission(session: GraphSession, receipt: NativeRunAdmission) -> None:
    """Notify the awaiting host after durable validation and before execution.

    This synchronous host callback does not grant authority or derive IDs. A
    separately admitted child cannot overwrite its parent's receipt. Callers
    must settle cancellation through the existing task owner, not this seam.
    """
    scope = _NATIVE_STREAM.get()
    if scope is None:
        return
    if scope.admission is not None and receipt.run_id != scope.admission.run_id:
        return
    if not scope.active or scope.session != session or scope.admission is not None:
        raise RuntimeError("native admission observer binding refused")
    _validate_admission_identity(receipt)
    session.ensure_authority_current()
    scope.admission = receipt
    if scope.on_admitted is not None:
        scope.on_admitted(receipt)


def _separately_admitted_child(
    scope: _NativeStreamScope, owner: NativeRunContext | None
) -> bool:
    if scope.admission is not None and owner is not None:
        if owner.run_id != scope.admission.run_id:
            return True
    # A separately admitted child run keeps its ordinary execution authority,
    # but never inherits the parent's observation channel. The exact same run
    # cannot bind twice, even when called from a copied task context.
    if scope.run_id is not None and owner is not None and owner.run_id != scope.run_id:
        return True
    return False


def _observer_of(scope: Any, owner: NativeRunContext) -> Any:
    """Who watches the text of the run; nobody when it follows a plan or a graph.

    The harness executes such a plan and streams only a run without one, so the answer
    comes whole when the run ends.
    """
    return scope.watcher() if _works_alone(scope, owner) else None


def _works_alone(scope: Any, owner: NativeRunContext) -> bool:
    """Whether the model works without a plan above it; in a client folder it always does."""
    return scope.client is not None or not follows_plan(owner)


def _client_of(owner: NativeRunContext) -> ClientSide | None:
    """The client side of exactly the watched run, while its host still waits for it."""
    scope = _NATIVE_STREAM.get()
    if scope is None or not scope.active or scope.run_id != owner.run_id:
        return None
    return scope.client


def client_of_run(owner: Any) -> ClientSide | None:
    """The client side of a run that a person works with in a session, for its questions."""
    return None if owner is None else _client_of(owner)


def _is_the_watched_run(scope: Any, owner: NativeRunContext) -> bool:
    """Whether ``owner`` is the run that the scope was opened for.

    A run works in a session of its own. The receipt of its admission names it then, and it
    must belong to the person who watches. Without a receipt only the same session counts.
    """
    if scope.session == owner.session:
        return True
    receipt = scope.admission
    if receipt is None or receipt.run_id != owner.run_id:
        return False
    watcher, runner = scope.session, owner.session
    return (watcher.tenant, watcher.actor.actor_id) == (
        runner.tenant,
        runner.actor.actor_id,
    )


def _bind_native_stream(
    request: AgentExecutionRequest,
    session: GraphSession,
    owner: NativeRunContext | None,
) -> Callable[[Any], Awaitable[None]] | None:
    scope = _NATIVE_STREAM.get()
    if scope is None:
        return None
    if _separately_admitted_child(scope, owner):
        return None
    if (
        not scope.active
        or scope.run_id is not None
        or owner is None
        or owner.session != session
        or not _is_the_watched_run(scope, owner)
    ):
        raise RuntimeError("native stream requires one matching admitted run")
    scope.run_id = owner.run_id
    observer = _observer_of(scope, owner)
    if observer is None:
        return None

    async def observe(event: Any) -> None:
        if not scope.active or current_native_run(request) is not owner:
            raise RuntimeError("native stream authority is closed")
        session.ensure_authority_current()
        await observer(event)

    scope.bound = observe
    return observe


def watcher_of_run(run_id: str) -> Callable[[Any], Awaitable[None]] | None:
    """Who watches exactly the run ``run_id``; nobody for a run below it."""
    scope = _NATIVE_STREAM.get()
    is_it = scope is not None and scope.active and scope.run_id == run_id
    return scope.bound if scope is not None and is_it else None


def _valid_owner_graph(graph: str | None) -> bool:
    """An optional host routing binding must be exact, never normalized."""
    return graph is None or (
        isinstance(graph, str) and bool(graph) and graph == graph.strip()
    )


def _valid_native_claim(claim: Mapping[str, Any], session: GraphSession) -> bool:
    """Check the native lease holder, tenant, and positive integer fence."""
    return (
        claim.get("claimed") is True
        and claim.get("tenant") == session.tenant
        and isinstance(claim.get("lease_holder_ref"), str)
        and bool(claim["lease_holder_ref"].strip())
        and all(
            type(claim.get(key)) is int and claim[key] >= 1
            for key in ("lease_epoch", "fencing_token")
        )
    )


def root_run() -> str:
    """The first run above the work of this context, or nothing outside a run."""
    scope = NATIVE_RUN.get()
    return "" if scope is None else scope.ownership.root_run


def conversation() -> str:
    """The session in which a person works with the run of this context, or nothing.

    It is the coding session, or the conversation of the first run of the tree.
    """
    scope = NATIVE_RUN.get()
    if scope is None:
        return ""
    run = scope.ownership
    client = _client_of(run)
    return run.conversation_above or (client.session if client else run.context_id)


def _root_of(definition: Any, run_id: str) -> str:
    """The first run above ``run_id``, from its record or from here; else itself."""
    return getattr(definition, "root_run", "") or root_run() or run_id


def _outer_of(definition: Any) -> _NativeRunScope | None:
    """The run around the step of a graph, which ends with it; ``None`` for a first run."""
    return NATIVE_RUN.get() if getattr(definition, "is_step", False) else None


def _conversation_of(definition: Any) -> str:
    """The conversation above the run: the recorded one, else that of the caller."""
    return getattr(definition, "conversation", "") or conversation()


@contextmanager
def native_run_scope(
    *,
    run_id: str,
    task_id: str,
    context_id: str,
    work_item_id: str,
    session: GraphSession,
    claim: Mapping[str, Any],
    owner_graph: str | None = None,
    hosted_invocation: Any = None,
    tool_subset: tuple[str, ...] = (),
    definition: Any = None,
    history: Any = None,
    pauses: Any = None,
    waits: Any = None,
) -> Iterator[None]:
    """Bind only a claim obtained by the trusted A2A authority for this run."""
    # The run is owned by the session without the scopes that decide approvals.
    session = without_approvals(session)
    if not _valid_owner_graph(owner_graph) or not _valid_native_claim(claim, session):
        raise RuntimeError("native run claim is invalid")
    if not run_id or not task_id or not work_item_id:
        raise RuntimeError("native run claim is invalid")
    scope = _NativeRunScope(
        NativeRunContext(
            run_id,
            task_id,
            context_id,
            work_item_id,
            session,
            MappingProxyType(dict(claim)),
            owner_graph,
            hosted_invocation,
            tool_subset,
            definition,
            getattr(claim, "worker", None),
            history=history,
            root_run=_root_of(definition, run_id),
            conversation_above=_conversation_of(definition),
            pauses=pauses,
            waits=waits,
        ),
        outer=_outer_of(definition),
    )
    token = NATIVE_RUN.set(scope)
    limits = getattr(definition, "limits", NO_LIMITS)
    try:
        with (
            bind_run_tool_subset(tool_subset, work_item_id, asker_of(definition)),
            bind_run_limits(limits),
        ):
            scope.around = copy_context()
            yield
    finally:
        # Context copies in child tasks share revocation, not an everlasting fence.
        scope.active = False
        NATIVE_RUN.reset(token)


def _talk_of(owner: Any) -> Any:
    """Reads the earlier talk of a run that takes it; ``None`` for one with a graph."""
    return owner.history if getattr(owner.definition, "led", None) is None else None


async def read_own_history(request: Any) -> str | None:
    """The harness port ``run_history``: the earlier turns for the run of ``request``.

    A step that the harness starts under another run id has none of its own. Neither has
    a run with a graph: its steps are the work of others, and the harness refuses it.
    """
    scope = NATIVE_RUN.get()
    owner = None if scope is None else scope.ownership
    if owner is None or getattr(request, "run_id", None) != owner.run_id:
        return None
    earlier = _talk_of(owner)
    if earlier is None:
        return None
    return cast("str | None", await earlier.of(current_native_run(request)))


def run_tools() -> frozenset[str]:
    """The tools that the agent of the run that works here was given."""
    scope = NATIVE_RUN.get()
    definition = None if scope is None else scope.ownership.definition
    return frozenset(getattr(definition, "tools", None) or ())


def _nothing_to_stop() -> None:
    """Outside a run nobody asks for a stop."""


#: Raises once the run that works in this context was asked to stop.
RUN_STOP: ContextVar[Callable[[], None]] = ContextVar(
    "arbora_run_stop", default=_nothing_to_stop
)


async def require_run_effect() -> None:
    """Ask before each effect of a person's run (ARBORA-OPS-R021.4.5.1.2.1).

    Every way out of a run calls this: a model request, a tool call and an operation of the
    host's ports. A run that was asked to stop has no further effect. Otherwise it passes
    outside a run and in arbora's own runs. A person's run needs its live lease and the
    person's right at this moment; a scope that has ended has neither. The agent of a step
    needs the same of every run above it, so that it never goes on alone.
    """
    RUN_STOP.get()()
    scope = NATIVE_RUN.get()
    while scope is not None:
        await _require_scope_effect(scope)
        scope = scope.outer


def runs_above() -> tuple[NativeRunContext, ...]:
    """The runs above the one that works here, from its starter to the first one."""
    scope, above = NATIVE_RUN.get(), []
    while scope is not None and scope.outer is not None:
        scope = scope.outer
        above.append(scope.ownership)
    return tuple(above)


async def begin_run_effect() -> None:
    """Wait while a person has paused the run, then ask like :func:`require_run_effect`.

    What begins something new calls this: a tool call and the steps of a graph
    (ARBORA-CAPACITY-R756.1). What only records or ends work does not wait.
    """
    scope = NATIVE_RUN.get()
    if scope is not None and scope.ownership.pauses is not None:
        run = scope.ownership
        try:
            await run.pauses.hold(run, runs_above())
        except RunEnded as ended:
            raise run.end(ended) from None
    await require_run_effect()


async def step_gate(run_id: str) -> None:
    """The harness port ``step_gate``: no step of a paused run starts."""
    scope = NATIVE_RUN.get()
    if scope is None or scope.ownership.run_id != run_id:
        raise RuntimeError("only the run itself starts its steps")
    await begin_run_effect()


async def _require_scope_effect(scope: _NativeRunScope) -> None:
    worker = scope.ownership.worker
    if worker is None:
        return
    if not scope.active:
        raise RuntimeError("native run scope is closed")
    await worker.effect()
    await _require_rights_held(worker, scope.ownership.session)


async def _require_rights_held(worker: Any, session: Any) -> None:
    """End the run once its person has lost a right that the run began with.

    When nobody can say at this moment, the operation that needs the right asks again.
    """
    from arbora.security.person_reading import RightsWithdrawn, require_present_rights

    try:
        await require_present_rights(session)
    except RightsWithdrawn as gone:
        if gone.is_final:
            worker.refuse("RIGHT_LOST")


def _require_checked(request: Any, ownership: NativeRunContext | None) -> None:
    """Refuse a run whose agent was not checked, or that asks for more than was checked."""
    definition = None if ownership is None else ownership.definition
    if (
        definition is None
        or not str(definition.instructions).strip()
        or definition.name != request.agent_name
        or tuple(request.allowed_tools or ()) != tuple(definition.tools)
        or request.allowed_tools is None
    ):
        raise RuntimeError("AGENT_NOT_CHECKED: the agent of this run was not checked")


def current_native_run(request: Any) -> NativeRunContext | None:
    """Read the exact trusted binding; never recover authority from metadata."""
    scope = NATIVE_RUN.get()
    if scope is None:
        return None
    if not scope.active:
        raise RuntimeError("native run scope is closed")
    owner = scope.ownership
    if getattr(request, "run_id", None) != owner.run_id:
        raise RuntimeError("native run identity does not match the host scope")
    metadata = getattr(request, "metadata", {})
    if isinstance(metadata, Mapping) and "session" in metadata:
        if without_approvals(metadata["session"]) != owner.session:
            raise RuntimeError("native run session does not match the host scope")
    return owner


#: Set while a program of the harness works that is no run of its own.
_PROGRAM: ContextVar[bool] = ContextVar("arbora_program", default=False)


@contextmanager
def program_beside_the_runs() -> Iterator[None]:
    """A program works in this block. It has no identity that could be the one of a run.

    One that an agent starts still works in the scope of that run: each of its model
    requests needs the right, the stop and the budget of the run.
    """
    token = _PROGRAM.set(True)
    try:
        yield
    finally:
        _PROGRAM.reset(token)


def run_config(config: RuntimeConfig) -> dict[str, Any]:
    """Harness config for one run: the registry's default model, when named."""
    default = str(_registry(config).get("default") or "").strip()
    return {"agent_model": default} if default else {}


def keep_plan(plan: Any, owner: Any) -> Any:
    """The plan as the harness decided it: the default ``shape_plan`` of :func:`decide_run`."""
    return plan


def with_missing_steps(event: Mapping[str, Any]) -> Mapping[str, Any]:
    """The last event of a run, with the answer as the person reads it."""
    scope = NATIVE_RUN.get()
    result = event.get("result")
    if scope is None or event.get("type") != "graph_complete":
        return event
    if not isinstance(result, Mapping) or scope.ownership.run_id != event.get("run_id"):
        return event
    said = with_missing(result.get("output"), scope.ownership)
    return {**event, "result": {**result, "output": said}}


def _chosen_model(owner: Any, config: RuntimeConfig) -> dict[str, Any]:
    """The model that the person chose for this run, also when it is taken up again."""
    chosen = getattr(getattr(owner, "definition", None), "model", "")
    if not chosen:
        return {}
    if model_entry(chosen, config=config) is None:
        raise owner.end(RunEnded(RunEnd.MODEL_GONE))
    return {"agent_model": chosen}


def _owner_of(request: Any) -> NativeRunContext | None:
    """The run that ``request`` belongs to; a program has none."""
    return None if _PROGRAM.get() else current_native_run(request)


def decide_run(
    request: Any,
    *,
    config: RuntimeConfig,
    shape_plan: Callable[[Any, Any], Any] = keep_plan,
) -> Any:
    """The run plan for ``request``.

    The engine serves no run-plan decision method, so this returns the
    harness's documented default plan. A run without a model fails closed.
    ``shape_plan(plan, owner)`` is the host's per-run shaping of the plan (the
    enforced tool subset of an A2A run), composed by the host.
    """
    from meristem.graph import default_run_plan

    owner = _owner_of(request)
    models = {**run_config(config), **_chosen_model(owner, config)}
    plan = within_bounds(default_run_plan(request, models), config)
    plan = replace(
        plan,
        stop=replace(
            plan.stop,
            max_steps=lower(
                getattr(request, "max_steps", None),
                RunBounds(**config.run_bounds).steps,
                NO_BOUND,
            ),
        ),
    )
    plan = shape_plan(plan, owner)
    return plan if owner is None else _followed(request, plan, owner)


def _followed(request: Any, plan: Any, owner: NativeRunContext) -> Any:
    """The plan of a person's run: in their folder, by a graph, or by the engine's plan."""
    client = _client_of(owner)
    plan = folder_plan(request, plan, client)
    if client is not None:
        return plan
    return admitted_plan(request, plan, owner, current_native_run)


#: Puts a model behind the one door; it takes the id and the model.
ModelDoor = Callable[[str, Any, ModelPrice | None], Any]


def _no_client() -> Any:
    return None


def resolve_model(
    model_id: str,
    *,
    config: RuntimeConfig,
    door: ModelDoor,
    client: Callable[[], Any] = _no_client,
) -> Any:
    """The model for ``model_id`` behind the door that places and checks every request.

    Nothing else in arbora makes a model that can be called (ARBORA-CAPACITY-R752.2).
    ``client`` gives the HTTP client that all models share; without one each has its own.
    """
    model = _endpoint_model(model_id, config, client())
    return door(model_id, model, model_price(model_entry(model_id, config=config)))


def load_model_library(config: RuntimeConfig) -> None:
    """Make each configured endpoint once, before arbora serves (ARBORA-HOST-R053.2).

    The library is large, and it reads most of itself when the first model is made. The
    trusted certificates are read here too.
    """
    from arbora.api.domain.agent_host.open_models import model_readers

    trusted_certificates()
    for model_id, entry in (_registry(config).get("models") or {}).items():
        if isinstance(entry, Mapping) and entry.get("base_url"):
            model_price(entry)  # a price that nobody can read is told now
            model_readers(entry)  # and so is a list of readers that means nothing
            _endpoint_model(str(model_id), config)


def _endpoint_model(model_id: str, config: RuntimeConfig, client: Any = None) -> Any:
    """A registry endpoint, else the id itself, which the model library resolves."""
    entry = (_registry(config).get("models") or {}).get(model_id)
    if not isinstance(entry, Mapping) or not entry.get("base_url"):
        return model_id
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    api_key_env = str(entry.get("api_key_env") or "")
    provider = OpenAIProvider(
        base_url=str(entry["base_url"]),
        api_key=read_reference(api_key_env) if api_key_env else None,
        http_client=client,
    )
    return OpenAIChatModel(str(entry.get("model") or model_id), provider=provider)


def _engine(engine_provider: Callable[[], Any]) -> Any:
    try:
        return engine_provider()
    except (ConnectionError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("run events not persisted: engine unavailable (%s)", exc)
        return None


def canonical_run_statuses() -> tuple[str, ...]:
    """The closed run status set of the harness run machine (ARBORA-OPS-R900).

    Arbora owns no run machine and no second vocabulary: the set is the harness
    ``RunStatus`` (``Pending``, ``Running``, ``Cancelling``, ``Completed``, ``Failed``
    and the three ``Stopped*`` terminals that carry the stop reason).
    """
    from meristem.graph.state import RunStatus

    return tuple(map(attrgetter("value"), RunStatus))


def replying_run_statuses() -> frozenset[str]:
    """The statuses whose result carries a reply: a run that was cut off has none."""
    return frozenset(
        status
        for status in canonical_run_statuses()
        if end_of(status) is RunEnd.COMPLETED
    )


class UnknownRunStatus(ValueError):
    """A run event carried a status outside the canonical set (``RUN_STATUS_UNKNOWN``)."""

    code = "RUN_STATUS_UNKNOWN"
    machine = "agent_run"

    def __init__(self, from_state: str, event: str) -> None:
        super().__init__(
            f"{self.machine} has no status {event!r} (last {from_state!r})"
        )
        self.from_state = from_state
        self.event = event


def canonical_run_status(value: str, from_state: str = "") -> str:
    """Return ``value`` when the harness run machine names it, else refuse typed."""
    if value not in canonical_run_statuses():
        raise UnknownRunStatus(from_state, value)
    return value


def _status_of_event(event: Mapping[str, Any], event_type: str) -> str | None:
    """The status that an event names; the one of a run is of the closed set, else refused.

    An event of a step names how the step stands, which is no state of the run.
    """
    status = event.get("status")
    if not isinstance(status, str) or event_type.startswith("task_"):
        return status if isinstance(status, str) else None
    return canonical_run_status(status, str(event.get("previous_status") or ""))


def _run_event_payload(
    event: Mapping[str, Any], run_id: str, event_type: str, step: int
) -> str:
    """Serialize a bounded event or preserve its identity in an error marker."""
    payload_error = None
    try:
        payload = json.dumps(
            dict(event),
            sort_keys=True,
            default=answer_default,
            ensure_ascii=True,
            allow_nan=False,
        )
    except Exception:
        logging.getLogger(__name__).debug(
            "retain the event identity when its body fails", exc_info=True
        )
        payload_error = "payload_serialization_failed"
    else:
        if len(payload) > MAX_RUN_EVENT_PAYLOAD_BYTES:
            # ensure_ascii=True makes every character exactly one UTF-8 byte.
            payload_error = "payload_too_large"
    if payload_error is not None:
        marker = {
            "schema": RUN_EVENT_PAYLOAD_ERROR_SCHEMA,
            "run_id": run_id,
            "type": event_type,
            "step": step,
            "payload_error": {
                "code": payload_error,
                "max_bytes": MAX_RUN_EVENT_PAYLOAD_BYTES,
            },
        }
        status = _status_of_event(event, event_type)
        if status is not None:
            marker["status"] = status
        payload = json.dumps(marker, sort_keys=True, ensure_ascii=True)
        logger.warning("run event body unavailable: %s", payload_error)
    return payload


def _valid_event_identity(run_id: Any, event_type: Any, step: Any) -> bool:
    """Keep event identifiers bounded before persistence or marker encoding."""
    from arbora.run_records import RUN_RECORD_KINDS

    return (
        isinstance(run_id, str)
        and 0 < len(run_id) <= 512
        and isinstance(event_type, str)
        and event_type in RUN_RECORD_KINDS
        and type(step) is int
        and 0 <= step <= 2**63 - 1
    )


def _ordered_event(event_id: Any, sequence: Any) -> bool:
    """Only bounded event identities qualify for deterministic persistence."""
    return (
        isinstance(event_id, str)
        and 0 < len(event_id) <= 1024
        and type(sequence) is int
        and 0 < sequence <= 2**63 - 1
    )


def _event_suffix(event_id: Any, ordered: bool) -> str:
    """Keep legacy unsequenced events distinct, ordered retries idempotent."""
    if ordered and isinstance(event_id, str):
        return hashlib.sha256(event_id.encode()).hexdigest()
    return uuid.uuid4().hex


def ignore_event(event: Mapping[str, Any]) -> None:
    """The default ``notify`` of :func:`record_run_event`: nobody watches the terminals."""


def write_now(_run_id: str, write: Callable[[], None]) -> None:
    """The default ``put`` of :func:`record_run_event`."""
    write()


def _keep_event(engine: Any, node_id: str, properties: dict[str, Any]) -> None:
    from arbora.run_records import write_run_record

    try:
        if not write_run_record(engine, node_id, properties):
            logger.warning("run event not persisted: no engine is bound")
    except Exception as exc:  # the trace never fails the run
        # The engine's refusal code and detail are public contract values;
        # they name why the write was refused, never a payload value.
        logger.warning(
            "run event %s of run %s not persisted: %s %s %s",
            properties["event_type"],
            properties["run_id"],
            type(exc).__name__,
            getattr(exc, "code", ""),
            getattr(exc, "detail", ""),
            exc_info=True,
        )


def record_run_event(
    event: Mapping[str, Any],
    *,
    engine_provider: Callable[[], Any],
    notify: Callable[[Mapping[str, Any]], None] = ignore_event,
    put: Callable[[str, Callable[[], None]], None] = write_now,
) -> None:
    """Write one run event to the engine as a ``RunEvent`` node.

    Arbora's process writes it, and only a kind of ``RUN_RECORD_KINDS``. A failed write is
    logged, never raised: a run does not fail because its trace could not be stored.
    ``put`` does the write of a run; the served host takes it off the event loop.
    """
    event = with_missing_steps(event)
    run_id = event.get("run_id")
    event_type = event.get("type")
    step = event.get("step", 0)
    if not _valid_event_identity(run_id, event_type, step):
        logger.warning("run event %r not persisted: invalid event identity", event_type)
        return
    from arbora.api.domain.agent_host.usage_ledger import forward_step_usage

    if event_type == "step_usage":
        forward_step_usage(event)
    _status_of_event(event, cast(str, event_type))
    notify(event)  # the host watches each run to its terminal outcome
    payload = _run_event_payload(
        stored_event(event), cast(str, run_id), cast(str, event_type), step
    )
    engine = _engine(engine_provider)
    event_id = event.get("event_id")
    sequence = event.get("sequence")
    ordered = _ordered_event(event_id, sequence)
    suffix = _event_suffix(event_id, ordered)
    node_id = f"runevent:{run_id}:{suffix}"
    properties = {
        "run_id": run_id,
        "task_id": event.get("task_id", run_id),
        "event_type": event_type,
        "step": step,
        "payload": payload,
    }
    if ordered:
        properties["sequence"] = sequence
        properties["event_id"] = event_id

    if properties["event_type"] == "tool_call":
        # Queryable provenance: which governed verb and connector tool the run
        # used (UQL filters on properties; the payload is an opaque string).
        for key in ("tool_name", "op", "server", "tool", "bypass_of", "approved_by"):
            properties[key] = str(event.get(key) or "")[:256]
        properties["ok"] = bool(event.get("ok"))
        properties["at_ms"] = event.get("at_ms", 0)
    put(str(run_id), partial(_keep_event, engine, node_id, properties))


def _status_value(status: Any) -> Any:
    """The wire value of a harness run status (an ``Enum`` member since meristem 6)."""
    return getattr(status, "value", status)


def failed_run_usage(error: Exception, run_id: str) -> dict[str, int] | None:
    """What a run without a result used, from a checked receipt of the harness."""
    if isinstance(error, RunEnded):
        return _usage_receipt(run_id, error.usage)
    return _failed_receipt(error, run_id)


def _failed_receipt(error: Exception, run_id: str) -> dict[str, int] | None:
    """Project only AU's validated failed receipt, never exception-shaped data."""
    from meristem import graph

    failure_type = getattr(graph, "RunFailed", None)
    if failure_type is None or type(error) is not failure_type:
        return None
    try:
        result = cast(Any, failure_type)(cast(Any, error).result).result
        if result.run_id != run_id or _status_value(result.status) != (
            canonical_run_status("failed")
        ):
            return None
        return _usage_receipt(run_id, result.usage)
    except (AttributeError, TypeError, ValueError):
        return None


def _usage_receipt(run_id: str, usage: Any) -> dict[str, int] | None:
    """Revalidate a usage snapshot within the narrower wire bounds; ``None`` if it has none."""
    try:
        receipt = AgentExecutionResult(run_id=run_id, output="", usage=dict(usage))
    except (TypeError, ValueError):
        return None
    return cast(dict[str, int] | None, receipt.usage)


@contextlib.asynccontextmanager
async def _usage_scope(run_id: str | None, session: Any) -> AsyncIterator[None]:
    """Bind the run's usage to its tenant and principal; flush it at run end.

    A run without an id has no ledger entry to bind, so nothing is recorded.
    """
    if run_id is None:
        yield
        return
    from arbora.api.domain.agent_host.usage_ledger import LEDGER, flush_usage

    LEDGER.bind(
        run_id,
        tenant=str(getattr(session, "tenant", "") or ""),
        principal=str(getattr(session, "principal", "") or ""),
    )
    try:
        yield
    finally:
        await flush_usage(run_id)


def _of_the_caller(session: GraphSession) -> GraphSession:
    """The caller's session as a run may use it; refuses one of somebody else."""
    with run_session(current_session()):
        return resolve_session(without_approvals(session))


def _why_ended(ownership: Any, failed: Any) -> Exception:
    """Why arbora ended a failed run, with its usage; else the failure of the run itself."""
    named = _named_failure(failed)
    return _first_end(ownership, named, failed.result.usage)


def _first_end(ownership: Any, named: Exception, usage: Any) -> Exception:
    """The end that arbora noted for the run, with its usage; ``named`` without one."""
    ended = [] if ownership is None else ownership.ended
    if not ended:
        return named
    ended[0].usage = usage
    return cast(Exception, ended[0])


def _completed(ownership: Any, result: Any) -> Any:
    """``result`` of a completed run; any other one raises why the run ended."""
    try:
        return require_completed(result)
    except RunEnded as end:
        raise _first_end(ownership, end, end.usage) from None


def _named_failure(failed: Any) -> Exception:
    """The end that the harness names for a failed run; one without a name stays as it is."""
    end = end_of(failed.result.status, failed.result.error)
    if end is RunEnd.RUN_FAILED:
        return cast(Exception, failed)
    return RunEnded(end, failed.result.usage)


class AgentRunPort:
    """``AgentExecutionPort`` over the harness ``AgentRunExecutor``."""

    def __init__(
        self,
        executor: Any = None,
        *,
        origins: RunOriginRegistry,
        config: RuntimeConfig,
        ports: Any = None,
    ) -> None:
        self._config = config
        self._origins = origins
        #: The host's ``HostPortsSlot``; read when the first run starts.
        self._ports = ports
        self._built = executor
        #: The running harness cycle ticks; each one removes itself when it ends.
        self._ticks: set[asyncio.Task[None]] = set()

    @property
    def _executor(self) -> Any:
        """The harness executor, built over the host's ports at the first run."""
        if self._built is None:
            from meristem.graph import AgentRunExecutor

            ports = None if self._ports is None else self._ports.current()
            self._built = AgentRunExecutor(run_config(self._config), ports=ports)
        return self._built

    async def _executed(
        self, request: AgentExecutionRequest, ownership: Any, kwargs: dict[str, Any]
    ) -> Any:
        """The result of the harness; a run that arbora or a bound ended has none."""
        from meristem.graph import RunFailed

        from arbora.run_records import RUN_RECORDS

        try:
            result = await self._executor.execute_agent(request, **kwargs)
        except RunFailed as failed:
            raise _why_ended(ownership, failed) from None
        finally:
            # The end of a run is shown only with everything that led to it.
            await RUN_RECORDS.done(str(request.run_id))
        return _completed(ownership, result)

    def _capabilities(self, session: GraphSession, observer: Any) -> dict[str, Any]:
        """What the harness gets for this one run besides its request."""
        kwargs: dict[str, Any] = {"session": session}
        if observer is not None:
            if (
                "stream_observer"
                not in inspect.signature(self._executor.execute_agent).parameters
            ):
                raise RuntimeError("UPGRADE_REQUIRED: native run stream observer")
            kwargs["stream_observer"] = observer
        if (tool := current_tool_work()) is not None:
            # The run around this one loses no time while this one only waits.
            kwargs["outer"] = tool
        return kwargs

    async def execute_agent(
        self, request: AgentExecutionRequest, *, session: GraphSession
    ) -> AgentExecutionResult:
        ownership = current_native_run(request)
        # A run never decides an approval, also not one it asked for itself.
        session = _of_the_caller(session)
        if ownership is not None and ownership.session != session:
            raise RuntimeError("native run session does not match the host scope")
        _require_checked(request, ownership)
        observer = _bind_native_stream(request, session, ownership)
        kwargs = self._capabilities(session, observer)
        async with _usage_scope(request.run_id, session):
            with (
                run_session(session),
                self._origins.agent_run_origin_scope(
                    session, request.agent_name, request.run_id
                ),
            ):
                # This run counts its own time, so a tool that started it only waits.
                with waited_time():
                    result = await self._executed(request, ownership, kwargs)
        finished = AgentExecutionResult(
            run_id=result.run_id,
            output=with_missing(result.output, ownership),
            execution_mode=result.execution_mode,
            usage=getattr(result, "usage", None),
        )
        self._start_cycle_tick(request, session, ownership)
        return finished

    @property
    def pending_ticks(self) -> tuple[asyncio.Task[None], ...]:
        """The harness cycle ticks still running (ARBORA-HOST-R035)."""
        return tuple(self._ticks)

    def _tick_ports(self, ownership: Any) -> Any:
        """The ports a cycle tick may use, or ``None`` when no tick may start.

        The tick starts after the run ended, so a person's run has no lease and no
        checked agent for it.
        """
        if ownership is None or ownership.worker is not None or self._ports is None:
            return None
        ports = self._ports.current()
        if ports is None or ports.harness_cycle_provider() is None:
            return None
        return ports

    def _start_cycle_tick(
        self, request: AgentExecutionRequest, session: GraphSession, ownership: Any
    ) -> None:
        """Start one background tick for a finished run whose plan holds the slots.

        A failure here logs and never changes the finished run result.
        """
        try:
            ports = self._tick_ports(ownership)
            if ports is None:
                return
            from meristem.graph import RunRequest

            metadata = getattr(request, "metadata", None)
            run_request = RunRequest(
                task=str(request.task),
                agent_name=str(request.agent_name or ""),
                run_id=ownership.run_id,
                metadata={**dict(metadata or {}), "session": session},
                ports=ports,
            )
            plan = decide_run(run_request, config=self._config)
            if not _tick_due(metadata, plan):
                return
            task = asyncio.get_running_loop().create_task(
                _drive_cycle_tick(run_request, plan, ownership, self._config)
            )
        except Exception as exc:  # a tick never changes the run result
            logger.warning(
                "harness cycle tick not started for run %s: %s",
                getattr(ownership, "run_id", ""),
                type(exc).__name__,
                exc_info=True,
            )
            return
        self._ticks.add(task)
        task.add_done_callback(self._ticks.discard)


def _tick_due(metadata: Mapping[str, Any] | None, plan: Any) -> bool:
    """One tick per finished run that is not a probe and whose plan holds enough slots."""
    if metadata and metadata.get("harness_probe"):
        return False
    budget = getattr(plan, "budget", None)
    slots = getattr(budget, "candidate_slots", None)
    if slots is None:
        return False
    minimum = getattr(budget, "candidate_slots_min", None)
    return bool(slots >= (2 if minimum is None else minimum))


async def _drive_cycle_tick(
    run_request: Any, plan: Any, ownership: Any, config: RuntimeConfig
) -> None:
    """One tick under a copy of the run's trusted scope; failures log only."""
    from meristem.graph.harness_cycle import drive_cycle_tick

    from arbora.core.settings import config_dir

    try:
        with native_run_scope(
            run_id=ownership.run_id,
            task_id=ownership.task_id,
            context_id=ownership.context_id,
            work_item_id=ownership.work_item_id,
            session=ownership.session,
            claim=ownership.claim,
            owner_graph=ownership.owner_graph,
        ):
            await drive_cycle_tick(
                run_request,
                plan,
                task_class=run_request.agent_name or "agent",
                graph=None,
                config=run_config(config),
                root=config_dir() / "harness",
                mode="ask",
            )
    except Exception as exc:  # a tick never changes the run result
        logger.warning(
            "harness cycle tick of run %s failed: %s",
            ownership.run_id,
            type(exc).__name__,
            exc_info=True,
        )
