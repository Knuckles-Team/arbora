"""Who keeps a person out: arbora, their directory, both or nobody (ARBORA-IDENTITY-R062).

The engine knows one state of an account and not who set it. Arbora therefore keeps a mark
of its own and one of the directory beside each other. Each side sets and takes away only
its own mark, and a person may come in only when neither is set. Every way to disable or
enable an account passes :class:`DisablingAdmin`: the served operations, the host commands,
the directory sync and SCIM.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from functools import reduce
from types import MappingProxyType
from typing import Any

from .engine import IdentityUnavailable
from .engine_admin import IdentityRefused

__all__ = [
    "DIRECTORY_TOO",
    "EDGES",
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
_TRIES = 5
_BUSY = "the marks of an account are written all the time"
_ACTIVE, _DISABLED, _GONE = "active", "disabled", "deprovisioned"
#: The key of a request to enable that also ends the word of a directory; never sent on.
DIRECTORY_TOO = "directory_too"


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
        "until it enables them. If that directory is gone, enable them once more "
        "with directory_too.",
        _S.BY_BOTH: "This person was disabled again, by arbora and by the directory.",
    }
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

    @property
    def state(self) -> Standing:
        return _STATES[self.arbora is not None, self.directory is not None]

    @property
    def status(self) -> str:
        """The state of the account that follows from the marks."""
        return _status_of(self.arbora, self.directory)

    def after(self, event: StandingEvent, side: Side, mark: Mark | None) -> Marks:
        """The marks after ``event`` of ``side``, which sets or takes ``mark``.

        The first mark of a side keeps who and when; a removal for good raises its status.
        When a side takes its mark away, the one that stays keeps the state of the account.
        """
        if side not in _HELD_BY[transition(self.state, event)]:
            return self._without(side)
        first: Mark | None = getattr(self, side) or mark
        return replace(self, **{side.value: _raised(first, mark)})

    def _without(self, side: Side) -> Marks:
        other = next(one for one in Side if one is not side)
        kept = _raised(getattr(self, other), self)
        return replace(self, **{side.value: None, other.value: kept})


def _raised(mark: Mark | None, by: Mark | Marks | None) -> Mark | None:
    """``mark`` with the heavier status of the two."""
    if mark is None or by is None:
        return mark
    return replace(mark, status=_heavier(mark.status, by.status))


def _read(value: Any) -> Marks:
    if value is None:
        return Marks()
    try:
        held = json.loads(bytes(value))
        return Marks(**{side: Mark(**mark) for side, mark in held.items() if mark})
    except (AttributeError, TypeError, ValueError) as damaged:
        raise IdentityUnavailable("the marks of an account are damaged") from damaged


def _written(marks: Marks) -> bytes:
    return json.dumps(asdict(marks)).encode()


def _still_out(marks: Marks) -> dict[str, str]:
    """The answer to a side that enabled somebody who does not come in."""
    return {"status": marks.status, "note": _STAYS_OUT[marks.state]}


@dataclass(frozen=True, slots=True)
class _Call:
    """One change of an account, as the caller of the port sent it."""

    client: Any
    claims: Mapping[str, Any]
    principal: str
    status: str
    directory_too: bool = False

    def mark(self) -> Mark:
        who = str(self.claims.get("principal") or "")
        why = "disabled" if self.status == _DISABLED else self.status
        return Mark(who, time.time_ns() // 1_000_000, why, self.status)


class DisablingAdmin:
    """The administration port that keeps both marks and lets the engine follow them.

    ``side`` says whose calls pass here: arbora's own, or with :meth:`for_directory` those
    of a directory.
    """

    def __init__(self, admin: Any, records: Any, side: Side = Side.ARBORA) -> None:
        self._admin, self._records, self._side = admin, records, side

    def for_directory(self) -> DisablingAdmin:
        """The same port for a directory, which takes back only what it did itself."""
        return DisablingAdmin(self._admin, self._records, Side.DIRECTORY)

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
        change = self._bring_back if status == _ACTIVE else self._disable
        return await change(call)

    async def _bring_back(self, call: _Call) -> Any:
        """Enable; an administrator can end the word of a directory that is gone."""
        if call.directory_too and self._side is Side.ARBORA:
            event = _E.DIRECTORY_ENABLES
            await self._note(call.principal, event, None, Side.DIRECTORY)
        return await self._enable(call)

    async def _disable(self, call: _Call) -> Any:
        """Mark first, so that a repeat still knows whose disabling it finishes."""
        event = StandingEvent(f"{self._side}_disables")
        try:
            await self._adopt(call)
            marks, before = await self._note(call.principal, event, call.mark())
        except (RuntimeError, OSError):
            # Without a mark an account counts as disabled by arbora. So arbora's own word
            # is done all the same, and a directory has to send the call again.
            if self._side is Side.ARBORA:
                await self._set(call, call.status)
            raise
        try:
            done = await self._set(call, marks.status)
        except IdentityRefused:
            await self._undo(call.principal, before)
            raise
        await self._follow(call, marks.status)
        return done

    async def _enable(self, call: _Call) -> Any:
        """Set the state first: a call that stops halfway is then finished by its repeat."""
        held, _version = await self._held(call.principal)
        if self._side is Side.DIRECTORY and held.directory is None:
            return await self._keep_out(call, held)
        event = StandingEvent(f"{self._side}_enables")
        wanted = held.after(event, self._side, None).status
        done = await self._set(call, wanted)
        await self._note(call.principal, event, None)
        now = await self._follow(call, wanted)
        return done if now.state is Standing.FREE else _still_out(now)

    async def _keep_out(self, call: _Call, held: Marks) -> Any:
        """The directory has nothing to take back; its last call may have stopped halfway.

        The account can then be active although arbora's mark stands, so it follows again.
        """
        if held.arbora is None:
            return {}
        await self._set(call, held.status)
        return _still_out(await self._follow(call, held.status))

    async def _adopt(self, call: _Call) -> None:
        """A state that nobody marked was set past arbora; no directory takes it back."""
        if self._side is not Side.DIRECTORY:
            return
        for _ in range(_TRIES):
            if await self._adopted(call):
                return
        raise IdentityUnavailable(_BUSY)

    async def _adopted(self, call: _Call) -> bool:
        """Mark what is found; false when the marks changed while the engine was asked.

        The state may then be the work of a call of the directory that ran meanwhile.
        """
        held, version = await self._held(call.principal)
        if held.state is not Standing.FREE:
            return True
        status = await self._found(call)
        if status == _ACTIVE:
            return True
        # No other state than these two keeps somebody out for as long as a mark stands.
        kept = _heavier(_DISABLED, status)
        mark = replace(call.mark(), who="", why="found so", status=kept)
        wanted = held.after(_E.ARBORA_DISABLES, Side.ARBORA, mark)
        return bool(await self._records.put(call.principal, version, _written(wanted)))

    async def _found(self, call: _Call) -> str:
        """The state of the account in the engine."""
        request = {"id": call.principal}
        found = await self._admin.identity(
            call.client, call.claims, "user", "get", request, expect="user"
        )
        return str((found or {}).get("status") or _ACTIVE)

    async def _follow(self, call: _Call, last: str) -> Marks:
        """Repeat until the account is as the marks say, also when others change them."""
        for _ in range(_TRIES):
            held, _version = await self._held(call.principal)
            if held.status == last:
                return held
            last = held.status
            await self._set(call, last)
        raise IdentityUnavailable("an account is changed by others all the time")

    async def _set(self, call: _Call, status: str) -> Any:
        request = {"principal_id": call.principal, "status": status}
        return await self._admin.identity(
            call.client, call.claims, "user", "set_status", request, expect="done"
        )

    async def _held(self, principal: str) -> tuple[Marks, int]:
        value, version = await self._records.get(principal)
        return _read(value), version

    async def _note(
        self,
        principal: str,
        event: StandingEvent,
        mark: Mark | None,
        side: Side | None = None,
    ) -> tuple[Marks, Marks]:
        """Write the marks after ``event``; answers them and the ones before."""
        for _ in range(_TRIES):
            held, version = await self._held(principal)
            wanted = held.after(event, side or self._side, mark)
            new = _written(wanted)
            if wanted == held or await self._records.put(principal, version, new):
                return wanted, held
        raise IdentityUnavailable(_BUSY)

    async def _undo(self, principal: str, before: Marks) -> None:
        """Give this side the mark back that it had before a change the engine refused."""
        for _ in range(_TRIES):
            held, version = await self._held(principal)
            wanted = replace(held, **{self._side.value: getattr(before, self._side)})
            new = _written(wanted)
            if wanted == held or await self._records.put(principal, version, new):
                return
        raise IdentityUnavailable(_BUSY)

    async def standing(self, principal: str) -> Standing:
        """Who keeps the person out now."""
        return (await self._held(principal))[0].state

    def __getattr__(self, name: str) -> Any:
        return getattr(self._admin, name)
