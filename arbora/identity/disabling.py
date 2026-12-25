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
from types import MappingProxyType
from typing import Any

from .engine import IdentityUnavailable
from .engine_admin import IdentityRefused

__all__ = [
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
_ACTIVE, _DISABLED = "active", "disabled"
_STAYS_OUT = "The directory of this person disabled them too. They stay out until it enables them."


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
        first = self.arbora or self.directory
        return first.status if first else _ACTIVE

    def after(self, event: StandingEvent, side: Side, mark: Mark | None) -> Marks:
        """The marks after ``event`` of ``side``, which sets or takes ``mark``."""
        held = _HELD_BY[transition(self.state, event)]
        old: Mark | None = getattr(self, side)
        return replace(self, **{side.value: (old or mark) if side in held else None})


def _read(value: Any) -> Marks:
    if value is None:
        return Marks()
    try:
        held = json.loads(bytes(value))
        return Marks(**{side: Mark(**mark) for side, mark in held.items() if mark})
    except (AttributeError, TypeError, ValueError) as damaged:
        raise IdentityUnavailable("the marks of an account are damaged") from damaged


@dataclass(frozen=True, slots=True)
class _Call:
    """One change of an account, as the caller of the port sent it."""

    client: Any
    claims: Mapping[str, Any]
    principal: str
    status: str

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
        call = _Call(client, claims, who, status)
        change = self._enable if status == _ACTIVE else self._disable
        return await change(call)

    async def _disable(self, call: _Call) -> Any:
        """Mark first, so that a repeat still knows whose disabling it finishes."""
        event = StandingEvent(f"{self._side}_disables")
        try:
            await self._adopt(call)
            marks, before = await self._note(call.principal, event, call.mark())
        except (RuntimeError, OSError):
            # The person goes out in any case; the caller learns that the mark is missing.
            await self._set(call, call.status)
            raise
        try:
            done = await self._set(call, marks.status)
        except IdentityRefused:
            if before != marks:
                back = StandingEvent(f"{self._side}_enables")
                await self._note(call.principal, back, None)
            raise
        await self._follow(call, marks.status)
        return done

    async def _enable(self, call: _Call) -> Any:
        """Set the state first: a call that stops halfway is then finished by its repeat."""
        held, _version = await self._held(call.principal)
        if self._side is Side.DIRECTORY and held.directory is None:
            return {}
        event = StandingEvent(f"{self._side}_enables")
        wanted = held.after(event, self._side, None).status
        done = await self._set(call, wanted)
        await self._note(call.principal, event, None)
        await self._follow(call, wanted)
        return done if wanted == _ACTIVE else {"status": wanted, "note": _STAYS_OUT}

    async def _adopt(self, call: _Call) -> None:
        """A state that nobody marked was set past arbora; no directory takes it back."""
        if self._side is not Side.DIRECTORY:
            return
        held, _version = await self._held(call.principal)
        if held.state is not Standing.FREE:
            return
        found = await self._admin.identity(
            call.client,
            call.claims,
            "user",
            "get",
            {"id": call.principal},
            expect="user",
        )
        status = str((found or {}).get("status") or _ACTIVE)
        if status != _ACTIVE:
            mark = replace(call.mark(), who="", why="found so", status=status)
            event = StandingEvent.ARBORA_DISABLES
            await self._note(call.principal, event, mark, Side.ARBORA)

    async def _follow(self, call: _Call, last: str) -> None:
        """Repeat until the account is as the marks say, also when others change them."""
        for _ in range(_TRIES):
            held, _version = await self._held(call.principal)
            if held.status == last:
                return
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
            new = json.dumps(asdict(wanted)).encode()
            if wanted == held or await self._records.put(principal, version, new):
                return wanted, held
        raise IdentityUnavailable("the marks of an account are written all the time")

    async def standing(self, principal: str) -> Standing:
        """Who keeps the person out now."""
        return (await self._held(principal))[0].state

    def __getattr__(self, name: str) -> Any:
        return getattr(self._admin, name)
