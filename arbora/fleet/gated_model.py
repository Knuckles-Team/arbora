"""The one door to a model: every request is asked for first and takes a place.

A person's run needs its lease and the person's right for each request
(ARBORA-OPS-R021.4.5.1.2.1). A request waits while its run is paused, and until the model
has a place (ARBORA-CAPACITY-R752.2). The harness takes the place itself, so the time until
then is no work of the run; any other caller gets it with the request.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
    nullcontext,
)
from dataclasses import dataclass
from functools import partial
from typing import Any

from meristem.graph.run_clock import PlacedModel

from arbora.core.model_client import ModelClients
from arbora.core.run_end import RunEnded
from arbora.core.settings import RuntimeConfig
from arbora.core.tree_budget import ModelPrice
from arbora.fleet.budgeted_model import BudgetedModel
from arbora.fleet.model_slots import ModelSlots
from arbora.run_pauses import RunPauses
from arbora.tree_budgets import TreeBudgets

__all__ = ["ModelDoor", "model_resolver"]


def _no_run() -> Any:
    return None


@dataclass(frozen=True, slots=True)
class ModelDoor:
    """Hands out a model whose requests are held, checked and placed."""

    slots: ModelSlots | None
    pauses: RunPauses | None = None
    run_of: Callable[[], Any] = _no_run
    budgets: TreeBudgets | None = None

    def __call__(
        self, model_id: str, model: Any, price: ModelPrice | None = None
    ) -> PlacedModel:
        """``model`` behind the door; its places are those of ``model_id``.

        A request takes its place first and spends from the budget of its tree then, so a
        run that waits for a place holds nothing of the budget.
        """
        model = BudgetedModel(model, self.budgets, price, self.run_of)
        return PlacedModel(model, partial(self._place, model_id))

    @asynccontextmanager
    async def _place(self, endpoint: str) -> AsyncIterator[None]:
        run = self.run_of()
        await _recorded(run)
        async with AsyncExitStack() as held:
            try:
                await self._go_on(run)
                await held.enter_async_context(self._slot(endpoint, run))
            except RunEnded as ended:
                raise ended if run is None else run.end(ended) from None
            # A run can have been stopped, or its right have ended, while it waited.
            await _require_right()
            yield

    async def _go_on(self, run: Any) -> None:
        """Wait while a person has paused the run (ARBORA-CAPACITY-R756)."""
        pauses = self._pauses_of(run)
        if pauses is not None:
            from arbora.agent_runs import runs_above

            await pauses.hold(run, runs_above())
        await _require_right()

    def _pauses_of(self, run: Any) -> RunPauses | None:
        """A run brings the one holder that also tells its record of the pause."""
        return getattr(run, "pauses", None) or self.pauses

    def _slot(self, endpoint: str, run: Any) -> AbstractAsyncContextManager[Any]:
        if self.slots is None:
            return nullcontext()
        # A run and all runs below it are one in the line (ARBORA-CAPACITY-R752.1).
        root = getattr(run, "root_run", None)
        return self.slots.slot(endpoint, getattr(run, "run_id", None), root)


async def _recorded(run: Any) -> None:
    """What the run did until now is on its record before it goes on."""
    from arbora.run_records import RUN_RECORDS

    if run is not None:
        await RUN_RECORDS.done(str(run.run_id))


async def _require_right() -> None:
    from arbora.agent_runs import require_run_effect

    await require_run_effect()


def current_run() -> Any:
    """The native run the calling task executes under, or ``None`` outside one."""
    from arbora.agent_runs import NATIVE_RUN

    scope = NATIVE_RUN.get()
    return None if scope is None else scope.ownership


def model_resolver(
    bound: Callable[[str], Any],
    config: RuntimeConfig,
    budgets: TreeBudgets,
) -> Callable[[str], PlacedModel]:
    """Every model of this host, by its id, behind the one door.

    ``bound`` reads one binding of the served composition.
    """
    from arbora.agent_runs import resolve_model

    work_engine = partial(bound, "task_plan_work_engine")
    door = ModelDoor(
        bound("model_slots"),
        RunPauses.of(work_engine, config),
        current_run,
        budgets,
    )
    return partial(resolve_model, config=config, door=door, client=ModelClients())
