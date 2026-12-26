"""The catalogue's use cases served as native fastmcp prompts (ARBORA-FLEET-R099).

Each use case becomes a native prompt named ``usecase/<id>`` in the
ARBORA-FLEET-R044.2 shape: a title, tags, and ``_meta`` under
``team.knuckles/usecase`` carrying the id, availability, required connectors with
their minimum versions, agent ids, the step graph, the changes and who approves them,
and the workflow to start (ARBORA-FLEET-R099.1). ``prompts/get`` returns the directive
that starts ``agents.run`` with this workflow (ARBORA-FLEET-R099.7): the agents of the
case do its steps, and the run itself asks before each change.

What is served, and when (ARBORA-FLEET-R099.2, R099.3, R127):

- ``planned`` cases are never served.
- A case that needs no connector is served from the first start.
- A connector case is served when every connector it requires is admitted and
  its agents exist; a ``next_release`` case additionally only when every
  connector's running version satisfies its minimum version.
- An arbora built-in agent a case names counts only while the built-in is
  offered, that is while its capabilities have providers.
- Onboarding a connector adds the cases it completes, removal withdraws the
  cases that need it, and each change sends the prompts list-changed
  notification.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from fastmcp.prompts import Prompt
from packaging.version import InvalidVersion, Version

from arbora.fleet.session_notifications import (
    DOOR,
    ChangeSurface,
    ListChangeLedger,
    publish,
)
from arbora.usecase.catalogue import (
    ARBORA_OWNER,
    BUILTIN_PREFIX,
    CaseStep,
    UsecaseCase,
    UsecaseCatalogue,
    served_agent_prompts,
    uncovered_builtin_agents,
)
from arbora.usecase.run_graphs import (
    WORKFLOW_PREFIX,
    asked_inputs,
    render_answer_form,
)
from arbora.usecase.step_graph import step_graph_for
from arbora.work_items import TransitionRefused

logger = logging.getLogger(__name__)

__all__ = [
    "USECASE_META_KEY",
    "USECASE_PROMPT_PREFIX",
    "UsecasePromptChange",
    "UsecasePromptController",
    "build_usecase_prompt",
    "render_usecase_directive",
    "serve_builtin_agents",
    "servable",
    "usecase_prompt_name",
]

#: The reverse-DNS ``_meta`` key carrying a use-case prompt's contract.
USECASE_META_KEY = "team.knuckles/usecase"

#: Every served prompt of this family is named ``usecase/<id>``.
USECASE_PROMPT_PREFIX = WORKFLOW_PREFIX


def usecase_prompt_name(case_id: str) -> str:
    """The prompt name of one case (ARBORA-FLEET-R099.1)."""
    return f"{USECASE_PROMPT_PREFIX}{case_id}"


def _satisfies(running: str | None, minimum: str) -> bool:
    if not minimum:
        return False
    try:
        return running is not None and Version(running) >= Version(minimum)
    except InvalidVersion:
        return False


def _builtins_offered(case: UsecaseCase, offered: frozenset[str] | None) -> bool:
    if offered is None:
        return True
    stems = (agent.rsplit("/", 1)[1] for agent in case.agent_refs(ARBORA_OWNER))
    return all(
        stem.removeprefix(BUILTIN_PREFIX) in offered
        for stem in stems
        if stem.startswith(BUILTIN_PREFIX)
    )


def _versions_satisfy(case: UsecaseCase, versions: Mapping[str, str]) -> bool:
    if case.availability != "next_release":
        return True
    return all(_satisfies(versions.get(c.id), c.min_version) for c in case.connectors)


def servable(
    case: UsecaseCase,
    admitted: frozenset[str],
    versions: Mapping[str, str],
    offered_builtins: frozenset[str] | None,
) -> bool:
    """True when this case may be served now (ARBORA-FLEET-R099.2, R099.3, R127)."""
    return (
        case.availability != "planned"
        and all(connector in admitted for connector in case.connector_ids)
        and _versions_satisfy(case, versions)
        and _builtins_offered(case, offered_builtins)
    )


MACHINE = "ServedCase"
SERVED_CASE_TRANSITION_ILLEGAL = "SERVED_CASE_TRANSITION_ILLEGAL"


class ServedCaseState(StrEnum):
    """Whether a case is served as a prompt now; a cache of ``servable``, never stored."""

    HIDDEN = "Hidden"
    SERVED = "Served"


class ServedCaseEvent(StrEnum):
    """The facts of a refresh that can change whether a case is servable."""

    CONNECTOR_ADMITTED = "connector_admitted"
    CONNECTOR_WITHDRAWN = "connector_withdrawn"
    VERSION_REPORTED = "version_reported"
    BUILTIN_OFFERED = "builtin_offered"
    BUILTIN_WITHDRAWN = "builtin_withdrawn"


INITIAL = ServedCaseState.HIDDEN

#: Every legal (state, event, servable) triple and the state it leads to. Every
#: event keeps a state whose guard still agrees and sends no notice.
EDGES: Mapping[tuple[ServedCaseState, ServedCaseEvent, bool], ServedCaseState] = (
    MappingProxyType(
        {
            (state, event, servable): (
                ServedCaseState.SERVED if servable else ServedCaseState.HIDDEN
            )
            for state in ServedCaseState
            for event in ServedCaseEvent
            for servable in (True, False)
        }
    )
)


class ServedCaseTransitionIllegal(TransitionRefused):
    """A case state or event outside the closed machine; nothing changes."""

    code = SERVED_CASE_TRANSITION_ILLEGAL

    def __init__(self, state: object, event: object) -> None:
        super().__init__(MACHINE, str(state), str(event), "illegal edge")
        self.args = (
            f"{SERVED_CASE_TRANSITION_ILLEGAL}: state {state} does not accept event {event}",
        )


def transition(
    state: ServedCaseState, event: ServedCaseEvent, servable: bool
) -> ServedCaseState:
    """The state the case reaches when ``event`` is seen and ``servable`` is its guard."""
    try:
        return EDGES[(state, event, servable)]
    except KeyError:
        raise ServedCaseTransitionIllegal(state, event) from None


@dataclass(frozen=True, slots=True)
class RefreshFacts:
    """The facts of one refresh the served set is computed from."""

    admitted: frozenset[str]
    versions: Mapping[str, str]
    offered_builtins: frozenset[str] | None


def _cause(previous: RefreshFacts | None, facts: RefreshFacts) -> ServedCaseEvent:
    """The event a refresh stands for, from what changed since the one before."""
    if previous is None or previous.admitted != facts.admitted:
        grew = previous is None or bool(facts.admitted - previous.admitted)
        return (
            ServedCaseEvent.CONNECTOR_ADMITTED
            if grew
            else ServedCaseEvent.CONNECTOR_WITHDRAWN
        )
    if previous.versions != facts.versions:
        return ServedCaseEvent.VERSION_REPORTED
    old, new = (
        previous.offered_builtins or frozenset(),
        facts.offered_builtins or frozenset(),
    )
    if new - old or (previous.offered_builtins is None) != (
        facts.offered_builtins is None
    ):
        return ServedCaseEvent.BUILTIN_OFFERED
    return ServedCaseEvent.BUILTIN_WITHDRAWN


def reconcile(
    cases: Iterable[UsecaseCase],
    states: Mapping[str, ServedCaseState],
    facts: RefreshFacts,
    previous: RefreshFacts | None = None,
) -> dict[str, ServedCaseState]:
    """The state of every case after one refresh: the one function that decides the edges.

    ``servable`` is the guard. A case labelled ``planned`` is never servable, so
    it never leaves ``Hidden``.
    """
    event = _cause(previous, facts)
    return {
        case.id: transition(
            states.get(case.id, INITIAL),
            event,
            servable(case, facts.admitted, facts.versions, facts.offered_builtins),
        )
        for case in cases
    }


def _inputs(case: UsecaseCase) -> dict[str, str]:
    """What the person has to say, by step: the thing itself, else the label of the step."""
    things = {step.id: step.source.ref for step in case.steps if step.source}
    return {
        name: things.get(name) or label for name, label in asked_inputs(case).items()
    }


def _directive_inputs(case: UsecaseCase) -> list[str]:
    asked = _inputs(case)
    if not asked:
        return []
    named = [f"- `{step}`: {label}" for step, label in asked.items()]
    return ["Ask the person for these inputs first, and do not guess:", *named, ""]


def _call_line(step: CaseStep) -> str:
    if step.operation is not None:
        return f"`{step.operation['id']}`"
    return f"{step.connector}/{step.tool}"


def _changes(case: UsecaseCase) -> list[dict[str, Any]]:
    """The steps that change something, with who approves each of them."""
    who = {approval.step: approval.who for approval in case.approvals}
    return [
        {
            "step": step.id,
            "label": step.label or step.id,
            "who": who.get(step.id, ""),
            "call": _call_line(step),
        }
        for step in case.steps
        if step.kind == "act"
    ]


def _directive_changes(case: UsecaseCase) -> list[str]:
    changes = _changes(case)
    if not changes:
        return []
    named = [
        f"- {c['label']}: {c['call']} (who approves: {c['who'] or 'the person'})"
        for c in changes
    ]
    return ["The run asks a person before each of these changes:", *named, ""]


def _start_request(case: UsecaseCase) -> dict[str, Any]:
    """The start of the case by its name; the client only fills in the inputs."""
    message = {
        "role": "user",
        "messageId": uuid.uuid4().hex,
        "parts": [{"kind": "text", "text": case.question}],
    }
    inputs = {step: f"<{label}>" for step, label in _inputs(case).items()}
    workflow = {"id": usecase_prompt_name(case.id), "inputs": inputs}
    return {"message": message, "workflow": workflow, "blocking": False}


def _opening_lines(case: UsecaseCase) -> list[str]:
    lines = [case.title or case.id, "", case.question, ""]
    if case.agents:
        lines += ["These agents do the steps:", *(f"- {a}" for a in case.agents), ""]
    return lines


def render_usecase_directive(case: UsecaseCase) -> str:
    """The prompt text: start the workflow of the case, and follow its one run.

    Derived only from the case; it names no agent, tool or step the catalogue does not
    hold (ARBORA-FLEET-R099.7).
    """
    request = json.dumps(_start_request(case), sort_keys=True)
    return "\n".join(
        [
            *_opening_lines(case),
            *_directive_inputs(case),
            *_directive_changes(case),
            "Choose one `idempotency_key` for this start, and send it beside `op` with "
            "each call of it. So the start happens once. Send `require_plan=true` with "
            "the first call, so that it only shows a preview.",
            "Start the workflow with `act` on `agents.run` and these params:",
            request,
            "Show the preview to the person. After the person agreed, send exactly the "
            "same call again, and add the `plan_ref` of the preview and "
            "`execute=true`.",
            "Arbora starts the agents, in the order of the graph. Do no step yourself.",
            "Read the run with `ask` on `agents.tasks.get` until it ended. When a step "
            "waits for an approval, tell the person; you can not approve it.",
            "The answer of the run has this form. Give it as it is, and report a refusal "
            "by its code instead of working around the door:",
            render_answer_form(case),
        ]
    )


def _usecase_meta(case: UsecaseCase) -> dict[str, Any]:
    return {
        "id": case.id,
        "availability": case.availability,
        "connectors": [c.model_dump() for c in case.connectors],
        "agents": list(case.agents),
        "step_graph": step_graph_for(case).as_task_graph(),
        "approvals": _changes(case),
        "workflow": {
            "id": usecase_prompt_name(case.id),
            "inputs": _inputs(case),
        },
    }


def build_usecase_prompt(case: UsecaseCase) -> Prompt:
    """One case as a native prompt (the ARBORA-FLEET-R044.2 shape)."""

    def render() -> str:
        return render_usecase_directive(case)

    return Prompt.from_function(
        render,
        name=usecase_prompt_name(case.id),
        title=case.title or case.id,
        description=case.question,
        tags={"prompt", "usecase", "native" if case.is_native else "connector"},
        meta={USECASE_META_KEY: _usecase_meta(case)},
    )


@dataclass(frozen=True, slots=True)
class UsecasePromptChange:
    """What one refresh added and withdrew (ARBORA-FLEET-R099.3)."""

    added: tuple[str, ...] = ()
    withdrawn: tuple[str, ...] = ()

    @property
    def any(self) -> bool:
        return bool(self.added or self.withdrawn)


class UsecasePromptController:
    """Serves the catalogue's questions on one MCP server, gated on admission.

    ``admitted_servers`` is the multiplexer's admitted set — the same set the
    onboarding pass admits connectors against. The controller registers the
    native questions at construction (ARBORA-FLEET-R099.2), registers a
    connector question when its last required connector is admitted and removes
    it when one is withdrawn (ARBORA-FLEET-R099.3), and notifies listening
    clients of every change through the prompts list-changed notification.
    """

    def __init__(
        self,
        mcp: Any,
        catalogue: UsecaseCatalogue,
        admitted_servers: Callable[[], Iterable[str]],
        versions: Callable[[], Mapping[str, str]] = dict,
        offered_builtins: Callable[[], Iterable[str]] | None = None,
    ) -> None:
        self._mcp = mcp
        #: Who is owed a prompts notice (ARBORA-FLEET-R102.1).
        self.ledger = ListChangeLedger()
        self._catalogue = catalogue
        self._admitted = admitted_servers
        self._versions = versions
        self._offered = offered_builtins
        self._served: dict[str, Prompt] = {}
        self._facts: RefreshFacts | None = None

    @property
    def served_question_ids(self) -> frozenset[str]:
        return frozenset(self._served)

    def served_cases(self) -> tuple[UsecaseCase, ...]:
        """The cases that are served now."""
        return tuple(self._catalogue.case(case_id) for case_id in sorted(self._served))

    def uncovered_agents(self) -> tuple[str, ...]:
        """The built-in agents no listed question names (ARBORA-FLEET-R099.4)."""
        return uncovered_builtin_agents(self._catalogue, served_agent_prompts())

    def refresh(self) -> UsecasePromptChange:
        """Align the served prompts with the admitted set; return the change."""
        facts = RefreshFacts(
            admitted=frozenset(self._admitted()),
            versions=dict(self._versions()),
            offered_builtins=None
            if self._offered is None
            else frozenset(self._offered()),
        )
        states = reconcile(
            self._catalogue.cases,
            {qid: ServedCaseState.SERVED for qid in self._served},
            facts,
            self._facts,
        )
        self._facts = facts
        wanted = {
            qid for qid, state in states.items() if state is ServedCaseState.SERVED
        }
        added: list[str] = []
        withdrawn: list[str] = []
        for question_id in sorted(wanted - self._served.keys()):
            case = self._catalogue.case(question_id)
            prompt = build_usecase_prompt(case)
            self._mcp.add_prompt(prompt)
            self._served[question_id] = prompt
            added.append(question_id)
        for question_id in sorted(self._served.keys() - wanted):
            self._mcp.local_provider.remove_prompt(usecase_prompt_name(question_id))
            del self._served[question_id]
            withdrawn.append(question_id)
        if added or withdrawn:
            logger.info(
                "use-case prompts: added %s, withdrew %s (%d served)",
                added,
                withdrawn,
                len(self._served),
            )
        return UsecasePromptChange(tuple(added), tuple(withdrawn))

    async def refresh_and_notify(self) -> UsecasePromptChange:
        """Refresh, and send the prompts list-changed notification on a change.

        Delivery follows the two paths the MCP server has: a request in flight
        answers through its context, and a background refresh (the onboarding
        pass runs off the serving loop) publishes through the server's own
        notification, which reaches every listening client.
        """
        change = self.refresh()
        if not change.any:
            return change
        try:
            from fastmcp.server.dependencies import get_context
            from mcp import types as mcp_types

            context = get_context()
            await context.send_notification(mcp_types.PromptListChangedNotification())
        except RuntimeError:
            # No request in flight: the server-level publish below carries it.
            pass
        except Exception as exc:
            logger.warning(
                "use-case prompts list-changed notification failed to send: %s",
                type(exc).__name__,
                exc_info=True,
            )
        self.ledger.changed([DOOR], ChangeSurface.PROMPTS)
        await publish(
            self.ledger, ChangeSurface.PROMPTS, self._mcp.notify_prompts_changed
        )
        return change

    def use_ledger(self, ledger: ListChangeLedger) -> None:
        """Share the door's ledger, so one notice covers both sources of change."""
        self.ledger = ledger


def serve_builtin_agents(
    mcp: Any,
    catalogue: UsecaseCatalogue,
    admitted: Callable[[], Iterable[str]],
    versions: Callable[[], Mapping[str, str]] = dict,
    offered_builtins: Callable[[], Iterable[str]] | None = None,
) -> UsecasePromptController:
    """Bind the controller and serve the native questions at once.

    The fresh-install first start (ARBORA-FLEET-R099.2): the native questions
    are listed before any connector is onboarded, and the built-in agents
    coverage of ARBORA-FLEET-R099.4 is reported by name when the catalogue
    leaves one of arbora's own prompts without a question.
    """
    controller = UsecasePromptController(
        mcp, catalogue, admitted, versions, offered_builtins
    )
    controller.refresh()
    uncovered = controller.uncovered_agents()
    if uncovered:
        logger.warning(
            "use-case catalogue leaves built-in agents without a use case: %s",
            ", ".join(f"{ARBORA_OWNER}/prompts/{stem}" for stem in uncovered),
        )
    return controller
