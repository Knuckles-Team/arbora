"""One message of a person in an ACP session, and the admission of its run."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from arbora.a2a.model_choice import MODEL_FIELD
from arbora.folder_runs import ClientSide

if TYPE_CHECKING:
    from .carried_turn import CarriedTurn


@dataclass(frozen=True)
class Turn:
    """One message of a person, and how its run is shown."""

    text: str
    observe: Callable[[Any], Any]
    session: str = ""
    agent: str = ""
    #: The folder of the person; only the host sets it, beside the message.
    client: ClientSide | None = None
    #: The turn as it goes from one connection to the next.
    carried: CarriedTurn | None = None
    #: The model that the person chose; empty for the default of arbora.
    model: str = ""

    def message(self, key: str) -> dict[str, Any]:
        said = {
            "role": "user",
            "messageId": key,
            "parts": [{"kind": "text", "text": self.text}],
        }
        if self.client is None:
            return said
        return {
            **said,
            "contextId": self.session,
            "metadata": {"agent_name": self.agent, **self._chosen()},
        }

    def _chosen(self) -> dict[str, str]:
        return {MODEL_FIELD: self.model} if self.model else {}


class Admission:
    """The receipt of a started run. A stop that came first ends the run at its admission."""

    def __init__(self) -> None:
        self.receipt: Any = None
        self.arrived = asyncio.Event()
        self._stopped = False

    def __call__(self, receipt: Any) -> None:
        self.receipt = receipt
        self.arrived.set()
        if self._stopped:
            raise asyncio.CancelledError()

    def stop(self) -> None:
        self._stopped = True

    async def task_id(self) -> str:
        """The task of the run, once it is admitted."""
        if self.receipt is None:
            await self.arrived.wait()
        return str(self.receipt.task_id)

    def unconfirmed(self) -> dict[str, Any]:
        """What a person is told when nobody knows whether the run has stopped."""
        details = {"reason": "cancellation_unconfirmed"}
        if self.receipt is not None:
            details["task_id"] = self.receipt.task_id
        return details
