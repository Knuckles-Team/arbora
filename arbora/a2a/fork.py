"""The host side of the conversation fork (ARBORA-A2A-R001.3.1).

``chats.fork`` is an operation (:mod:`arbora.api.ops.chats_fork`); this module holds
what only the mounted A2A application can supply: the caller's conversation storage
and the SDK broker that runs a submitted turn. The host composes one :class:`ForkRuns`
as the ``a2a_fork`` service and the application binds both into it once mounted.
"""

from __future__ import annotations

from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.chats_fork import ForkStorage

__all__ = ["ForkRuns", "bind_fork_port"]


class ForkRuns:
    """The port of the served host: the shared storage and the SDK broker.

    Both exist only once the A2A application is mounted, so the host binds them
    after composition; an unbound port refuses ``UNAVAILABLE``.
    """

    def __init__(self) -> None:
        self._storage: ForkStorage | None = None
        self._broker: Any = None

    def bind(self, storage: ForkStorage, broker: Any) -> None:
        self._storage, self._broker = storage, broker

    def storage_for(self, context: Any) -> ForkStorage:
        if self._storage is None:
            raise OperationRefused("UNAVAILABLE", {"reason": "conversation storage"})
        return self._storage

    async def start_run(
        self,
        context: Any,
        *,
        context_id: str,
        task_id: str,
        message: dict[str, Any],
    ) -> str:
        if self._broker is None:
            raise OperationRefused("UNAVAILABLE", {"reason": "run worker"})
        await self._broker.run_task(
            {"id": task_id, "context_id": context_id, "message": message}
        )
        return task_id


def bind_fork_port(port: Any, storage: ForkStorage, broker: Any) -> None:
    """Hand the mounted application's storage and run worker to the host's fork port."""
    if port is not None:
        port.bind(storage, broker)
