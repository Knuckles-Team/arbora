"""A write that waits for a confirmation answers with its plan (ARBORA-OPS-R867.12).

The autonomy gate holds a write while the engine has no experience with such an action. An
HTTP client can not be asked, so the refusal carries the plan of exactly this call and says
how to send it back. Nothing has run then.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import Any, NamedTuple

from arbora.api.invoke.autonomy import HINT_PREVIEW
from arbora.api.invoke.plan import PLAN_TTL_MS
from arbora.api.invoke.run_requests import ASKS_A_PERSON
from arbora.core.answer_json import answer_default

__all__ = [
    "DEFAULT_LIMIT",
    "NEXT_STEP",
    "PLAN_HEADER",
    "ask_or_plan",
    "OpenPlans",
    "planned_call",
    "request_name",
    "say_next_step",
    "with_plan",
]

PLAN_HEADER = "Arbora-Plan-Ref"
NEXT_STEP = (
    "Nothing has run. To confirm, send the same request again with the header "
    f"{PLAN_HEADER} set to this plan_ref."
)
_HELD = "CONFIRMATION_REQUIRED"
_HINT_RESUBMIT = "resubmit_with_plan_ref"
#: How many plans of held calls one caller has open in one process, without a setting
#: (``OPEN_PLANS_PER_PERSON``). It fits 16 runs at once with several questions each.
DEFAULT_LIMIT = 256
#: Fewer would stop a person with several agents; more would take too much memory.
_FEWEST, _MOST = 16, 4_096
#: How many used plans arbora remembers for a request that comes again.
_USED_KEPT = 32
#: A plan is not handed out again in its last minute.
_MARGIN_S = 60
#: The refusals after which the same request needs a new plan. The last one answers a plan
#: that was sent with another call before.
_ENDED = frozenset({"PLAN_STALE", "PLAN_EXPIRED", "PLAN_MISMATCH", "INVALID_ARGUMENT"})
_Caller = tuple[str, str]
_Request = str
Preview = Callable[[], Awaitable[Any]]


class _Open(NamedTuple):
    #: The plan, or that one is being made.
    plan: asyncio.Future[Any]
    ends: float
    #: Its call was made, so it is open no longer.
    used: bool = False

    @property
    def can_go(self) -> bool:
        """Whether it can make room: it is made, and no person is asked about it."""
        if not self.plan.done() or self.used:
            return False
        planned = self.plan.result()
        return planned is not None and not planned.details.get(ASKS_A_PERSON)


def _details(outcome: Any, code: str) -> dict[str, Any] | None:
    """The details of ``outcome`` when it is the refusal ``code``."""
    if getattr(outcome, "code", None) != code:
        return None
    return dict(getattr(outcome, "details", None) or {})


def _was_made(outcome: Any) -> bool:
    """Whether the planned call ran, also when it is unknown how it ended."""
    code = getattr(outcome, "code", None)
    applied = (getattr(outcome, "details", None) or {}).get("effect_applied") is True
    return applied or code in {"OK", "INDETERMINATE"}


def planned_call(asked: bool, plan_ref: str | None) -> bool:
    """Whether a request is a planned one: a plan that comes back is the wish to confirm it."""
    return asked or plan_ref is not None


def _drop_ended(rows: dict[_Request, _Open], now: float) -> None:
    for request in [name for name, held in rows.items() if held.ends <= now]:
        del rows[request]


def _open_ones(rows: Mapping[_Request, _Open]) -> int:
    return sum(not held.used for held in rows.values())


def _has_place(rows: dict[_Request, _Open], limit: int) -> bool:
    """Whether one more plan fits, after the oldest made room that may go."""
    return _open_ones(rows) < limit or _made_room(rows)


def _made_room(rows: dict[_Request, _Open]) -> bool:
    """Forget the oldest plan that no person is asked about; rows keep their order."""
    oldest = next((name for name, held in rows.items() if held.can_go), None)
    if oldest is None:
        return False
    del rows[oldest]
    return True


class OpenPlans:
    """The plans that arbora made for held calls and that nobody has confirmed yet.

    The same request gets the same plan again, so a client that keeps trying fills no
    store. Each caller has a bounded number of them, and a plan whose call was made counts
    no longer. When all places are taken, the oldest plan makes room that no person is
    asked about; it still confirms its call when it comes back. Only when every place waits
    for a person, a held call answers without a plan and says how to ask for one. The
    memory is this process's own and is no authority: the plan store judges each plan that
    comes back.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        limit: int = DEFAULT_LIMIT,
    ) -> None:
        self._clock, self._limit = clock, limit
        self._held: dict[_Caller, dict[_Request, _Open]] = {}

    @classmethod
    def by_setting(cls, services: Any) -> OpenPlans:
        """The memory with the places that the host's configuration sets, in its bounds."""
        config = getattr(services, "config", None)
        wanted = int(getattr(config, "open_plans_per_person", DEFAULT_LIMIT))
        return cls(limit=min(max(wanted, _FEWEST), _MOST))

    @classmethod
    def shared(cls, given: OpenPlans | None) -> OpenPlans:
        """The memory that the doors share, or one of its own for a door built alone."""
        return given or cls()

    def _of(self, caller: _Caller) -> dict[_Request, _Open]:
        """The live plans of one caller; every ended one of all callers is dropped.

        The rows stay the same objects: a request that waits for its plan writes into them.
        """
        now = self._clock()
        for rows in self._held.values():
            _drop_ended(rows, now)
        for who in [name for name, rows in self._held.items() if not rows]:
            del self._held[who]
        return self._held.setdefault(caller, {})

    async def plan_for(
        self, caller: _Caller, request: _Request, preview: Preview
    ) -> Any | None:
        """The open plan of ``request``, else a new one; ``None`` when none can be made.

        The place is taken before the plan is made, so requests that arrive together
        share one plan and never pass the limit.
        """
        rows = self._of(caller)
        if request in rows:
            return await asyncio.shield(rows[request].plan)
        if not _has_place(rows, self._limit):
            return None
        return await self._make(rows, request, preview)

    async def _make(
        self, rows: dict[_Request, _Open], request: _Request, preview: Preview
    ) -> Any | None:
        """Take a place, make the plan, and give the place back when there is none."""
        waiting = asyncio.get_running_loop().create_future()
        rows[request] = _Open(waiting, math.inf)
        planned = None
        try:
            answer = await preview()
            if "plan_ref" in (_details(answer, _HELD) or {}):
                planned = answer
        finally:
            if planned is None:
                del rows[request]
            else:
                ends = self._clock() + PLAN_TTL_MS / 1000 - _MARGIN_S
                rows[request] = _Open(waiting, ends)
            waiting.set_result(planned)
        return planned

    def came_back(
        self, caller: _Caller, request: _Request, plan_ref: str | None
    ) -> None:
        """``plan_ref`` has ended: the plan of ``request`` is not handed out again.

        It keeps its place until its time is over. The engine may hold it still, because
        the store can also refuse a plan that is open, for example over another client.
        """
        rows = self._held.get(caller, {})
        held = rows.get(request)
        if held is None or not held.plan.done():
            return
        if held.plan.result().details["plan_ref"] == plan_ref:
            rows[f"{request} {plan_ref}"] = rows.pop(request)

    def came_with(self, caller: _Caller, request: _Request, ref: str, end: Any) -> None:
        """Note how the call ended that came with the plan ``ref``."""
        if getattr(end, "code", None) in _ENDED:
            self.came_back(caller, request, ref)
        elif _was_made(end):
            self.was_used(caller, ref)

    def was_used(self, caller: _Caller, plan_ref: str | None) -> None:
        """The call of ``plan_ref`` was made: its place is free for the next call.

        The same request still gets this plan again, so a lost answer can be asked for.
        """
        rows = self._held.get(caller, {})
        for request, held in rows.items():
            if _is_plan(held, plan_ref):
                rows[request] = held._replace(used=True)
        used = [request for request, held in rows.items() if held.used]
        for request in used[:-_USED_KEPT]:
            del rows[request]


def _is_plan(held: _Open, plan_ref: str | None) -> bool:
    if not held.plan.done() or held.plan.result() is None:
        return False
    return bool(held.plan.result().details["plan_ref"] == plan_ref)


async def with_plan(
    outcome: Any,
    open_plans: OpenPlans,
    named: Callable[[], tuple[_Caller, _Request]],
    preview: Preview,
    plan_ref: str | None = None,
) -> Any:
    """``outcome``, with the plan of the call when the engine only holds it.

    ``plan_ref`` is the plan that the request sent back. Without a plan the refusal stays
    as it is: it says how to ask for one.
    """
    if plan_ref is not None:
        open_plans.came_with(*named(), plan_ref, outcome)
    held = _details(outcome, _HELD)
    if held is None or held.get("hint") != HINT_PREVIEW:
        return outcome
    planned = await open_plans.plan_for(*named(), preview)
    if planned is None:
        return outcome
    return replace(planned, details={**held, **planned.details, "hint": _HINT_RESUBMIT})


async def ask_or_plan(
    call: Callable[[bool], Awaitable[Any]],
    open_plans: OpenPlans,
    named: Callable[[], tuple[_Caller, _Request]],
    asked: bool,
    plan_ref: str | None,
) -> Any:
    """The outcome of ``call``; a call that the engine only holds answers with its plan.

    ``call`` gets whether it is a planned one.
    """
    outcome = await call(planned_call(asked, plan_ref))
    return await with_plan(outcome, open_plans, named, partial(call, True), plan_ref)


def request_name(
    caller: Any, op_id: str, params: Mapping[str, Any], key: str | None
) -> tuple[_Caller, _Request]:
    """Who asks, and for what: the operation, its arguments and the idempotency key."""
    text = json.dumps([op_id, key, params], sort_keys=True, default=answer_default)
    who = (str(caller.tenant), str(caller.principal))
    return who, hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def say_next_step(payload: dict[str, Any]) -> dict[str, Any]:
    """``payload``, and for a plan that waits for its confirmation how to send it back."""
    error = payload.get("error") or {}
    if error.get("code") == _HELD and "plan_ref" in (error.get("details") or {}):
        error["details"]["next_step"] = NEXT_STEP
    return payload
