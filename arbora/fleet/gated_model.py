"""A model whose every request is asked for first and takes a slot of its endpoint.

A person's run needs its lease and the person's right for each request
(ARBORA-OPS-R021.4.5.1.2.1). An endpoint with inference gateway slots serves a request
inside one of them (ARBORA-CAPACITY-R752).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from functools import partial
from typing import Any

from pydantic_ai.models.wrapper import WrapperModel

from arbora.agent_runs import require_run_effect
from arbora.fleet.model_slots import ModelSlots
from arbora.fleet.run_pauses import RunPauses

__all__ = ["GatedModel", "gated_models"]


class GatedModel(WrapperModel):
    """``request`` and ``request_stream`` run inside one slot of the model endpoint."""

    def __init__(
        self,
        wrapped: Any,
        *,
        endpoint: str,
        slots: ModelSlots | None,
        pauses: RunPauses | None = None,
        run_of: Callable[[], Any] = lambda: None,
    ) -> None:
        super().__init__(wrapped)
        self._endpoint, self._slots = endpoint, slots
        self._pauses, self._run_of = pauses, run_of

    async def _held(self) -> None:
        """Hold the request while a person has paused the run (ARBORA-CAPACITY-R756)."""
        if self._pauses is not None:
            await self._pauses.hold(self._run_of())
        await require_run_effect()

    def _slot(self) -> AbstractAsyncContextManager[Any]:
        if self._slots is None:
            return nullcontext()
        return self._slots.slot(self._endpoint)

    async def request(self, *args: Any, **kwargs: Any) -> Any:
        await self._held()
        async with self._slot():
            return await super().request(*args, **kwargs)

    @asynccontextmanager
    async def request_stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        await self._held()
        async with self._slot():
            async with super().request_stream(*args, **kwargs) as stream:
                yield stream


def _gated(
    model_id: str,
    *,
    resolve: Callable[[str], Any],
    slots: ModelSlots | None,
    pauses: RunPauses | None,
    run_of: Callable[[], Any],
) -> Any:
    model = resolve(model_id)
    if isinstance(model, str) and getattr(run_of(), "worker", None) is None:
        return model
    return GatedModel(
        model,
        endpoint=model_id,
        slots=slots,
        pauses=None if slots is None else pauses,
        run_of=run_of,
    )


def gated_models(
    resolve: Callable[[str], Any],
    slots: ModelSlots | None,
    pauses: RunPauses | None = None,
    run_of: Callable[[], Any] = lambda: None,
) -> Callable[[str], Any]:
    """``resolve`` with each model gated.

    A bare model id stays as it is in arbora's own runs, where the harness resolves it. A
    person's run gets it gated too.
    """
    return partial(_gated, resolve=resolve, slots=slots, pauses=pauses, run_of=run_of)
