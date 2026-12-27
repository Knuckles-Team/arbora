"""What a call inside of a program does, and the question for more changes (ARBORA-PTE-R005).

The class of a call is the one that the approval, the plan and the bypass use too. So the
count of changes and the question of a person never disagree about the same call.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any, Literal

from arbora.api.mcp.caller import caller_from_session
from arbora.api.ops.agents import MORE_CHANGES_OP
from arbora.api.ops.registry_factory import served_registry
from arbora.api.registry import Effect
from arbora.security.session import use_session

__all__ = ["CallEffects", "MoreChanges"]

logger = logging.getLogger(__name__)

Kind = Literal["read", "change", "single"]
IntentCall = Callable[[str, str, dict[str, Any]], Awaitable[Any]]

#: The intents that can only read.
_READING = frozenset({"find", "ask", "why"})
_CHANGING = frozenset({"write", "act", "manage"})
#: What destroys or administers has a question of its own each time.
_OF_OPERATION: Mapping[Effect, Kind] = MappingProxyType(
    {Effect.READ: "read", Effect.WRITE: "change"}
)


class CallEffects:
    """The port ``call_effect`` of the harness; ``None`` when nobody knows."""

    def __init__(self, gateway: Callable[[], Any], run_of: Callable[[], Any]) -> None:
        self._gateway, self._run_of = gateway, run_of

    async def __call__(self, tool: str, arguments: Mapping[str, Any]) -> Kind | None:
        if tool in _READING:
            return "read"
        op_id = arguments.get("op")
        if tool not in _CHANGING or not op_id:
            return None
        if op_id == "fleet.call":
            return await self._of_connector(arguments.get("params") or {})
        return _of_operation(str(op_id))

    async def _of_connector(self, params: Mapping[str, Any]) -> Kind | None:
        """The class of the call, from the catalogue that the caller sees."""
        run, gateway = self._run_of(), self._gateway()
        if run is None or gateway is None:
            return None
        caller = caller_from_session(run.session, credential_kind="session")
        try:
            with use_session(run.session):
                found = await gateway.call_class(caller, params)
        except Exception:
            # The call itself is refused with its reason; until then it counts as a change.
            logger.debug("the class of a call is not known", exc_info=True)
            return None
        kind: Kind = found.kind.value
        return kind


def _of_operation(op_id: str) -> Kind | None:
    op = served_registry().get(op_id)
    return None if op is None else _OF_OPERATION.get(op.effect, "single")


class MoreChanges:
    """The port ``more_changes``: the program waits, and its person is asked once."""

    def __init__(self, call: IntentCall, run_of: Callable[[], Any], step: int) -> None:
        self._call, self._run_of, self._step = call, run_of, step

    async def __call__(self, program: str, tool: str, sent: int) -> int:
        """The new bound of the program; ``sent`` when the person did not say yes."""
        run_id, up_to = self._run_of().run_id, sent + self._step
        params = {"run_id": run_id, "tool": tool, "sent": sent, "up_to": up_to}
        asked = {
            "op": MORE_CHANGES_OP,
            "params": params,
            "execute": True,
            "idempotency_key": f"more:{run_id}:{program}:{sent}",
        }
        answer = await self._call(run_id, "act", asked)
        granted = isinstance(answer, Mapping) and answer.get("ok") is True
        return up_to if granted else sent
