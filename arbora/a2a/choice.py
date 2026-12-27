"""Which agents a request needs that names none (ARBORA-A2A-R045).

The engine decides. It first looks for a registered workflow that answers the question. When
none does and an agent speaks of it, a model says once which parts the question has, and the
engine gives each part its agent. A question of one part goes to the one agent that speaks of
it. When nobody fits, or two agents fit equally well, the assistant of the person takes the
request. The run keeps why.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from functools import reduce
from types import MappingProxyType
from typing import Any

from arbora.api.domain.a2a.models import A2ARouteDecision
from arbora.api.invoke.pipeline import OperationRefused
from arbora.builtin_agents.catalog import FOLDER_AGENTS
from arbora.builtin_agents.content import DEFAULT_AGENT_IDS
from arbora.core.a2a_errors import A2AIdempotencyConflict
from arbora.core.agent_names import FLEET_AGENT_NAME
from arbora.core.budget_scope import used_before_a_run
from arbora.core.run_graph import (
    ANSWER_STEP,
    GraphInvalid,
    GraphStep,
    RunGraph,
    StepAgent,
)
from arbora.core.tree_budget import Amount, limit_shown

from .agent_start import AgentStartRefused
from .agent_steps import GRAPH_KEY, shown_graph
from .question_parts import (
    ASSISTANT,
    PartsUnusable,
    Propose,
    ProposedParts,
    graph_of_parts,
    only_step,
    parts_query,
    step_agent,
    with_part_agents,
)
from .shown_plans import ShownPlan
from .template_start import require_person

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
#: Parts whose reason the record says; the graph shows the agent of each one.
_MOST_LEFT = 4
#: The abstentions that name the parts they are about.
_NAMES_PARTS = frozenset({"NO_AGENT_FOR_STEP", "AGENT_TIE"})
#: The graph of a registration names an agent that can not do its step now.
_MOVED = MappingProxyType(
    {
        "AGENT_UNKNOWN": "an agent of the plan that fits is gone",
        "AGENT_DIGEST_CHANGED": "an agent of the plan that fits has changed",
        "AGENT_TAKES_NO_NEW_WORK": "an agent of the plan that fits takes no new work",
        "AGENT_AMBIGUOUS": "an agent of the plan that fits shares its name with another one",
    }
)
#: Why an agent that fits is not chosen: only its session names it (ARBORA-BUILTIN-R097).
_NO_FOLDER = "it works only in the folder that a person opened"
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

    #: ``name``, ``workflow``, ``parts``, ``agent`` or ``assistant``.
    way: str
    reason: str
    id: str = FLEET_AGENT_NAME
    candidates: tuple[Candidate, ...] = ()
    #: The graph of a workflow or of the parts, its agents not pinned yet.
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
        mode = step_agent(self.id).mode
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

    def __init__(
        self,
        reason: str,
        candidates: tuple[Candidate, ...] = (),
        parts: Mapping[str, tuple[str, ...]] = MappingProxyType({}),
    ) -> None:
        super().__init__(reason)
        self.reason, self.candidates = reason, candidates
        #: The parts without a doer, each with the agents that are tied for it.
        self.parts = parts

    @property
    def ties_agents(self) -> bool:
        """Whether agents other than the assistant speak of it."""
        return any(set(tied) - set(DEFAULT_AGENT_IDS) for tied in self.parts.values())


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
        propose: Propose | None = None,
    ) -> None:
        self._send, self._graph = send, graph
        self._schema, self._principal = feature_schema, principal
        #: The graphs of the use cases; ``None`` when no catalogue is bundled.
        self._workflows = workflows
        #: Asks a model for the parts of a question; ``None`` where no question is split.
        self._propose = propose

    def without_a_model(self) -> AgentChoice:
        """The same choice, which never asks a model for the parts of a question."""
        return AgentChoice(
            self._send,
            graph=self._graph,
            feature_schema=self._schema,
            principal=self._principal,
            workflows=self._workflows,
        )

    async def choose(self, text: str, session: Any, agents: Any) -> Chosen:
        """Who does the request ``text`` of this person; ``agents`` knows who may start."""
        try:
            require_person(session)
        except AgentStartRefused:
            return Chosen("assistant", "no person asked for this run")
        if not text.strip():
            return Chosen("assistant", "the request has no words to choose by")
        return await self._best(text.strip(), session, agents)

    async def _best(self, text: str, session: Any, agents: Any) -> Chosen:
        try:
            return await self._workflow(text, str(session.tenant))
        except _NotIt as none:
            found = await self._without_workflow(text, session, agents)
            return replace(found, reason=f"{none.reason}; {found.reason}")

    async def _without_workflow(self, text: str, session: Any, agents: Any) -> Chosen:
        """The agents of the parts, or the one doer of the whole.

        A model is asked only when an agent speaks of the question at all, so a greeting
        costs no request.
        """
        try:
            one = await self._agent(text, str(session.tenant))
            split = _has_a_doer(one)
        except _NotIt as none:
            one = Chosen("assistant", none.reason, candidates=none.candidates)
            split = none.ties_agents
        if not split or self._propose is None:
            return one
        await agents.require_allowed(session)
        try:
            return await self._parts(text, self._propose, str(session.tenant), agents)
        except PartsUnusable as why:
            return replace(one, reason=f"{why.reason}; {one.reason}")

    async def _parts(
        self, text: str, propose: Propose, tenant: str, agents: Any
    ) -> Chosen:
        proposed = await propose(text)
        graph = graph_of_parts(text, proposed)
        ours = await agents.now(only_step(ASSISTANT), tenant)
        chosen, left = await self._doers(graph, proposed, ours.agents[0], tenant)
        doers = {row["task_id"]: row["agent_id"] for row in chosen}
        if not set(doers.values()) - set(DEFAULT_AGENT_IDS):
            raise PartsUnusable("no part has an agent of its own")
        return Chosen(
            "parts",
            "; ".join([f"it has {len(proposed.parts)} parts", *_left_to_us(left)]),
            candidates=tuple(
                Candidate(row["agent_id"], _score(row["relevance_q32"]))
                for row in chosen
            ),
            graph=with_part_agents(graph, doers),
        )

    async def _doers(
        self, graph: RunGraph, proposed: ProposedParts, ours: StepAgent, tenant: str
    ) -> tuple[list[Mapping[str, Any]], dict[str, str]]:
        """The engine's choice for each part, and why the assistant has the others."""
        from medulla.decision_client import agent_plan_request

        left: dict[str, str] = {}
        while True:
            query = parts_query(graph, proposed, ours, frozenset(left))
            schema = dict(self._schema(tenant))
            asked = agent_plan_request(tenant, _QUESTION, query, schema)
            try:
                record = await self._answered(asked, tenant, _NO_AGENT)
            except _NotIt as none:
                # The engine names the first of many and counts the others, so it is asked
                # again. Each round names at least one more part, so this ends.
                left |= _newly_left(none, graph, left)
                continue
            rows = list(record["answer"]["value"].get("agent_choices") or ())
            left |= {row["task_id"]: _NO_FOLDER for row in _in_a_folder(rows)}
            return [row for row in rows if row["task_id"] not in left], left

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
        return _of_one(speakers, reason)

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
            raise _NotIt(_MOVED[_error_code(refused)]) from refused
        body = answer if isinstance(answer, Mapping) else answer.model_dump(mode="json")
        [record] = body["records"]
        if record.get("answer") is None:
            raise _abstained(record, reasons)
        verify_task_plan_receipt(record, asked, expected_principal=self._principal())
        return dict(record)


def _newly_left(
    none: _NotIt, graph: RunGraph, left: Mapping[str, str]
) -> dict[str, str]:
    """The parts that the engine names now for the first time, each with its reason."""
    more = {
        step.step_id: _why_left(none.parts[step.step_id])
        for step in graph.steps
        if step.step_id in none.parts.keys() - left.keys()
    }
    if not more:
        raise PartsUnusable(none.reason) from none
    return more


def _in_a_folder(rows: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The choices of an agent that can not start outside a folder."""
    return [row for row in rows if row["agent_id"] in FOLDER_AGENTS]


def _of_one(speakers: tuple[Candidate, ...], reason: str) -> Chosen:
    """The best speaker, or the assistant when that one can not start here."""
    best = speakers[0].id
    if best in FOLDER_AGENTS:
        return Chosen("assistant", f"{best}: {_NO_FOLDER}", candidates=speakers)
    return Chosen("agent", reason, best, speakers)


def _has_a_doer(one: Chosen) -> bool:
    """Whether an agent that can start here speaks of the question."""
    able = [row.id for row in one.candidates if row.id not in FOLDER_AGENTS]
    return bool(able) and able[0] not in DEFAULT_AGENT_IDS


def _error_code(refused: Exception) -> str:
    """The code of a refusal of the engine."""
    return str(getattr(refused, "code", "") or str(refused).partition(":")[0])


def _abstained(record: Mapping[str, Any], reasons: Mapping[str, str]) -> _NotIt:
    """Why the engine chose nobody; any unknown reason is a fault and not a choice."""
    [reason, *_more] = (record.get("outcome") or {}).get("reasons") or [{}]
    code = str(reason.get("code") or "")
    if code in _MOVED:
        return _NotIt(_MOVED[code])
    if code not in reasons:
        raise RuntimeError(f"the engine did not choose: {code or 'no reason'}")
    detail = str(reason.get("detail") or "")
    tied = f" ({detail})" if code.endswith("_TIE") and detail else ""
    return _NotIt(reasons[code] + tied, _ranked(record), _parts_without(code, detail))


def _parts_without(code: str, detail: str) -> dict[str, tuple[str, ...]]:
    """The parts that the engine names, ``a; b`` or ``a: one, two``, with the tied agents."""
    if code not in _NAMES_PARTS:
        return {}
    rows = (row.partition(": ") for row in detail.split("; ") if row)
    return {part: tuple(filter(None, tied.split(", "))) for part, _, tied in rows}


def _why_left(tied: tuple[str, ...]) -> str:
    return f"{' and '.join(tied)} fit equally well" if tied else "no agent speaks of it"


def _left_to_us(left: Mapping[str, str]) -> list[str]:
    """What the record says about the parts that the assistant does itself."""
    told = [
        f"the assistant does {part}, because {why}"
        for part, why in list(left.items())[:_MOST_LEFT]
    ]
    more = len(left) - len(told)
    return [*told, f"and {more} more"] if more else told


def choice_part(choice: Mapping[str, Any] | None) -> dict[str, Any]:
    """What the durable record of a run says about its choice; nothing without one."""
    return {CHOICE_KEY: dict(choice)} if choice else {}


def _held(**named: Any) -> dict[str, Any]:
    """What is there; a run service is not told about the rest."""
    return {name: value for name, value in named.items() if value}


@dataclass(frozen=True, slots=True)
class Start:
    """What a run starts with: its agent, its graph and why."""

    route: A2ARouteDecision
    graph: RunGraph | None = None
    #: Empty when nothing was to choose.
    choice: Mapping[str, Any] = field(default_factory=dict)
    #: The revision of the one agent of a plan that the person was shown.
    admitted: str | None = None
    #: What the model used for the choice, before there was a run.
    used: Amount = Amount()

    def part(self) -> dict[str, Any]:
        """What the run service is told beside the agent."""
        held = _held(admitted=self.admitted, early=self.used)
        return {"graph": self.graph, "choice": self.choice, **held}


async def start_of(
    authority: Any,
    message: Any,
    route: A2ARouteDecision,
    graph: Any,
    key: str,
    plan: str | None = None,
) -> Start:
    """Who does ``message``. A request that names nobody is chosen for, once for each key.

    ``plan`` is the reference of a plan that the person was shown; exactly that one starts.
    """
    named = _named(message, route, graph)
    if plan is not None:
        return await _as_shown(authority, message, route, named, key, plan)
    choice = getattr(authority, "choice", None)
    if named is not None or choice is None:
        return named or Start(route)
    return await _earlier(authority, key) or await _chosen_once(
        authority, choice, message, route, key
    )


def _named(message: Any, route: A2ARouteDecision, graph: Any) -> Start | None:
    """The workflow, the agent or the assistant's profile that a request names itself."""
    reason = "the request names it"
    if graph is not None:
        return Start(route, graph, Chosen("name", reason, graph.workflow_id).record())
    if route.selection_mode != "default-agent":
        return Start(route, None, Chosen("name", reason, route.agent_name).record())
    if message.metadata.get("assistant_profile_ref"):
        return Start(route)
    return None


def _not_the_plan(name: str, reason: str) -> OperationRefused:
    return OperationRefused("INVALID_ARGUMENT", {"field": name, "reason": reason})


async def _as_shown(
    authority: Any,
    message: Any,
    route: A2ARouteDecision,
    named: Start | None,
    key: str,
    plan: str,
) -> Start:
    """The plan as it was shown. Nothing is chosen again, and no model is asked."""
    from arbora.security.session import current_session

    if named is not None:
        raise _not_the_plan("plan", "a plan already says who does the request")
    if earlier := await _earlier(authority, key, plan):
        return earlier
    session: Any = current_session()
    require_person(session)
    shown = await authority.plans.read(session, plan)
    if message.task_text().strip() != shown.question:
        raise _not_the_plan("message", "the plan was shown for another question")
    await _require_unchanged(authority.agents, shown.graph, str(session.tenant))
    choice = {**shown.choice, "plan": plan}
    if not shown.alone:
        return Start(route, shown.graph, choice, used=shown.used)
    [agent] = shown.graph.agents
    if agent.mode != "default-agent":
        alone = {"agent_name": agent.agent_id, "selection_mode": agent.mode}
        route = route.model_copy(update=alone)
    return Start(route, None, choice, agent.definition_digest, shown.used)


async def _require_unchanged(agents: Any, graph: RunGraph, tenant: str) -> None:
    """Refuse a plan of which an agent changed or may not start any more."""
    try:
        now = await agents.now(graph, tenant)
    except AgentStartRefused as refused:
        if refused.code != "POLICY_DENIED":
            raise  # it could not be checked at the moment
        raise AgentStartRefused("plan_agent_gone", agent=refused.agent) from refused
    for shown, found in zip(graph.agents, now.agents, strict=True):
        if shown != found:
            raise AgentStartRefused("plan_agent_changed", agent=shown.agent_id)


async def _chosen_once(
    authority: Any, choice: AgentChoice, message: Any, route: A2ARouteDecision, key: str
) -> Start:
    start = await _chosen(authority, choice, message, route)
    if start.choice["way"] != "parts":
        return start
    # A model takes its time and proposes something else each time. When the same request
    # came again meanwhile, the run that it started has the parts.
    earlier = await _earlier(authority, key)
    return start if earlier is None else replace(earlier, used=start.used)


async def _chosen(
    authority: Any, choice: AgentChoice, message: Any, route: A2ARouteDecision
) -> Start:
    from arbora.security.session import current_session

    session = current_session()
    chosen, used = await _choose(authority, choice, message.task_text(), session)
    graph = chosen.graph
    if graph is not None:
        graph = await authority.agents.pinned(graph, session)
        _require_room(graph)
    return Start(chosen.route(route), graph, chosen.record(), used=used)


async def _choose(
    authority: Any, choice: AgentChoice, text: str, session: Any
) -> tuple[Chosen, Amount]:
    """The choice, and what the model used for it."""
    with used_before_a_run() as noted:
        chosen = await choice.choose(text, session, authority.agents)
    return chosen, reduce(Amount.plus, noted, Amount())


def _require_room(graph: RunGraph) -> None:
    """Refuse a graph whose record has no room; only the person's words can do that."""
    try:
        graph.record()
    except GraphInvalid as refused:
        details = {"field": "message", "reason": refused.reason}
        raise OperationRefused("INVALID_ARGUMENT", details) from refused


async def _earlier(authority: Any, key: str, plan: str | None = None) -> Start | None:
    """What the run that this key had already started was given.

    The same key with another plan is another request.
    """
    item = await authority.run_of_key(key)
    kept = {} if item is None else item.get("metadata") or {}
    if CHOICE_KEY not in kept:
        return None
    _require_same_plan(kept[CHOICE_KEY], plan)
    graph = RunGraph.of_record(kept[GRAPH_KEY]) if GRAPH_KEY in kept else None
    route = A2ARouteDecision.model_validate(kept["a2a_route"])
    return Start(route, graph, kept[CHOICE_KEY])


def _require_same_plan(choice: Mapping[str, Any], plan: str | None) -> None:
    if choice.get("plan") != plan:
        raise A2AIdempotencyConflict("idempotency key conflicts with another plan")


async def plan_shown(authority: Any, text: str) -> dict[str, Any]:
    """Who would do ``text``, in which steps, and what is missing for it.

    A plan that could start now is kept, and its reference starts exactly it.
    """
    from arbora.security.session import current_session

    choice = authority.choice
    if choice is None:
        details = {"reason": "the choice of agents is not composed"}
        raise OperationRefused("UNAVAILABLE", details)
    session = current_session()
    chosen, used = await _choose(authority, choice, text, session)
    graph, missing = await _pinned(authority, chosen.graph or _alone(chosen), session)
    missing += authority.limits.obstacles()
    _require_room(graph)
    alone = chosen.graph is None
    shown = ShownPlan(text.strip(), graph, alone, chosen.record(), used)
    return {
        "choice": chosen.record(),
        "graph": shown_graph(graph.record()),
        "missing": missing,
        "budget": limit_shown(authority.limits.budget),
        **await _kept(authority, session, shown, missing),
    }


async def _kept(
    authority: Any, session: Any, shown: ShownPlan, missing: list[str]
) -> dict[str, Any]:
    """The reference that starts the plan; none while something is missing."""
    if missing:
        return {}
    return dict(await authority.plans.keep(session, shown))


def _alone(chosen: Chosen) -> RunGraph:
    """The one step of an agent that does a request by itself."""
    mode = chosen.route(_ASSISTANT).selection_mode
    step = GraphStep(
        ANSWER_STEP, "Answer", "", agent=StepAgent(chosen.id, mode), changes=False
    )
    return RunGraph(chosen.id, (step,))


async def _pinned(
    authority: Any, graph: RunGraph, session: Any
) -> tuple[RunGraph, list[str]]:
    """``graph`` with each agent in its present revision, and what keeps one from starting."""
    found: dict[StepAgent, StepAgent] = {}
    missing = []
    for agent in graph.agents:
        try:
            now = await authority.agents.now(only_step(agent), str(session.tenant))
            found[agent] = now.agents[0]
        except AgentStartRefused as refused:
            missing.append(refused.text)
    return graph.with_agents(lambda agent: found.get(agent, agent)), missing
