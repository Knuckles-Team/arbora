"""A model whose every request takes an inference gateway slot (ARBORA-CAPACITY-R752)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from pydantic_ai.models.wrapper import WrapperModel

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
        slots: ModelSlots,
        pauses: RunPauses | None = None,
        run_of: Callable[[], str | None] = lambda: None,
    ) -> None:
        super().__init__(wrapped)
        self._endpoint, self._slots = endpoint, slots
        self._pauses, self._run_of = pauses, run_of

    async def _held(self) -> None:
        """Hold the request while a person has paused the run (ARBORA-CAPACITY-R756)."""
        if self._pauses is not None:
            await self._pauses.hold(self._run_of())

    async def request(self, *args: Any, **kwargs: Any) -> Any:
        await self._held()
        async with self._slots.slot(self._endpoint):
            return await super().request(*args, **kwargs)

    @asynccontextmanager
    async def request_stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        await self._held()
        async with self._slots.slot(self._endpoint):
            async with super().request_stream(*args, **kwargs) as stream:
                yield stream


def gated_models(
    resolve: Callable[[str], Any],
    slots: ModelSlots | None,
    pauses: RunPauses | None = None,
    run_of: Callable[[], str | None] = lambda: None,
) -> Callable[[str], Any]:
    """``resolve`` with each registry endpoint's model gated; a bare model id stays as is."""
    if slots is None:
        return resolve

    def gated(model_id: str) -> Any:
        model = resolve(model_id)
        if isinstance(model, str):
            return model
        return GatedModel(
            model, endpoint=model_id, slots=slots, pauses=pauses, run_of=run_of
        )

    return gated
