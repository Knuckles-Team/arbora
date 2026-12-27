"""The budget of a run and of every agent below it (ARBORA-A2A-R043.4).

The first run of a tree gets it from the person who starts it, or from the operator. Each
run below only names it in its record and spends from the same account. An agent can neither
give itself a budget nor raise one. The operator can set a maximum, which no start and no
raise goes over.

When the budget is used up the work ends, and its finished steps stay finished. The person
can raise the budget while the work goes on. After its end the same call begins a new run
with the same agents, which takes the results of the finished steps over.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from arbora import work_items
from arbora.api.domain.a2a.models import A2AMessage, A2ARouteDecision
from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.core.budget_scope import OwnTree, current_tree
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.run_graph import RunGraph
from arbora.core.tree_budget import Account, Amount, TreeBudget, began_with

from .agent_start import BUDGET_KEY, DEFINITION_KEY, ROOT_KEY
from .agent_steps import GOES_ON_KEY, GRAPH_KEY, TAKEN_KEY, child_task_id
from .choice import CHOICE_KEY
from .event_log import FAILURE_KEY
from .run_lifecycle import _TERMINAL
from .step_ends import sent_calls
from .template_start import require_person

__all__ = [
    "BudgetLimits",
    "GoesOn",
    "budget_here",
    "budget_named",
    "budget_part",
    "budget_shown",
    "doers",
    "own_tree",
    "raise_budget",
]


@dataclass(frozen=True, slots=True)
class BudgetLimits:
    """What the operator says about the budget of each tree of agents."""

    #: The budget of a start that names none.
    budget: TreeBudget | None = None
    #: What no start and no raise goes over.
    most: TreeBudget | None = None
    #: Whether arbora knows what the model of the agents costs.
    priced: bool = True

    @classmethod
    def of(cls, config: Any) -> BudgetLimits:
        """The settings of the operator.

        Raises:
            ValueError: the budget of a start is over the maximum.
        """
        from arbora.agent_runs import run_config
        from arbora.core.model_registry import model_entry, model_price

        named = (config.tree_budget, config.tree_budget_max)
        budget, most = (None if one is None else TreeBudget(**one) for one in named)
        if most is not None:
            try:
                budget = most if budget is None else budget.within(most)
            except ValueError as over:
                raise ValueError(
                    f"ARBORA_TREE_BUDGET has more {over} than ARBORA_TREE_BUDGET_MAX"
                ) from None
        model = str(run_config(config).get("agent_model") or "")
        price = model_price(model_entry(model, config=config))
        return cls(budget, most, price is not None)

    def for_start(self, asked: TreeBudget | None) -> TreeBudget | None:
        """The budget that a tree begins with; ``None`` for one without a limit."""
        budget = self.budget if asked is None else self._under_most(asked)
        if self._lacks_a_price(budget):
            raise _refused(_NO_PRICE)
        return budget

    def obstacles(self) -> list[str]:
        """What keeps a start that names no budget from starting, as a person reads it."""
        return [f"{_NO_PRICE}."] if self._lacks_a_price(self.budget) else []

    def _lacks_a_price(self, budget: TreeBudget | None) -> bool:
        return budget is not None and budget.cost is not None and not self.priced

    def raised(self, now: TreeBudget, more: TreeBudget) -> None:
        """Refuse a raise over the maximum; what is not named stays as it is."""
        self._under_most(TreeBudget(**{**now.kept(), **more.kept()}))

    def _under_most(self, budget: TreeBudget) -> TreeBudget:
        if self.most is None:
            return budget
        try:
            return budget.within(self.most)
        except ValueError as over:
            limit = self.most.kept()[str(over)]
            raise _refused(f"the operator allows at most {limit} {over}") from None


#: Why a budget with a cost can start nothing.
_NO_PRICE = (
    "A cost can be no limit here, because the model has no price; "
    "an operator adds price to the model"
)


def _inherited() -> dict[str, Any] | None:
    """The budget part of a run that the working run starts; ``None`` outside a run."""
    from arbora.agent_runs import NATIVE_RUN

    scope = NATIVE_RUN.get()
    if scope is None:
        return None
    kept = getattr(scope.ownership.definition, "budget", None)
    return {} if kept is None else {BUDGET_KEY: dict(kept)}


async def budget_part(
    authority: Any,
    run_id: str,
    asked: TreeBudget | None,
    goes_on: GoesOn | None = None,
    early: Amount | None = None,
) -> dict[str, Any]:
    """What the record of a new run says about its budget; its account is open then."""
    inherited = _inherited()
    if inherited is not None:
        if asked is not None:
            raise AgentStartRefused("budget_only_by_a_person")
        return inherited
    budget = authority.limits.for_start(asked)
    if budget is None:
        return {}
    used, taken = (None, {}) if goes_on is None else (goes_on.used, goes_on.part())
    await authority.budgets.open(run_id, budget, used, early or Amount())
    return {BUDGET_KEY: budget.kept(), **taken}


@asynccontextmanager
async def own_tree(
    authority: Any, session: Any, asked: TreeBudget | None
) -> AsyncIterator[None]:
    """Work beside the runs. Inside a run it spends from the tree of that run.

    Otherwise it is a tree of its own, with the budget that a start would get. Only a
    person names one.
    """
    from arbora.agent_runs import program_beside_the_runs

    if _inherited() is not None:
        if asked is not None:
            raise AgentStartRefused("budget_only_by_a_person")
        with program_beside_the_runs():
            yield
        return
    if asked is not None:
        require_person(session)
    tree = OwnTree(f"beside:{uuid.uuid4().hex}")
    if await budget_part(authority, tree.root_run, asked):
        with tree.works(), program_beside_the_runs():
            yield
    else:
        yield


async def budget_here(authority: Any) -> dict[str, Any]:
    """The budget of the tree in which the calling work goes on."""
    from arbora.agent_runs import NATIVE_RUN

    scope = NATIVE_RUN.get()
    tree: Any = current_tree() if scope is None else scope.ownership
    if not getattr(getattr(tree, "definition", None), "budgeted", False):
        return began_with(None)
    try:
        return _shown(await authority.budgets.read(str(tree.root_run)))
    except RunEnded:
        return {"text": _UNREAD}


def budget_named(budget: TreeBudget | None) -> dict[str, Any]:
    """What the digest of a request says about its budget; nothing without one."""
    return {} if budget is None else {"budget": budget.model_dump()}


def _shown(account: Account) -> dict[str, Any]:
    spent = account.spent
    return {
        "limit": account.budget.kept(),
        "spent": {
            "tokens": spent.tokens,
            "cost": spent.cost_micros / 1_000_000,
            "seconds": spent.seconds,
            "requests_without_price": spent.unpriced,
        },
        "left": _left(account),
        "used_up": bool(account.used_up),
    }


#: The parts of an account under the names that a person reads.
_NAMES = MappingProxyType({"cost_micros": "cost"})


def _left(account: Account) -> dict[str, float]:
    left = account.left().items()
    return {_NAMES.get(name, name): _whole(name, rest) for name, rest in left}


def _whole(name: str, rest: float) -> float:
    return rest / 1_000_000 if name == "cost_micros" else round(rest, 3)


#: What a person reads when the account can not be read.
_UNREAD = "what was used could not be read"


async def budget_shown(authority: Any, item: Mapping[str, Any]) -> dict[str, Any]:
    """The budget of the tree of ``item`` as its person reads it."""
    metadata = item.get("metadata") or {}
    kept = metadata.get(BUDGET_KEY)
    if kept is None:
        return began_with(None)
    root = str(metadata.get(ROOT_KEY) or work_items.run_id_of(item))
    try:
        return _shown(await authority.budgets.read(root))
    except RunEnded:
        return {"limit": kept, "text": _UNREAD}


def _refused(reason: str) -> OperationRefused:
    return OperationRefused("INVALID_ARGUMENT", {"field": "budget", "reason": reason})


async def raise_budget(
    authority: Any, run_id: str, more: TreeBudget, key: str
) -> dict[str, Any]:
    """Raise the budget of an own run, and go on with it when it had ended for that.

    The answer names the run that works now, and its budget.
    """
    session = authority._session(OWN_WORK_SCOPE)
    require_person(session)
    engine, owner = authority.work_engine(), authority._owner_ref(session)
    item = await asyncio.to_thread(authority._admitted_item, engine, session, run_id)
    if item is None or not authority._owned(item, owner):
        raise OperationRefused("NOT_FOUND")
    metadata = item["metadata"]
    if ROOT_KEY in metadata:
        raise _refused("name the first run, which has the budget for all")
    if BUDGET_KEY not in metadata:
        raise _refused("this run has no budget, so nothing limits it")
    try:
        now = (await authority.budgets.read(run_id)).budget
        authority.limits.raised(now, more)
        if item.get("status") not in _TERMINAL:
            account = await authority.budgets.raise_to(run_id, more)
            task_id = str(item["work_item_id"]).removeprefix(work_items.RUN_ITEM)
            return _raised(run_id, task_id, account)
        return await _go_on(authority, session, item, more, key)
    except ValueError as lower:
        raise _refused(f"{lower} is not higher than the budget now") from None
    except RunEnded as unknown:
        reason = {"reason": "the budget could not be read"}
        raise OperationRefused("UNAVAILABLE", reason) from unknown


async def _go_on(
    authority: Any, session: Any, item: Mapping[str, Any], more: TreeBudget, key: str
) -> dict[str, Any]:
    """Begin a run that does what is left of an ended one."""
    run_id, metadata = work_items.run_id_of(item), item["metadata"]
    if metadata.get(FAILURE_KEY) != RunEnd.BUDGET_USED_UP:
        raise _refused("this run has ended, and not because its budget was used up")
    from .run_take_up import FILES_KEY

    if metadata.get(FILES_KEY):
        raise AgentStartRefused("run_had_files")
    before = await authority.budgets.read(run_id)
    raised = before.budget.raised_by(more)
    graph = RunGraph.of_record(metadata[GRAPH_KEY]) if GRAPH_KEY in metadata else None
    done = await asyncio.to_thread(_finished_steps, authority, session, item, graph)
    task = await authority.dispatch(
        message=_same_words(item),
        idempotency_key=f"go-on:{run_id}:{key}",
        decision=A2ARouteDecision.model_validate(metadata["a2a_route"]),
        blocking=False,
        graph=graph,
        choice=metadata.get(CHOICE_KEY),
        admitted=metadata[DEFINITION_KEY] if graph is None else None,
        budget=raised,
        goes_on=GoesOn(run_id, before, done),
    )
    now = str(task.metadata["arbora"]["runId"])
    return _raised(now, task.id, await authority.budgets.read(now))


def _raised(run_id: str, task_id: str, account: Account) -> dict[str, Any]:
    """The run that works now, the task by which its person reads it, and its budget."""
    return {"run_id": run_id, "task_id": task_id, "budget": _shown(account)}


class GoesOn:
    """What a new run takes over from the one that it goes on from."""

    def __init__(self, run_id: str, used: Account, done: Mapping[str, str]) -> None:
        self.run_id, self.used, self.done = run_id, used, done

    def part(self) -> dict[str, Any]:
        """What the record of the new run says: the ended run, and who did which step."""
        return {GOES_ON_KEY: self.run_id, TAKEN_KEY: dict(self.done)}


def doers(
    goes_on: GoesOn | None, child_of: Callable[[str], str]
) -> Callable[[str], str]:
    """The task of each step: a finished one, else the one that the new run starts."""
    done = {} if goes_on is None else goes_on.done
    return lambda step_id: done.get(step_id) or child_of(step_id)


def _same_words(item: Mapping[str, Any]) -> A2AMessage:
    metadata = item["metadata"]
    names = ("client_session_id", "client_principal")
    opening = {name: metadata.get(f"a2a_{name}") for name in names}
    return A2AMessage.model_validate(
        {
            "role": "user",
            "messageId": f"go-on:{work_items.run_id_of(item)}",
            "contextId": metadata["a2a_context_id"],
            "parts": [{"kind": "text", "text": str(metadata["description"])}],
            "metadata": {name: value for name, value in opening.items() if value},
        }
    )


def _finished_steps(
    authority: Any, session: Any, item: Mapping[str, Any], graph: RunGraph | None
) -> dict[str, str]:
    """The task that finished each step, by the id of the step.

    Refused when a run without a result sent an approved call: it would be sent again.
    """
    engine, run_id = authority.work_engine(), work_items.run_id_of(item)
    if graph is None:
        _require_nothing_sent(authority, item)
        return {}
    tenant, owner = str(session.tenant), authority._owner_ref(session)
    taken = item["metadata"].get(TAKEN_KEY) or {}
    done: dict[str, str] = {}
    for step in graph.steps:
        name = taken.get(step.step_id) or child_task_id(
            tenant, owner, run_id, step.step_id
        )
        child = authority._admitted_item(engine, session, name)
        if child is None:
            continue
        if child.get("status") == "succeeded":
            done[step.step_id] = name
        else:
            _require_nothing_sent(authority, child)
    return done


def _require_nothing_sent(authority: Any, item: Mapping[str, Any]) -> None:
    if sent_calls(authority, item, work_items.run_id_of(item)):
        raise AgentStartRefused("run_sent_calls")
