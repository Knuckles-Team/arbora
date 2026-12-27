"""What became of a call that a stop of its run cut off (ARBORA-PTE-R005.1).

Only a call that waited for a person can be told: its question stands in the record of the
run. It is sent once after the yes. Of any other change nobody knows the end, and it is
never sent again.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

from arbora.api.invoke.asked_questions import QuestionState
from arbora.core.call_ending import CallEnding, ending_of
from arbora.mcp_server.step_approval import (
    approved_plan,
    keep_a_no,
    not_approved,
    put_aside,
)
from arbora.security.proposer import proposer_of

if TYPE_CHECKING:
    from meristem.host_ports import CutOffCall, CutOffEnd

__all__ = ["CutOff"]

#: How the harness names the end of the approved call.
_ENDS: Mapping[CallEnding, Literal["done", "failed", "unclear"]] = MappingProxyType(
    {
        CallEnding.OK: "done",
        CallEnding.WITHHELD: "done",
        CallEnding.FAILED: "failed",
        CallEnding.UNKNOWN: "unclear",
    }
)

IntentCall = Callable[[str, str, dict[str, Any]], Awaitable[Any]]


class CutOff:
    """The port ``cut_off_calls`` of the harness, for the run that works here."""

    def __init__(self, call: IntentCall, run_of: Callable[[], Any]) -> None:
        self._call, self._run_of = call, run_of

    async def __call__(self, cut: CutOffCall) -> CutOffEnd:
        from meristem.host_ports import CutOffEnd

        run = self._run_of()
        waits = getattr(run, "waits", None)
        asked = None if waits is None else waits.question_of(cut.tool, cut.arguments)
        if waits is None or asked is None:
            return CutOffEnd("unclear")
        principal, _kind = proposer_of(run.session)
        state = await run.history.questions.state(
            run.session.tenant, principal, run.work_item_id, asked
        )
        if state is QuestionState.OPEN:
            put_aside(run, asked)
            return CutOffEnd("waits", reference=asked)
        keep_a_no(waits, state, asked, cut.tool, cut.arguments)
        # Nothing takes the question for an open one once its call can be on its way.
        await waits.over(asked)
        if state is QuestionState.SENT:
            return CutOffEnd("unclear")
        if state is not QuestionState.APPROVED:
            return CutOffEnd("refused", not_approved(state, asked))
        plan = approved_plan(cut.arguments, asked)
        answer = await self._call(cut.run_id, cut.tool, plan)
        return CutOffEnd(_ENDS.get(ending_of(answer)[0], "refused"), answer)
