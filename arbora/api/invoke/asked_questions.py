"""What became of the question of an agent run (ARBORA-OPS-R867.21).

The engine keeps two leases for a question: the approval item that a person decides, and
the plan that a call uses once. Their two states give one word, and nothing stores it a
second time.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.access.approval_leases import APPROVAL_ID_PREFIX
from arbora.api.invoke.action_class import called_tool
from arbora.api.invoke.plan import PlanState, plan_state

__all__ = ["AskedQuestions", "QuestionState", "plan_ref_of", "question_state"]


class QuestionState(StrEnum):
    """The state of one question of a run."""

    #: It waits for a person.
    OPEN = "open"
    #: A person said yes, and the call was not sent yet.
    APPROVED = "approved"
    #: The approval was used, so nothing sends this call again.
    SENT = "sent"
    #: A person said no.
    DENIED = "denied"
    #: Nobody answered it in time.
    EXPIRED = "expired"
    #: A person said yes, and the approval ended before the call was sent.
    UNUSED = "unused"


#: Where the item stands while the plan can still be used, by the status in the engine.
_WHILE_USABLE: Mapping[str, QuestionState] = MappingProxyType(
    {
        "active": QuestionState.OPEN,
        "consumed": QuestionState.APPROVED,
    }
)


#: The same once the plan can not be used any more.
_ONCE_OVER: Mapping[str, QuestionState] = MappingProxyType(
    {"consumed": QuestionState.UNUSED}
)


def question_state(plan: Any, item: Any, now_ms: int) -> QuestionState:
    """The state of a question from its plan lease and its approval lease."""
    plan = plan if isinstance(plan, Mapping) else {}
    item = item if isinstance(item, Mapping) else {}
    used = plan_state(plan, now_ms)
    if used is PlanState.CONSUMED:
        return QuestionState.SENT
    if item.get("status") == "revoked":
        return QuestionState.DENIED
    if used is PlanState.EXPIRED:
        return _ONCE_OVER.get(str(item.get("status")), QuestionState.EXPIRED)
    return _WHILE_USABLE.get(str(item.get("status")), QuestionState.EXPIRED)


def plan_ref_of(approval_id: str) -> str:
    """The plan that the approval item belongs to."""
    return "arbora_plan:" + approval_id.removeprefix(APPROVAL_ID_PREFIX)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


class AskedQuestions:
    """Reads the state of a run's questions, for the person who started the run."""

    def __init__(self, leases: Any, clock_ms: Callable[[], int] = _now_ms) -> None:
        self._leases = leases
        self._clock_ms = clock_ms

    async def state(
        self, tenant: str, principal: str, run_item: str, approval_id: str
    ) -> QuestionState | None:
        """The state now; ``None`` when it is no question of this run and this person."""
        return (await self._read(tenant, principal, run_item, approval_id))[0]

    async def shown(
        self, tenant: str, principal: str, run_item: str, approval_id: str
    ) -> tuple[dict[str, str], QuestionState | None]:
        """Which call a question is about, and its state as :meth:`state` tells it."""
        state, asked = await self._read(tenant, principal, run_item, approval_id)
        server, tool = called_tool(str(asked.get("gate_subject") or ""))
        op = str(asked.get("op_id") or "")
        return {
            "approval_id": approval_id,
            "op": op,
            "server": server,
            "tool": tool,
        }, state

    async def _read(
        self, tenant: str, principal: str, run_item: str, approval_id: str
    ) -> tuple[QuestionState | None, Mapping[str, Any]]:
        plan = await self._leases.get(tenant=tenant, lease_id=plan_ref_of(approval_id))
        grant = plan.get("grant") if isinstance(plan, Mapping) else None
        asked = grant if isinstance(grant, Mapping) else {}
        if (asked.get("principal"), asked.get("asked_by_run")) != (principal, run_item):
            return None, {}
        item = await self._leases.get(tenant=tenant, lease_id=approval_id)
        return question_state(plan, item, self._clock_ms()), asked
