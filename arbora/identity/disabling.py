"""Who keeps a person out: arbora, their directory, both or nobody (ARBORA-IDENTITY-R062).

The engine knows one state of an account and not who set it. Arbora therefore keeps a mark
of its own and one of the directory beside each other. Each side sets and takes away only
its own mark, and a person may come in only when neither is set. Every way to disable or
enable an account passes :class:`DisablingAdmin`: the served operations, the host commands,
the directory sync and SCIM.

One record for each person holds both marks and the calls that are still under way. The
state of the account follows from the marks. Each call goes the same way:

1. It changes its own mark and writes itself down, in one comparison of the version.
2. It sets the state that follows from the marks, and takes itself off the record only while
   the record is unchanged. When it changed meanwhile, the call sets the state once more.
3. It answers when no call is written down any more. The last one that went off had set the
   state that follows from the marks, so the answer is true.

A call that stopped halfway stays on the record, and its last request may still reach the
engine. So the next call waits until the time of the stopped one is over, and sets the state
once more before it answers.

An administrator who disables a person is not sent away at the first fault. When the record
does not answer, arbora disables the account past it and goes on trying to write the mark.
Only the mark holds against a call that is under way, so without it nothing is promised.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from functools import reduce
from types import MappingProxyType
from typing import Any

from .engine import ChangeUnrecorded, IdentityUnavailable, TokensStillCount
from .engine_admin import IdentityRefused

logger = logging.getLogger(__name__)

__all__ = [
    "DIRECTORY_TOO",
    "EDGES",
    "ENDED_EVENT",
    "NAMESPACE",
    "DisablingAdmin",
    "Mark",
    "Marks",
    "Side",
    "Standing",
    "StandingEvent",
    "transition",
]

NAMESPACE = "arbora.identity.disabled"
#: How often a call writes a record that others write at the same time.
_TRIES = 40
#: How often a call sets the account once more because another one stopped.
_ROUNDS = 8
#: How long a call may begin to change the account, from the moment it was written down.
_CHANGES_MS = 5_000
#: The time of one change: two seconds to end the tokens, and five for the engine.
_ONE_CHANGE_S = 7
#: After this time also the last request of a call is through or given up.
_OVER_MS = _CHANGES_MS + _ONE_CHANGE_S * 1000
#: How long and how often a call waits for the others; longer than one of them can take.
_WAIT_S, _WAITS = 0.05, 300
#: How long an administrator's call waits before it tries again after a fault.
_AGAIN_S = 0.5
#: How long the last try of such a call may wait for others, after its time is over.
_LAST_MS = 2_000
_OTHERS = "another change of this account is still under way; send the call again"
_BUSY = "the marks of an account are written all the time"
_ACTIVE, _DISABLED, _GONE = "active", "disabled", "deprovisioned"
#: What the engine says about an id that no account has.
_NOBODY = "IDENTITY_NOT_FOUND"
#: The key of a request to enable that also ends the word of a directory; never sent on.
DIRECTORY_TOO = "directory_too"
#: How many accounts one answer of the engine lists.
_PAGE = 1000
#: The field of the record with the calls that are under way.
_CALLS = "under_way"
#: The audit event of an administrator who ends the word of a directory.
ENDED_EVENT = "identity.directory_word.end"

#: Writes one audit event: its status, the id of the request and the evidence.
Audit = Callable[[str, str, Mapping[str, str]], Awaitable[None]]


class _Contended(IdentityUnavailable):
    """Other calls at the same account were first. Nothing is out of order."""


class Standing(StrEnum):
    """Who keeps the person out now."""

    FREE = "free"
    BY_ARBORA = "by_arbora"
    BY_DIRECTORY = "by_directory"
    BY_BOTH = "by_both"


class StandingEvent(StrEnum):
    ARBORA_DISABLES = "arbora_disables"
    ARBORA_ENABLES = "arbora_enables"
    DIRECTORY_DISABLES = "directory_disables"
    DIRECTORY_ENABLES = "directory_enables"


_S, _E = Standing, StandingEvent
#: Every event is allowed in every state; one that finds its work done changes nothing.
EDGES: Mapping[tuple[Standing, StandingEvent], Standing] = MappingProxyType(
    {
        (_S.FREE, _E.ARBORA_DISABLES): _S.BY_ARBORA,
        (_S.FREE, _E.ARBORA_ENABLES): _S.FREE,
        (_S.FREE, _E.DIRECTORY_DISABLES): _S.BY_DIRECTORY,
        (_S.FREE, _E.DIRECTORY_ENABLES): _S.FREE,
        (_S.BY_ARBORA, _E.ARBORA_DISABLES): _S.BY_ARBORA,
        (_S.BY_ARBORA, _E.ARBORA_ENABLES): _S.FREE,
        (_S.BY_ARBORA, _E.DIRECTORY_DISABLES): _S.BY_BOTH,
        (_S.BY_ARBORA, _E.DIRECTORY_ENABLES): _S.BY_ARBORA,
        (_S.BY_DIRECTORY, _E.ARBORA_DISABLES): _S.BY_BOTH,
        (_S.BY_DIRECTORY, _E.ARBORA_ENABLES): _S.BY_DIRECTORY,
        (_S.BY_DIRECTORY, _E.DIRECTORY_DISABLES): _S.BY_DIRECTORY,
        (_S.BY_DIRECTORY, _E.DIRECTORY_ENABLES): _S.FREE,
        (_S.BY_BOTH, _E.ARBORA_DISABLES): _S.BY_BOTH,
        (_S.BY_BOTH, _E.ARBORA_ENABLES): _S.BY_DIRECTORY,
        (_S.BY_BOTH, _E.DIRECTORY_DISABLES): _S.BY_BOTH,
        (_S.BY_BOTH, _E.DIRECTORY_ENABLES): _S.BY_ARBORA,
    }
)


def transition(state: Standing, event: StandingEvent) -> Standing:
    """The state after ``event``."""
    return EDGES[state, event]


class Side(StrEnum):
    """Whose word it is; also the name of the mark."""

    ARBORA = "arbora"
    DIRECTORY = "directory"


@dataclass(frozen=True, slots=True)
class Mark:
    """Who disabled the person, when, in which way, and what the engine then says."""

    who: str
    at_ms: int
    why: str
    status: str = _DISABLED


_STATES: Mapping[tuple[bool, bool], Standing] = MappingProxyType(
    {
        (False, False): _S.FREE,
        (True, False): _S.BY_ARBORA,
        (False, True): _S.BY_DIRECTORY,
        (True, True): _S.BY_BOTH,
    }
)
_HELD_BY: Mapping[Standing, tuple[Side, ...]] = MappingProxyType(
    {
        _S.FREE: (),
        _S.BY_ARBORA: (Side.ARBORA,),
        _S.BY_DIRECTORY: (Side.DIRECTORY,),
        _S.BY_BOTH: (Side.ARBORA, Side.DIRECTORY),
    }
)
#: Why somebody is still out after a side enabled them, by who keeps them out.
_STAYS_OUT: Mapping[Standing, str] = MappingProxyType(
    {
        _S.BY_ARBORA: "An administrator of arbora disabled this person. "
        "They stay out until one enables them.",
        _S.BY_DIRECTORY: "The directory of this person disabled them too. They stay out "
        "until it enables them. If that directory is gone, enable them once more and "
        "end its word too: directory_too, or --directory-too on the host.",
        _S.BY_BOTH: "This person was disabled again, by arbora and by the directory.",
    }
)

_IS_FINAL = (
    "This person was removed for good. That is final: nobody can enable them again."
)


def _heavier(one: str, other: str) -> str:
    """A removal for good outweighs a disabling; the engine never goes back from it."""
    return _GONE if _GONE in (one, other) else one


def _status_of(*marks: Mark | None) -> str:
    held = [mark.status for mark in marks if mark]
    return reduce(_heavier, held) if held else _ACTIVE


@dataclass(frozen=True, slots=True)
class Marks:
    """The two marks of one account."""

    arbora: Mark | None = None
    directory: Mark | None = None
    #: The calls that may still set the account, and when each of them began.
    under_way: Mapping[str, int] = field(default_factory=dict)
    #: The stored record could not be read. It is replaced with the next change.
    damaged: bool = field(default=False, compare=False)

    @property
    def state(self) -> Standing:
        return _STATES[self.arbora is not None, self.directory is not None]

    @property
    def status(self) -> str:
        """The state of the account that follows from the marks."""
        return _status_of(self.arbora, self.directory)

    def answer(self) -> dict[str, str]:
        """The state of the account, and who keeps the person out."""
        if self.state is Standing.FREE:
            return {"status": _ACTIVE}
        note = _IS_FINAL if self.status == _GONE else _STAYS_OUT[self.state]
        return {"status": self.status, "note": note}

    @property
    def explains(self) -> bool:
        """Whether a person who is out can be out because of this record."""
        return self.state is not Standing.FREE or bool(self.under_way)

    def after(self, event: StandingEvent, side: Side, mark: Mark | None) -> Marks:
        """The marks after ``event`` of ``side``, which sets or takes ``mark``.

        The first mark of a side keeps who and when; a removal for good raises its status.
        When a side takes its mark away, the one that stays keeps the state of the account.
        """
        if side not in _HELD_BY[transition(self.state, event)]:
            return self._without(side)
        first: Mark | None = getattr(self, side) or mark
        return self.changed({side: _raised(first, mark)})

    def changed(self, marks: Mapping[Side, Mark | None]) -> Marks:
        """The same record with other marks for the sides that are named."""
        ours = marks.get(Side.ARBORA, self.arbora)
        theirs = marks.get(Side.DIRECTORY, self.directory)
        return replace(self, arbora=ours, directory=theirs)

    def _without(self, side: Side) -> Marks:
        other = next(one for one in Side if one is not side)
        kept = _raised(getattr(self, other), self)
        return self.changed({side: None, other: kept})


def _raised(mark: Mark | None, by: Mark | Marks | None) -> Mark | None:
    """``mark`` with the heavier status of the two."""
    if mark is None or by is None:
        return mark
    return replace(mark, status=_heavier(mark.status, by.status))


#: What an unreadable record counts as: nobody knows who disabled, so both did.
_UNKNOWN = Mark("", 0, "the record is damaged")


def _read(value: Any) -> Marks:
    """The stored marks; a damaged record keeps the person out until both sides enable."""
    if value is None:
        return Marks()
    try:
        return _parsed(json.loads(bytes(value)))
    except (AttributeError, LookupError, TypeError, ValueError):
        logger.error("a record of who disabled an account is damaged", exc_info=True)
        return Marks(_UNKNOWN, _UNKNOWN, damaged=True)


def _parsed(held: dict[str, Any]) -> Marks:
    calls = {str(k): int(v) for k, v in held.pop(_CALLS).items()}
    marks = {Side(side): Mark(**mark) for side, mark in held.items() if mark}
    return Marks(under_way=calls).changed(marks)


def _written(marks: Marks) -> bytes:
    held = {**asdict(marks), _CALLS: dict(marks.under_way)}
    del held["damaged"]
    return json.dumps(held).encode()


def _with_the_word(held: Marks, sides: tuple[Side, ...], mark: Mark | None) -> Marks:
    """The marks after each of ``sides`` disables with ``mark``, or enables without one."""
    word = "enables" if mark is None else "disables"
    for side in sides:
        held = held.after(StandingEvent(f"{side}_{word}"), side, mark)
    return held


def _with_calls(marks: Marks, calls: Mapping[str, int]) -> Marks:
    return replace(marks, under_way=calls)


def _without_call(marks: Marks, call: _Call) -> Marks:
    left = {name: at for name, at in marks.under_way.items() if name != call.name}
    return _with_calls(marks, left)


def _still_running(marks: Marks, now_ms: int) -> dict[str, int]:
    """The calls whose time is not over; one from before can change nothing any more.

    A time far ahead comes from a host with a wrong clock and stops nobody.
    """
    calls = marks.under_way.items()
    return {name: at for name, at in calls if abs(now_ms - at) < _OVER_MS}


async def _only_logged(status: str, request: str, evidence: Mapping[str, str]) -> None:
    logger.warning("%s %s %s %s", ENDED_EVENT, status, request, dict(evidence))


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


async def _let_others(turn: int) -> None:
    """Wait a moment, each call another one, so that of many calls one gets through."""
    await asyncio.sleep(secrets.randbelow(20 << min(turn, 4)) / 1000)


@dataclass(frozen=True, slots=True)
class _Call:
    """One change of an account, as the caller of the port sent it."""

    client: Any
    claims: Mapping[str, Any]
    principal: str
    status: str
    directory_too: bool = False
    #: When the call stops waiting for others at the same account; ``None`` is never.
    until: int | None = None
    #: The name of this call on the record.
    name: str = field(default_factory=lambda: secrets.token_hex(8))

    def mark(self) -> Mark:
        who = str(self.claims.get("principal") or "")
        why = "disabled" if self.status == _DISABLED else self.status
        return Mark(who, _now_ms(), why, self.status)

    async def lets_others(self, turn: int) -> None:
        """Wait a moment for the others, but not past the time of this call."""
        self.in_time()
        await _let_others(turn)

    def in_time(self) -> None:
        if self.until is not None and _now_ms() >= self.until:
            raise _Contended(_BUSY)


def _of_the_last_try(call: _Call, failed: Exception) -> Exception:
    """A refusal counts on the record only: there it takes back the mark as well."""
    if isinstance(failed, IdentityRefused):
        return ChangeUnrecorded.after_a_refusal(call.status)
    return failed


class DisablingAdmin:
    """The administration port that keeps both marks and lets the engine follow them.

    ``side`` says whose calls pass here: arbora's own, or with :meth:`for_directory` those
    of a directory.
    """

    def __init__(
        self,
        admin: Any,
        records: Any,
        side: Side = Side.ARBORA,
        audit: Audit = _only_logged,
    ) -> None:
        self._admin, self._records, self._side = admin, records, side
        self._audit = audit
        #: Whom a directory wanted out and who still has access, by their id. Such a call
        #: was answered with an error, and the directory has to send it again.
        self.still_in: set[str] = set()

    def for_directory(self) -> DisablingAdmin:
        """The same port for a directory, which takes back only what it did itself."""
        port = DisablingAdmin(self._admin, self._records, Side.DIRECTORY, self._audit)
        port.still_in = self.still_in
        return port

    async def identity(
        self,
        client: Any,
        claims: Mapping[str, Any],
        family: str,
        op: str,
        request: Mapping[str, Any] | None = None,
        *,
        expect: str,
    ) -> Any:
        if (family, op) != ("user", "set_status") or request is None:
            return await self._admin.identity(
                client, claims, family, op, request, expect=expect
            )
        who, status = str(request["principal_id"]), str(request["status"])
        too = request.get(DIRECTORY_TOO) is True
        call = _Call(client, claims, who, status, directory_too=too)
        change = self._bring_back if status == _ACTIVE else self._takes_out
        return await change(call)

    async def _takes_out(self, call: _Call) -> Any:
        """Disable, and keep in mind whom a directory could not take out yet."""
        try:
            done = await self._disable_by_side(call)
        except IdentityRefused:
            self.still_in.discard(call.principal)
            raise
        except (RuntimeError, OSError):
            self._not_out(call.principal)
            raise
        self.still_in.discard(call.principal)
        return done

    def _not_out(self, principal: str) -> None:
        if self._side is not Side.DIRECTORY:
            return
        self.still_in.add(principal)
        logger.error(
            "a directory wants %s out, and that is not done; they keep their access "
            "until it sends the call again",
            principal,
        )

    async def _bring_back(self, call: _Call) -> Any:
        """Enable; an administrator can end the word of a directory that is gone."""
        if self._side is Side.DIRECTORY:
            return await self._takes_back(call)
        if call.directory_too:
            return await self._ends_the_word(call)
        return await self._enable(call, (Side.ARBORA,))

    async def _takes_back(self, call: _Call) -> Any:
        """A directory enables; it changes nothing where it has nothing to take back."""
        self.still_in.discard(call.principal)
        told = await self._nothing_to_take(call)
        return told or await self._enable(call, (Side.DIRECTORY,))

    async def _nothing_to_take(self, call: _Call) -> Any:
        """The answer when the directory keeps nobody out and the account is settled.

        An account that is out with no mark was disabled past arbora, so it stays out.
        """
        for turn in range(_TRIES):
            held, version = await self._held(call.principal)
            if held.directory is not None or held.under_way:
                return None
            found = await self._found(call)
            if (await self._held(call.principal))[1] != version:
                # Somebody changed the marks, and maybe the account.
                await _let_others(turn)
                continue
            if held.state is Standing.FREE:
                return {"status": found}
            return held.answer() if found in (held.status, _GONE) else None
        raise _Contended(_BUSY)

    async def _ends_the_word(self, call: _Call) -> Any:
        """Enable against a directory that is gone; the audit names who did that."""
        request = secrets.token_hex(12)
        evidence = {"principal": call.principal, "by": call.mark().who}
        await self._audit("reserved", request, evidence)
        done = await self._enable(call, tuple(Side))
        self.still_in.discard(call.principal)
        await self._audit("ok", request, evidence)
        return done

    async def _disable_by_side(self, call: _Call) -> Any:
        """A directory has to send the call again after a fault."""
        if self._side is Side.DIRECTORY:
            return await self._disable(call)
        return await self._disable_for_sure(call)

    async def _disable_for_sure(self, call: _Call) -> Any:
        """Out and marked, or an error that says what is uncertain."""
        until = _now_ms() + _OVER_MS
        while True:
            is_last = _now_ms() >= until
            ends = max(until, _now_ms() + _LAST_MS)
            # A request of an earlier try may still arrive, so that try stays written down.
            again = replace(call, name=secrets.token_hex(8), until=ends)
            try:
                return await self._disable(again)
            except (RuntimeError, OSError) as fault:
                await self._without_a_mark(call, fault, is_last)
            await asyncio.sleep(_AGAIN_S)

    async def _disable(self, call: _Call) -> Any:
        await self._adopt(call)
        before = await self._begin(call, (self._side,), call.mark())
        return await self._finish(call, before, (self._side,))

    async def _without_a_mark(
        self, call: _Call, fault: Exception, is_last: bool
    ) -> None:
        """Put the person out although the record does not answer; raises at the last try.

        That is off the record, so a call under way can undo it. Where others were only
        first, the record works, and there the mark decides, until the last try is over.
        """
        if isinstance(fault, _Contended) and not is_last:
            return
        try:
            with contextlib.suppress(TokensStillCount):
                await self._set(call, call.status)
        except (IdentityRefused, RuntimeError, OSError) as failed:
            if is_last:
                raise _of_the_last_try(call, failed) from fault
            return
        if is_last:
            raise ChangeUnrecorded(call.status) from fault

    async def _enable(self, call: _Call, sides: tuple[Side, ...]) -> Any:
        return await self._finish(call, await self._begin(call, sides, None), sides)

    async def _finish(self, call: _Call, before: Marks, sides: tuple[Side, ...]) -> Any:
        """The state that follows from the marks, and then the answer."""
        for _ in range(_ROUNDS):
            await self._settle(call, before, sides)
            held = await self._all_done(call)
            if not held.under_way:
                return held.answer()
            # A call stopped, and its last request may have changed the account since.
            await self._begin(call, (), None)
        raise _Contended(_BUSY)

    async def _begin(
        self, call: _Call, sides: tuple[Side, ...], mark: Mark | None
    ) -> Marks:
        """Write the marks of ``sides`` and this call; answers what stood there before."""
        for turn in range(_TRIES):
            held, version = await self._held(call.principal)
            wanted = _with_the_word(held, sides, mark)
            if held.status == _GONE != wanted.status:
                held, version = await self._not_removed(call)
                wanted = _with_the_word(held, sides, mark)
            now = _now_ms()
            wanted = _with_calls(wanted, {**_still_running(held, now), call.name: now})
            if await self._put(call, version, wanted):
                return held
            await call.lets_others(turn)
        raise _Contended(_BUSY)

    async def _not_removed(self, call: _Call) -> tuple[Marks, int]:
        """The marks once no removal for good is at work; refused when one was done."""
        await self._all_done(call)
        if await self._found(call) == _GONE:
            raise IdentityRefused("IDENTITY_PRECONDITION_FAILED")
        return await self._held(call.principal)

    async def _settle(
        self, call: _Call, before: Marks, sides: tuple[Side, ...]
    ) -> None:
        """Set the state of the marks, and go off the record while it is unchanged.

        The engine may refuse a state that another call has made impossible meanwhile. So
        a refusal counts only while the record is unchanged as well.
        """
        for turn in range(_TRIES):
            held, version = await self._held(call.principal)
            if _now_ms() - held.under_way.get(call.name, 0) >= _CHANGES_MS:
                raise _Contended(_BUSY)
            refusal = await self._refused(call, held.status)
            if refusal is not None:
                held = await self._taken_back(call, held, before, sides)
            if await self._put(call, version, _without_call(held, call)):
                if refusal is not None:
                    raise refusal
                return
            await call.lets_others(turn)
        raise _Contended(_BUSY)

    async def _refused(self, call: _Call, status: str) -> IdentityRefused | None:
        """Set the state of the account; what the engine says when it refuses."""
        try:
            await self._set(call, status)
        except IdentityRefused as refusal:
            return refusal
        return None

    async def _taken_back(
        self, call: _Call, held: Marks, before: Marks, sides: tuple[Side, ...]
    ) -> Marks:
        """The marks without what this call wrote.

        A person who is active keeps no mark of this side, also none of an earlier try
        that stopped before the engine answered. Else a later word of the other side
        would put them out. An id that no account has keeps none either.
        """
        is_in = await self._is_in_or_nobody(call)
        marks = {side: None if is_in else getattr(before, side) for side in sides}
        return held.changed(marks)

    async def _all_done(self, call: _Call) -> Marks:
        """The marks when nobody on the record can change the account any more."""
        for _ in range(_WAITS):
            held, _version = await self._held(call.principal)
            if not _still_running(held, _now_ms()):
                return held
            call.in_time()
            await asyncio.sleep(_WAIT_S)
        raise _Contended(_OTHERS)

    async def _adopt(self, call: _Call) -> None:
        """A state that nobody marked was set past arbora; no directory takes it back."""
        if self._side is not Side.DIRECTORY:
            return
        for turn in range(_TRIES):
            if await self._adopted(call):
                return
            await _let_others(turn)
        raise _Contended(_BUSY)

    async def _adopted(self, call: _Call) -> bool:
        """Mark what is found; false when the record changed while the engine was asked.

        The state may then be the work of a call of the directory that ran meanwhile. A
        call that is under way explains the state as well.
        """
        held, version = await self._held(call.principal)
        if held.explains:
            return True
        status = await self._found(call)
        if status == _ACTIVE:
            return True
        # No other state than these two keeps somebody out for as long as a mark stands.
        kept = _heavier(_DISABLED, status)
        mark = replace(call.mark(), who="", why="found so", status=kept)
        wanted = held.after(_E.ARBORA_DISABLES, Side.ARBORA, mark)
        return await self._put(call, version, wanted)

    async def _found(self, call: _Call) -> str:
        """The state of the account in the engine."""
        request = {"id": call.principal}
        found = await self._admin.identity(
            call.client, call.claims, "user", "get", request, expect="user"
        )
        return str((found or {}).get("status") or _ACTIVE)

    async def _is_in_or_nobody(self, call: _Call) -> bool:
        try:
            return await self._found(call) == _ACTIVE
        except IdentityRefused as refusal:
            if refusal.code == _NOBODY:
                return True
            raise

    async def _set(self, call: _Call, status: str) -> Any:
        request = {"principal_id": call.principal, "status": status}
        async with asyncio.timeout(_ONE_CHANGE_S):
            return await self._admin.identity(
                call.client, call.claims, "user", "set_status", request, expect="done"
            )

    async def _put(self, call: _Call, version: int, marks: Marks) -> bool:
        """Whether the record was still the one of ``version`` and holds ``marks`` now."""
        return bool(await self._records.put(call.principal, version, _written(marks)))

    async def _held(self, principal: str) -> tuple[Marks, int]:
        value, version = await self._records.get(principal)
        return _read(value), version

    async def standing(self, principal: str) -> Standing:
        """Who keeps the person out now."""
        return (await self._held(principal))[0].state

    async def in_beside_a_mark(self) -> list[str]:
        """Who is active although somebody disabled them, by their id.

        A late request of the engine or a change past arbora can do that. An account with
        a call under way is still being set, so it is not named.
        """
        now = _now_ms()
        held = {who: _read(value) for who, value in await self._records.scan("")}
        out = {
            who
            for who, marks in held.items()
            if marks.status != _ACTIVE and not _still_running(marks, now)
        }
        return sorted(out & await self._who_is_in()) if out else []

    async def _who_is_in(self) -> set[str]:
        client, claims = await self._records.asker()
        found: set[str] = set()
        after: str | None = None
        while True:
            where = {"after": after, "limit": _PAGE}
            rows = await self._admin.identity(
                client, claims, "user", "list", where, expect="users"
            )
            found |= {r["principal_id"] for r in rows if r["status"] == _ACTIVE}
            if len(rows) < _PAGE:
                return found
            after = rows[-1]["principal_id"]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._admin, name)
