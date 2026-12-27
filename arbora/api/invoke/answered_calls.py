"""A call that a person approved is written down in the run that asked (ARBORA-OPS-R867.23).

The run that asked has often ended when the call goes out: another run of the conversation
sends it, or the person from the page. The record of the asking run says what became of
its question, so its reader needs to look nowhere else.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from arbora.api.errors import to_envelope
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.invoke.run_requests import grant_of
from arbora.core.call_ending import CallEnding, ending_of
from arbora.security.operation_result import OpError
from arbora.security.run_tool_subset import asking_run_item

__all__ = ["AnsweredCalls"]

logger = logging.getLogger(__name__)

#: Writes one record of a run: the session, the work item of the run, and the record.
Write = Callable[[Any, str, Mapping[str, Any]], Any]


def _ending(answer: Any) -> tuple[CallEnding, str | None]:
    if not isinstance(answer, OpError):
        return CallEnding.OK, None
    _status, envelope = to_envelope(
        answer, op="fleet.call", request_id="record", registry_digest="record"
    )
    return ending_of(envelope)[0], answer.code


class AnsweredCalls:
    """Adds the line to the record of the asking run, once the host has bound a writer."""

    def __init__(self) -> None:
        self._write: Write | None = None

    def bind(self, write: Write) -> None:
        self._write = write

    async def note(self, call: Any, answer: Any) -> None:
        """Write the line; a record that can not be written changes no answer."""
        if self._write is None or call.plan_ref is None:
            return
        try:
            await self._note(self._write, call, answer)
        except Exception:
            logger.warning(
                "the run that asked got no record of its call", exc_info=True
            )

    async def _note(self, write: Write, call: Any, answer: Any) -> None:
        asked_by = str((await grant_of(call)).get("asked_by_run") or "")
        # The run that asked and still runs writes its own calls.
        if not asked_by or asked_by == asking_run_item():
            return
        outcome, code = _ending(answer)
        await write(
            call.caller.session,
            asked_by,
            {
                "type": "tool_call",
                "tool_name": call.op.verb.value,
                "op": call.op.id,
                "server": str(call.arguments.get("server") or ""),
                "tool": str(call.arguments.get("tool") or ""),
                "ok": outcome is CallEnding.OK,
                "outcome": outcome.value,
                "error": code,
                "answers": approval_id_for(call.plan_ref),
                "at_ms": time.time_ns() // 1_000_000,
            },
        )
