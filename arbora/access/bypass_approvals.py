"""Arbora approves in the place of one person who switched that on (ARBORA-OPS-R918.29).

The mode takes the place of the wait for a person and of nothing else. It covers what the
person asks for in a session of their own, also through an agent that runs in that session.
A session that acts for another party, a service, a run that arbora took up again and a
client the switch does not name wait for an approval as before. Each execution is recorded
before it happens, in a record of its own kind: nothing here looks like a person's decision.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from arbora.access.approval_decision import (
    ApprovalAuthority,
    ApprovalRefusal,
    Approved,
    is_directory_id,
)
from arbora.access.bypass import DAY_MS, Bypass, read_bypass
from arbora.core.bypass_answers import note_bypass
from arbora.security.actor_context import SessionUse
from arbora.security.proposer import HUMAN, proposer_of

__all__ = ["MOST_COUNTED", "BypassApprovals", "remind"]

logger = logging.getLogger(__name__)
#: The daily message counts no further than this.
MOST_COUNTED = 1_000
#: Whether another party acts, and who uses the session. A run that was taken up again, and
#: a session that does not say who uses it, wait.
_COVERED = frozenset({(False, SessionUse.REQUEST), (False, SessionUse.RUN)})


class BypassApprovals:
    """The one place that decides whether arbora approves by itself."""

    def __init__(
        self,
        folder: Path,
        authority: ApprovalAuthority,
        *,
        clock_ms: Callable[[], int] = lambda: int(time.time() * 1000),
        read: Callable[[Path, int], Bypass | None] = read_bypass,
    ) -> None:
        self._folder = folder
        self._authority = authority
        self._clock_ms = clock_ms
        self._read = read

    def now(self) -> Bypass | None:
        """The switch as the file states it at this moment; nothing is kept."""
        return self._read(self._folder, self._clock_ms())

    async def _holder(self, session: Any) -> tuple[Bypass, str] | None:
        """The switch and the subject, when ``session`` is the named person's own."""
        found = self.now()
        if found is None or not _own_session(session, found):
            return None
        subject, _kind = proposer_of(session)
        person = await self._authority.person_of(
            found.tenant, subject, here=is_directory_id(session, subject)
        )
        return (found, subject) if person == found.person else None

    async def of(self, session: Any) -> Bypass | None:
        """The mode of the person of ``session``, for that person to see."""
        try:
            held = await self._holder(session)
        except ApprovalRefusal:
            return None
        return held[0] if held else None

    async def covers(self, session: Any, asked_at_ms: int) -> bool:
        """Whether a plan asked for then runs without waiting for a person; no record."""
        switch = await self.of(session)
        return switch is not None and asked_at_ms >= switch.since_ms

    async def approve(
        self,
        session: Any,
        ref: str,
        facts: Mapping[str, Any],
        *,
        asked_at_ms: int,
    ) -> bool:
        """Record that arbora approves ``ref`` for this person; false when it does not.

        ``asked_at_ms`` is the engine's time of the request. What was asked for before the
        mode began still waits for the person.
        """
        try:
            held = await self._holder(session)
            if held is None:
                return False
            switch, subject = held
            if asked_at_ms < switch.since_ms:
                return False
            await self._authority.record_auto(
                switch.tenant,
                ref,
                {
                    **facts,
                    "approver": switch.person,
                    "subject": subject,
                    "since_ms": switch.since_ms,
                    "at_ms": self._clock_ms(),
                },
            )
        except Exception:
            logger.warning("the bypass did not approve a request", exc_info=True)
            return False
        note_bypass(switch.person)
        return True

    async def approved(self, tenant: str, ref: str, digest: str) -> Approved | None:
        """The record of ``ref`` while the same switch is still on, else ``None``."""
        switch = self.now()
        if switch is None or switch.tenant != tenant:
            return None
        found = await self._authority.auto_of(tenant, ref)
        wanted = (switch.person, switch.since_ms, digest)
        if found is None or wanted != tuple(
            found.get(name) for name in ("approver", "since_ms", "request_digest")
        ):
            return None
        person, subject = str(found["approver"]), str(found["subject"])
        return Approved(person, person, subject, int(found["at_ms"]), False, "bypass")

    async def executions(
        self, tenant: str, person: str, *, since_ms: int = 0, limit: int = MOST_COUNTED
    ) -> list[dict[str, Any]]:
        """What arbora approved for ``person``, the newest first; also once it is off."""
        return await self._authority.auto_records(
            tenant, person, since_ms=since_ms, limit=limit
        )

    async def executions_of(self, session: Any, limit: int) -> list[dict[str, Any]]:
        """The newest executions of the person of ``session``."""
        tenant = str(session.tenant)
        subject, _kind = proposer_of(session)
        person = await self._authority.person_of(
            tenant, subject, here=is_directory_id(session, subject)
        )
        return await self.executions(tenant, person, limit=limit) if person else []


def _own_session(session: Any, switch: Bypass) -> bool:
    """A person signed in, for themselves, through a client the switch names."""
    if session is None or proposer_of(session)[1] != HUMAN:
        return False
    actor = session.actor
    return (
        (actor.delegated, actor.used_by) in _COVERED
        and session.tenant == switch.tenant
        and actor.asked_through in switch.clients
    )


async def remind(
    bypass: BypassApprovals,
    keys: Callable[[str], Any],
    send: Callable[[str, str], bool],
    now_ms: int,
) -> bool:
    """Tell the person once a day that the mode is on; false when nothing was due."""
    switch = bypass.now()
    if switch is None:
        return False
    # Each switching on has a message of its own, whoever did it.
    store, key = keys(switch.tenant), f"reminded:{switch.person}:{switch.since_ms}"
    last = await store.number(key)
    if now_ms - last < DAY_MS:
        return False
    count = len(
        await bypass.executions(switch.tenant, switch.person, since_ms=now_ms - DAY_MS)
    )
    text = (
        "Arbora approves your requests by itself. In the last 24 hours it approved "
        f"{'at least ' if count == MOST_COUNTED else ''}{count}. The list is in your approvals. To end it, run on the host: "
        "sudo arbora-identity bypass off"
    )
    if not send(switch.person, text):
        logger.warning("the daily reminder of the bypass did not leave")
        return False
    await store.raise_number(key, now_ms)
    return True
