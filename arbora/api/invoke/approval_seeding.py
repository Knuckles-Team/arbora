"""Where the seed of a tenant's default approval rules is (ARBORA-HOST-R051.3).

Arbora serves before the rules are seeded. Who needs a rule before that waits for the seed
of the tenant, and after a bound gets the answer that no rule could be read, which approves
nothing. So a rule that is not there yet never makes a call free.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.approval_rules import seed_default_rules

__all__ = [
    "INITIAL",
    "SEED_EDGES",
    "SEED_PAUSE_S",
    "SEED_WAIT_S",
    "TERMINALS",
    "SeedEvent",
    "SeedState",
    "SeedTransitionRefused",
    "TenantSeeds",
    "transition",
]

logger = logging.getLogger(__name__)

#: The pause after a seed that stopped; a reader of a rule does not repeat it sooner.
SEED_PAUSE_S = 60.0
#: How long one seed may take, and how long a reader of a rule waits for it.
SEED_WAIT_S = 20.0
_LOOK_EVERY_S = 0.02


class SeedState(StrEnum):
    NOT_ATTEMPTED = "not_attempted"
    SEEDING = "seeding"
    SEEDED = "seeded"
    #: The engine did not answer, refused the batch or took too long.
    STOPPED = "retry"


class SeedEvent(StrEnum):
    BEGIN = "begin"
    ALL_HANDLED = "all_handled"
    STOP = "stop"


_S, _E = SeedState, SeedEvent
INITIAL = _S.NOT_ATTEMPTED
TERMINALS = (_S.SEEDED,)
SEED_EDGES: Mapping[tuple[SeedState, SeedEvent], SeedState] = MappingProxyType(
    {
        (_S.NOT_ATTEMPTED, _E.BEGIN): _S.SEEDING,
        (_S.SEEDING, _E.ALL_HANDLED): _S.SEEDED,
        (_S.SEEDING, _E.STOP): _S.STOPPED,
        (_S.STOPPED, _E.BEGIN): _S.SEEDING,
    }
)


class SeedTransitionRefused(RuntimeError):
    """An event that the state of the seed does not accept; nothing changes."""

    code = "SEED_TRANSITION_ILLEGAL"

    def __init__(self, from_state: SeedState, event: SeedEvent) -> None:
        self.from_state, self.event = from_state, event
        super().__init__(
            f"{self.code}: machine=tenant_seed from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(current: SeedState, event: SeedEvent) -> SeedState:
    """The one function that decides a move of a seed."""
    target = SEED_EDGES.get((current, event))
    if target is None:
        raise SeedTransitionRefused(current, event)
    return target


@dataclass(slots=True)
class _Seed:
    state: SeedState = INITIAL
    #: After a stop: when a reader of a rule may try again.
    again_at: float = 0.0


class TenantSeeds:
    """The seed of each tenant of this process; safe on any thread and event loop.

    A tenant graph is created by whoever first uses the tenant, not by a start of this
    process, so the first reader of a rule seeds a tenant that the start does not know.
    """

    def __init__(
        self,
        send: Callable[[str, dict[str, Any], str], Awaitable[Any]],
        operations: Iterable[Any],
        clock: Callable[[], float] = time.monotonic,
        wait_s: float = SEED_WAIT_S,
    ) -> None:
        self._send, self._operations = send, tuple(operations)
        self._clock, self._wait_s = clock, wait_s
        self._seeds: dict[str, _Seed] = {}
        self._lock = threading.Lock()

    def state(self, tenant: str) -> SeedState:
        with self._lock:
            return self._seeds.get(tenant, _Seed()).state

    def stopped(self) -> int:
        """How many tenants have no default rules because their seed stopped."""
        with self._lock:
            return sum(seed.state is _S.STOPPED for seed in self._seeds.values())

    async def ensure(self, tenant: str, *, at_once: bool = False) -> bool:
        """Whether the default rules of ``tenant`` are there; seed them, or wait for it.

        One caller seeds and the others wait, each for a bounded time. ``at_once`` does
        not keep the pause after a seed that stopped.
        """
        if self._begins(tenant, at_once):
            await self._seed(tenant)
        give_up = time.monotonic() + self._wait_s
        # Looked at, not signalled: who seeds may be on another event loop.
        while self.state(tenant) is _S.SEEDING and time.monotonic() < give_up:
            await asyncio.sleep(_LOOK_EVERY_S)
        return self.state(tenant) is _S.SEEDED

    def _begins(self, tenant: str, at_once: bool) -> bool:
        with self._lock:
            seed = self._seeds.setdefault(tenant, _Seed())
            early = not at_once and self._clock() < seed.again_at
            if seed.state in (_S.SEEDING, _S.SEEDED) or early:
                return False
            seed.state = transition(seed.state, _E.BEGIN)
            return True

    def _end(self, tenant: str, event: SeedEvent) -> None:
        with self._lock:
            seed = self._seeds[tenant]
            seed.state = transition(seed.state, event)
            seed.again_at = self._clock() + SEED_PAUSE_S

    async def _seed(self, tenant: str) -> None:
        async def bound(method: str, params: dict[str, Any]) -> Any:
            return await self._send(method, params, tenant)

        ended = _E.STOP
        try:
            async with asyncio.timeout(self._wait_s):
                done = await seed_default_rules(bound, tenant, self._operations)
            if done["seeded"]:
                ended = _E.ALL_HANDLED
        except Exception:
            logger.exception("approval rule seed failed for tenant %s", tenant)
        finally:  # also when the caller goes away: the next one may seed
            self._end(tenant, ended)
