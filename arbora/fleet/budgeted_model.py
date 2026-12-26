"""A model whose requests spend from the budget of their tree (ARBORA-A2A-R043.4).

A run of a tree with a budget reserves what a request can use before it is sent. Any other
request goes on as it is. The use is what the model says. When the model says nothing, or
the request ended before its answer did, the whole reservation counts.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncGenerator, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from pydantic import TypeAdapter
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelResponse
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.wrapper import WrapperModel

from arbora.agent_runs import require_run_effect
from arbora.core.budget_scope import current_tree, note_early_use
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.tool_work import timed_tool, tool_scope
from arbora.core.tree_budget import Amount, Holder, ModelPrice, Reservation
from arbora.tree_budgets import TreeBudgets

__all__ = ["BudgetedModel", "BudgetedTools"]

#: The tools of a request are sent with it, so they count as input too.
_TOOLS: TypeAdapter[Any] = TypeAdapter(list[Any])
#: A text has about one token for each four bytes; three leaves some room.
_BYTES_PER_TOKEN = 3


def _budgeted(run: Any) -> bool:
    return bool(getattr(getattr(run, "definition", None), "budgeted", False))


def _worker(run_of: Callable[[], Any]) -> Any:
    """The run that works here, or the program that a person started beside the runs."""
    return run_of() or current_tree()


def _input_tokens(
    messages: Sequence[Any], parameters: ModelRequestParameters | None
) -> int:
    """About how many tokens a request sends; its answer tells the true number."""
    sent = len(ModelMessagesTypeAdapter.dump_json(list(messages)))
    if parameters is not None:
        tools = [
            (tool.name, tool.description, tool.parameters_json_schema)
            for tool in parameters.function_tools
        ]
        sent += len(_TOOLS.dump_json(tools))
    return sent // _BYTES_PER_TOKEN + 1


@dataclass(slots=True)
class _Spending:
    """One request: what it reserved, and what it used as soon as somebody says so."""

    reserved: Amount
    price: ModelPrice | None
    used: Amount | None = None
    output: int = 0

    def says(self, usage: Any) -> None:
        """Take over what the model said; nothing when it said nothing."""
        tokens_in = int(getattr(usage, "input_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "output_tokens", 0) or 0)
        if tokens_in or tokens_out:
            self.output = tokens_out
            self.used = _amount(self.price, tokens_in, tokens_out)

    def nothing(self) -> None:
        self.used = Amount()


def _amount(price: ModelPrice | None, tokens_in: int, tokens_out: int) -> Amount:
    tokens = tokens_in + tokens_out
    if price is None:
        return Amount(tokens=tokens, unpriced=1)
    return Amount(tokens=tokens, cost_micros=price.cost_micros(tokens_in, tokens_out))


@dataclass(frozen=True, slots=True)
class _Purse:
    """Reserves and settles for the run that works here."""

    budgets: TreeBudgets
    price: ModelPrice | None

    async def _still_may(self, spending: _Spending) -> None:
        """Ask once more: the run can have been stopped while it waited for room."""
        reserved, spending.used = spending.used, Amount()
        await require_run_effect()
        spending.used = reserved

    @asynccontextmanager
    async def spend(
        self, run: Any, tokens_in: int, settings: Mapping[str, Any] | None
    ) -> AsyncGenerator[_Spending]:
        """The block in which one request of ``run`` is sent."""
        root = str(run.root_run)
        account = await self.budgets.read(root)
        if self.price is None and account.budget.cost is not None:
            raise RunEnded(RunEnd.PRICE_NOT_KNOWN)
        # Without a bound of its own, an answer can be as long as the longest until now.
        output = (settings or {}).get("max_tokens") or account.longest_output
        spending = _Spending(_amount(self.price, tokens_in, int(output)), self.price)
        holder = Holder(str(run.work_item_id), int(run.claim["fencing_token"]))
        name = uuid.uuid4().hex
        await self.budgets.reserve(root, Reservation(name, holder, spending.reserved))
        begun = time.monotonic()
        try:
            await self._still_may(spending)
            yield spending
        except ModelHTTPError:
            spending.nothing()  # the model refused the request and answered nothing
            raise
        finally:
            used = spending.reserved if spending.used is None else spending.used
            took = Amount(seconds=time.monotonic() - begun)
            await self.budgets.settle(root, name, used.plus(took), spending.output)


class BudgetedModel(WrapperModel):
    """``wrapped``, which only a tree with something left in its budget reaches."""

    def __init__(
        self,
        wrapped: Any,
        budgets: TreeBudgets | None,
        price: ModelPrice | None,
        run_of: Callable[[], Any],
    ) -> None:
        super().__init__(wrapped)
        self._price = price
        self._purse = None if budgets is None else _Purse(budgets, price)
        self._run_of = run_of

    @asynccontextmanager
    async def _spend(
        self, messages: Any, settings: Any, parameters: Any
    ) -> AsyncGenerator[_Spending]:
        run = _worker(self._run_of)
        block = self._counted if _budgeted(run) else self._noted
        tokens_in = partial(_input_tokens, messages, parameters)
        async with block(run, tokens_in, settings) as spending:
            yield spending

    @asynccontextmanager
    async def _counted(
        self, run: Any, tokens_in: Callable[[], int], settings: Any
    ) -> AsyncGenerator[_Spending]:
        try:
            if self._purse is None:
                raise RunEnded(RunEnd.BUDGET_NOT_KNOWN)
            async with self._purse.spend(run, tokens_in(), settings) as spending:
                yield spending
        except RunEnded as ended:
            raise run.end(ended) from None

    @asynccontextmanager
    async def _noted(
        self, run: Any, tokens_in: Callable[[], int], _settings: Any
    ) -> AsyncGenerator[_Spending]:
        """A request without a budget; before a run exists its use is noted for it."""
        if run is not None:
            yield _Spending(Amount(), None)
            return
        reserved = _amount(self._price, tokens_in(), 0)
        spending, begun = _Spending(reserved, self._price), time.monotonic()
        try:
            yield spending
        except ModelHTTPError:
            spending.nothing()
            raise
        finally:
            used = reserved if spending.used is None else spending.used
            note_early_use(used.plus(Amount(seconds=time.monotonic() - begun)))

    async def request(
        self,
        messages: Any,
        model_settings: Any,
        model_request_parameters: Any,
    ) -> ModelResponse:
        asked = (messages, model_settings, model_request_parameters)
        async with self._spend(*asked) as spending:
            response = await super().request(*asked)
            spending.says(response.usage)
            return response

    @asynccontextmanager
    async def request_stream(
        self,
        messages: Any,
        model_settings: Any,
        model_request_parameters: Any,
        run_context: Any = None,
    ) -> AsyncGenerator[Any]:
        asked = (messages, model_settings, model_request_parameters)
        async with (
            self._spend(*asked) as spending,
            super().request_stream(*asked, run_context) as stream,
        ):
            yield stream
            spending.says(stream.usage)


@dataclass(frozen=True, slots=True)
class BudgetedTools:
    """The block around each tool of a run; its work counts for the budget of the tree."""

    budgets: TreeBudgets
    run_of: Callable[[], Any] = field(repr=False)

    @contextmanager
    def __call__(self, work: Any) -> Iterator[None]:
        run = _worker(self.run_of)
        time_of = None
        try:
            with timed_tool() as time_of, tool_scope(work):
                yield
        finally:
            if time_of is not None and _budgeted(run):
                self.budgets.worked(str(run.root_run), time_of.worked)
