"""Which agents a request needs that names none (ARBORA-A2A-R045).

The engine decides. It first looks for a registered workflow that answers the question, then
for the one agent that speaks of it. When neither fits, or two agents fit equally well, the
assistant of the person takes the request. The run keeps why.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from types import MappingProxyType
from typing import Any

from arbora.api.domain.a2a.models import A2ARouteDecision
from arbora.api.invoke.pipeline import OperationRefused
from arbora.builtin_agents.content import DEFAULT_AGENT_IDS
from arbora.core.agent_names import FLEET_AGENT_NAME
from arbora.core.run_graph import (
    ANSWER_STEP,
    GraphInvalid,
    GraphStep,
    RunGraph,
    StepAgent,
)

from .agent_start import AgentStartRefused
from .agent_steps import GRAPH_KEY, shown_graph
from .template_start import TEMPLATE_MODE, require_person

__all__ = [
    "CHOICE_KEY",
    "AgentChoice",
    "Candidate",
    "Chosen",
    "Start",
    "choice_part",
    "plan_shown",
    "start_of",
]

#: Where the durable record of a run says how its agents were chosen.
CHOICE_KEY = "a2a_choice"
_QUESTION = "arbora.agents.choice"
_PART = "request"
_Q32 = 1 << 32
_MOST_NAMED = 8
#: The graph of a registration names an agent that has moved since.
_MOVED = frozenset({"AGENT_UNKNOWN", "AGENT_DIGEST_CHANGED", "AGENT_TAKES_NO_NEW_WORK"})
_NO_WORKFLOW = MappingProxyType(
    {
        "WORKFLOW_TIE": "two workflows fit equally well",
        "NO_WORKFLOW_FOR_QUESTION": "no stored workflow answers it",
    }
)
_NO_AGENT = MappingProxyType(
    {
        "AGENT_TIE": "two agents fit equally well, and none was chosen by chance",
        "NO_AGENT_FOR_STEP": "no single agent speaks of it",
        "EMPTY_AGENT_INDEX": "no agent takes new work",
    }
)

_ASSISTANT = A2ARouteDecision(
    agent_name=FLEET_AGENT_NAME, selection_mode="default-agent"
)

Send = Callable[[str, dict[str, Any], str], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class Candidate:
    """A workflow or an agent that the engine looked at, with its likeness from 0 to 1."""

    id: str
    score: float


@dataclass(frozen=True, slots=True)
class Chosen:
    """Who does a request, and why."""

    #: ``name``, ``workflow``, ``agent`` or ``assistant``.
    way: str
    reason: str
    id: str = FLEET_AGENT_NAME
    candidates: tuple[Candidate, ...] = ()
    #: The graph of a workflow, its agents not pinned yet.
    graph: RunGraph | None = None

    def record(self) -> dict[str, Any]:
        """What the durable record of the run says about the choice."""
        named = [asdict(one) for one in self.candidates[:_MOST_NAMED]]
        more = len(self.candidates) - len(named)
        cut = {"more": more} if more else {}
        shown = {"way": self.way, "reason": self.reason, "id": self.id}
        return {**shown, "candidates": named, **cut}

    def route(self, asked: A2ARouteDecision) -> A2ARouteDecision:
        """``asked`` with the chosen agent; a graph and the assistant keep it as it is."""
        if self.way != "agent":
            return asked
        mode = TEMPLATE_MODE if "/" in self.id else "named-agent"
        return asked.model_copy(update={"agent_name": self.id, "selection_mode": mode})


def _score(raw: Any) -> float:
    return round(int(raw or 0) / _Q32, 3)


def _ranked(record: Mapping[str, Any]) -> tuple[Candidate, ...]:
    """The workflows that the engine compared with the question; none for another one."""
    asked = {item["name"]: item["value"] for item in record["inputs"]["params"]}
    query = (asked.get("workflow_query") or {}).get("value") or {}
    ranking = query.get("ranking") or {}
    return tuple(
        Candidate(row["identity"]["workflow_id"], _score(row["score_q32"]))
        for row in ranking.get("matches") or ()
    )


def _speakers(choice: Mapping[str, Any]) -> tuple[Candidate, ...]:
    best = Candidate(choice["agent_id"], _score(choice["relevance_q32"]))
    if not choice.get("next_agent_id"):
        return (best,)
    return (
        best,
        Candidate(choice["next_agent_id"], _score(choice["next_relevance_q32"])),
    )


class _NotIt(Exception):
    """Why this way of the choice gives nobody."""

    def __init__(self, reason: str, candidates: tuple[Candidate, ...] = ()) -> None:
        super().__init__(reason)
        self.reason, self.candidates = reason, candidates


class AgentChoice:
    """Asks the engine who does a request."""

    def __init__(
        self,
        send: Send,
        *,
        graph: str,
        feature_schema: Callable[[str], Mapping[str, Any]],
        principal: Callable[[], str],
        workflows: Any = None,
    ) -> None:
        self._send, self._graph = send, graph
        self._schema, self._principal = feature_schema, principal
        #: The graphs of the use cases; ``None`` when no catalogue is bundled.
        self._workflows = workflows

    async def choose(self, text: str, session: Any) -> Chosen:
        """Who does the request ``text`` of this person."""
        try:
            require_person(session)
        except AgentStartRefused:
            return Chosen("assistant", "no person asked for this run")
        if not text.strip():
            return Chosen("assistant", "the request has no words to choose by")
        return await self._best(text.strip(), str(session.tenant))

    async def _best(self, text: str, tenant: str) -> Chosen:
        try:
            return await self._workflow(text, tenant)
        except _NotIt as none:
            first = none
        try:
            found = await self._agent(text, tenant)
        except _NotIt as none:
            found = Chosen("assistant", none.reason, candidates=none.candidates)
        return replace(found, reason=f"{first.reason}; {found.reason}")

    async def _workflow(self, text: str, tenant: str) -> Chosen:
        from medulla.decision_client import workflow_question_request

        if self._workflows is None:
            raise _NotIt("no workflow is stored")
        asked = workflow_question_request(
            tenant, _QUESTION, self._graph, text, dict(self._schema(tenant))
        )
        record = await self._answered(asked, tenant, _NO_WORKFLOW)
        ranked = _ranked(record)
        graph = replace(self._graph_of(ranked[0].id), said=text)
        return Chosen(
            "workflow", "it answers this question", ranked[0].id, ranked, graph
        )

    def _graph_of(self, name: str) -> RunGraph:
        """The graph as the catalogue has it now; the engine only says which one it is."""
        try:
            return self._workflows.graph_for_question(name)
        except OperationRefused:
            raise _NotIt(f"{name} is not in the catalogue any more") from None

    async def _agent(self, text: str, tenant: str) -> Chosen:
        from medulla.decision_client import agent_plan_request

        query = {"output_task_id": _PART, "parts": [{"id": _PART, "text": text}]}
        asked = agent_plan_request(tenant, _QUESTION, query, dict(self._schema(tenant)))
        record = await self._answered(asked, tenant, _NO_AGENT)
        [choice] = record["answer"]["value"]["agent_choices"]
        speakers = _speakers(choice)
        reason = f"it speaks of: {', '.join(choice['words'])}"
        if speakers[0].id in DEFAULT_AGENT_IDS:
            # Each of them is the assistant of the person, under the name of its door.
            return Chosen("assistant", reason, candidates=speakers)
        return Chosen("agent", reason, speakers[0].id, speakers)

    async def _answered(
        self, asked: dict[str, Any], tenant: str, reasons: Mapping[str, str]
    ) -> Mapping[str, Any]:
        """The record that answers ``asked``; ``_NotIt`` when the engine chose nobody."""
        from medulla.decision_client import verify_task_plan_receipt

        try:
            answer = await self._send("Decide", {"request": asked}, tenant)
        except Exception as refused:
            if _error_code(refused) not in _MOVED:
                raise
            raise _NotIt("an agent of the workflow that fits has changed") from refused
        body = answer if isinstance(answer, Mapping) else answer.model_dump(mode="json")
        [record] = body["records"]
        if record.get("answer") is None:
            raise _abstained(record, reasons)
        verify_task_plan_receipt(record, asked, expected_principal=self._principal())
        return dict(record)


def _error_code(refused: Exception) -> str:
    """The code of a refusal of the engine."""
    return str(getattr(refused, "code", "") or str(refused).partition(":")[0])


def _abstained(record: Mapping[str, Any], reasons: Mapping[str, str]) -> _NotIt:
    """Why the engine chose nobody; any unknown reason is a fault and not a choice."""
    [reason, *_more] = (record.get("outcome") or {}).get("reasons") or [{}]
    code = str(reason.get("code") or "")
    if code in _MOVED:
        return _NotIt("an agent of the workflow that fits has changed")
    if code not in reasons:
        raise RuntimeError(f"the engine did not choose: {code or 'no reason'}")
    detail = str(reason.get("detail") or "")
    tied = f" ({detail})" if code.endswith("_TIE") and detail else ""
    return _NotIt(reasons[code] + tied, _ranked(record))


def choice_part(choice: Mapping[str, Any] | None) -> dict[str, Any]:
    """What the durable record of a run says about its choice; nothing without one."""
    return {CHOICE_KEY: dict(choice)} if choice else {}


@dataclass(frozen=True, slots=True)
class Start:
    """What a run starts with: its agent, its graph and why."""

    route: A2ARouteDecision
    graph: RunGraph | None = None
    #: Empty when nothing was to choose.
    choice: Mapping[str, Any] = field(default_factory=dict)


async def start_of(
    authority: Any, message: Any, route: A2ARouteDecision, graph: Any, key: str
) -> Start:
    """Who does ``message``. A request that names nobody is chosen for, once for each key."""
    if graph is not None:
        named = Chosen("name", "the request names it", graph.workflow_id)
        return Start(route, graph, named.record())
    if route.selection_mode != "default-agent":
        named = Chosen("name", "the request names it", route.agent_name)
        return Start(route, None, named.record())
    choice = getattr(authority, "choice", None)
    if choice is None or message.metadata.get("assistant_profile_ref"):
        return Start(route)
    return await _earlier(authority, key) or await _chosen(
        authority, choice, message, route
    )


async def _chosen(
    authority: Any, choice: AgentChoice, message: Any, route: A2ARouteDecision
) -> Start:
    from arbora.security.session import current_session

    session = current_session()
    chosen = await choice.choose(message.task_text(), session)
    graph = chosen.graph
    if graph is not None:
        graph = await authority.agents.pinned(graph, session)
        _require_room(graph)
    return Start(chosen.route(route), graph, chosen.record())


def _require_room(graph: RunGraph) -> None:
    """Refuse a graph whose record has no room; only the person's words can do that."""
    try:
        graph.record()
    except GraphInvalid as refused:
        details = {"field": "message", "reason": refused.reason}
        raise OperationRefused("INVALID_ARGUMENT", details) from refused


async def _earlier(authority: Any, key: str) -> Start | None:
    """What the run that this key had already started was given."""
    item = await authority.run_of_key(key)
    kept = {} if item is None else item.get("metadata") or {}
    if CHOICE_KEY not in kept:
        return None
    graph = RunGraph.of_record(kept[GRAPH_KEY]) if GRAPH_KEY in kept else None
    route = A2ARouteDecision.model_validate(kept["a2a_route"])
    return Start(route, graph, kept[CHOICE_KEY])


async def plan_shown(authority: Any, text: str) -> dict[str, Any]:
    """Who would do ``text``, in which steps, and what is missing for it."""
    from arbora.security.session import current_session

    choice = authority.choice
    if choice is None:
        details = {"reason": "the choice of agents is not composed"}
        raise OperationRefused("UNAVAILABLE", details)
    session = current_session()
    chosen = await choice.choose(text, session)
    graph = chosen.graph or _alone(chosen)
    missing = await _missing(authority, graph, session)
    return {
        "choice": chosen.record(),
        "graph": shown_graph(graph.record()),
        "missing": missing,
    }


def _alone(chosen: Chosen) -> RunGraph:
    """The one step of an agent that does a request by itself."""
    mode = chosen.route(_ASSISTANT).selection_mode
    step = GraphStep(
        ANSWER_STEP, "Answer", "", agent=StepAgent(chosen.id, mode), changes=False
    )
    return RunGraph(chosen.id, (step,))


async def _missing(authority: Any, graph: RunGraph, session: Any) -> list[str]:
    """What keeps an agent of ``graph`` from starting now, one sentence for each."""
    found = []
    for agent in graph.agents:
        alone = RunGraph("", (GraphStep(ANSWER_STEP, "", "", agent=agent),))
        try:
            await authority.agents.now(alone, str(session.tenant))
        except AgentStartRefused as refused:
            found.append(refused.text)
    return found
