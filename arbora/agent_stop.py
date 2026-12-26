"""The stop of all agents of a person, or of a whole tenant (ARBORA-OPS-R022.2.36).

One record says that a person's agents are stopped, and one that all agents of the tenant
are. The records are the truth: every process of arbora reads them, and a restart finds
them. A start asks before it is accepted. A run asks before each step, model request and
tool call, and it is looked after while it waits for one of them. So a start that was
accepted beside the stop ends as well.

A record that was read is used for at most ``FRESH_S`` seconds. When no record can be read,
nobody knows whether agents may work, so the run does not go on.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, cast

from arbora.core.process_kv import ProcessKv
from arbora.security.proposer import proposer_of

__all__ = ["FRESH_S", "STOP_NAMESPACE", "AgentStop", "AgentStops", "Scope"]

STOP_NAMESPACE = "agents.stop"
#: How long a process uses a record that it read.
FRESH_S = 1.0
#: How often a write is tried when another one changed the record first.
_WRITE_TRIES = 5
#: How many people the kept answers cover before the old ones are thrown away.
_MOST_KEPT = 1_024

Scope = Literal["own", "all"]


@dataclass(frozen=True, slots=True)
class AgentStop:
    """One record: whether agents are stopped, and who changed that last."""

    stopped: bool = False
    by: str = ""
    at_ms: int = 0
    reason: str = ""


def _key_of(scope: Scope, person: str) -> str:
    return "all" if scope == "all" else f"person:{person}"


class AgentStops:
    """Reads and writes the stops in the tenant of the verified session."""

    def __init__(
        self,
        engine_of: Callable[[], Any],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._records = ProcessKv(engine_of, STOP_NAMESPACE)
        self._clock = clock
        #: The last answer for a person of a tenant, and when it was asked for.
        self._kept: dict[tuple[str, str], tuple[float, bool]] = {}

    async def read(self, session: Any, scope: Scope) -> AgentStop:
        """The record as it is now."""
        return await self._read(_key_of(scope, proposer_of(session)[0]))

    async def _read(self, key: str) -> AgentStop:
        found = await self._records.get(key)
        return AgentStop() if found is None else AgentStop(**found[0])

    async def write(
        self, session: Any, scope: Scope, *, stopped: bool, reason: str = ""
    ) -> AgentStop:
        """Stop or allow agents; a record that already says so stays as it is."""
        person = proposer_of(session)[0]
        key = _key_of(scope, person)
        for _ in range(_WRITE_TRIES):
            found = await self._records.get(key)
            held, version = ({}, 0) if found is None else found
            now = AgentStop(**held)
            if now.stopped == stopped:
                break
            now = AgentStop(stopped, person, int(time.time() * 1000), reason)
            record = {name: getattr(now, name) for name in AgentStop.__slots__}
            if await self._records.cas(key, version, record):
                break
        else:
            raise RuntimeError("the record of the stop changed under every try")
        self._kept.clear()
        return now

    async def stopped(self, session: Any) -> bool:
        """Whether the agents of the person of ``session`` are stopped."""
        return await self.stopped_for(str(session.tenant), proposer_of(session)[0])

    async def stopped_for(self, tenant: str, person: str) -> bool:
        """The same for ``person``; the bound session is of the same ``tenant``."""
        who = (tenant, person)
        asked_at = self._clock()
        kept = self._kept.get(who)
        if kept is not None and asked_at - kept[0] < FRESH_S:
            return kept[1]
        records = await asyncio.gather(
            *(
                self._read(_key_of(cast("Scope", scope), person))
                for scope in ("own", "all")
            )
        )
        answer = any(record.stopped for record in records)
        if len(self._kept) >= _MOST_KEPT:
            self._kept.clear()
        self._kept[who] = (asked_at, answer)
        return answer
