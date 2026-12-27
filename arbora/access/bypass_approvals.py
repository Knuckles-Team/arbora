"""Arbora approves in the place of a person who switched that on (ARBORA-OPS-R918.29).

The mode takes the place of the wait for a person and of nothing else. It covers what the
person asks for in a session of their own, also through an agent that runs in that session.
A session that acts for another party, a service, a run that arbora took up again and a
client that the host does not name wait for an approval as before. Each execution is recorded
before it happens, in a record of its own kind: nothing here looks like a person's decision.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from arbora.access.approval_decision import (
    ApprovalAuthority,
    ApprovalRefusal,
    Approved,
    is_directory_id,
)
from arbora.access.bypass import DAY_MS, Allowance
from arbora.access.bypass_judgement import Act, bypass_covers
from arbora.access.bypass_switch import BypassSwitch, Switch
from arbora.core.bypass_answers import note_bypass
from arbora.security.actor_context import SessionUse
from arbora.security.anonymous import admitted_actor
from arbora.security.proposer import HUMAN, proposer_of

__all__ = ["LOCAL_CLIENT", "MOST_COUNTED", "BypassApprovals", "remind"]

logger = logging.getLogger(__name__)
_REMINDER = (
    "Arbora approves your requests by itself. In the last 24 hours it approved {count}. "
    "The list is in your approvals. You can end it in every client, and on the host with: "
    "sudo arbora-identity bypass forbid"
)
#: How the file of the host names every client of an arbora without sign-in.
LOCAL_CLIENT = "local"
#: The daily message counts no further than this.
MOST_COUNTED = 1_000
#: Whether another party acts, and who uses the session. A run that was taken up again, and
#: a session that does not say who uses it, wait.
_COVERED = frozenset({(False, SessionUse.REQUEST), (False, SessionUse.RUN)})


class BypassApprovals:
    """The one place that decides whether arbora approves by itself."""

    def __init__(
        self,
        switch: BypassSwitch,
        authority: ApprovalAuthority,
        *,
        clock_ms: Callable[[], int] = lambda: int(time.time() * 1000),
        session_of_call: Callable[[], str] = lambda: "",
    ) -> None:
        """``session_of_call`` names the conversation in which the call is made, or none."""
        self.switch = switch
        self._authority = authority
        self._clock_ms = clock_ms
        self._session_of_call = session_of_call

    async def person_of(self, session: Any) -> str | None:
        """The active person of the directory whose own session this is."""
        subject, _kind = proposer_of(session)
        here = is_directory_id(session, subject)
        return await self._authority.person_of(str(session.tenant), subject, here=here)

    async def lets(self, session: Any, act: Act, place: str) -> Switch | None:
        """The switch by which ``act`` runs without a question in the session ``place``."""
        if not bypass_covers(act):
            return None
        try:
            return await self._holder(session, place)
        except Exception:
            logger.warning("the bypass did not cover a step", exc_info=True)
            return None

    async def _holder(self, session: Any, place: str | None = None) -> Switch | None:
        """The switch that covers this call of ``session``, by the state of now."""
        tenant = str(getattr(session, "tenant", ""))
        allowed = self.switch.allowance(tenant)
        if allowed is None or not _own_session(session, allowed):
            return None
        person = await self.person_of(session)
        if person is None:
            return None
        return await self.switch.covering(tenant, person, self._here(place))

    def _here(self, place: str | None) -> str:
        return self._session_of_call() if place is None else place

    async def of(self, session: Any) -> Switch | None:
        """What covers a call of ``session`` now, or nothing."""
        try:
            return await self._holder(session)
        except ApprovalRefusal:
            return None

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
            switch = await self._holder(session)
            if switch is None or asked_at_ms < switch.since_ms:
                return False
            await self._authority.record_auto(
                switch.tenant, ref, {**facts, **self._in_place_of(switch, session)}
            )
        except Exception:
            logger.warning("the bypass did not approve a request", exc_info=True)
            return False
        note_bypass(switch.person)
        return True

    async def _switches(self, tenant: str, person: str) -> set[tuple[str, Any]]:
        """What the person has on now: for which session, and since when."""
        now = await self.switch.standing(tenant, person)
        return {(one.session, one.since_ms) for one in now}

    def _in_place_of(self, switch: Switch, session: Any) -> dict[str, Any]:
        """Whose switch it was, for the record of the approval."""
        return {
            "approver": switch.person,
            "subject": proposer_of(session)[0],
            "for_session": switch.session,
            "since_ms": switch.since_ms,
            "until_ms": switch.until_ms,
            "at_ms": self._clock_ms(),
        }

    async def approved(self, tenant: str, ref: str, digest: str) -> Approved | None:
        """The record of ``ref`` while the same switch is still on, else ``None``."""
        if self.switch.allowance(tenant) is None:
            return None
        found = await self._authority.auto_of(tenant, ref)
        if found is None or found.get("request_digest") != digest:
            return None
        person, subject = str(found["approver"]), str(found["subject"])
        if _recorded_for(found) not in await self._switches(tenant, person):
            return None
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
        tenant, person = str(session.tenant), await self.person_of(session)
        return await self.executions(tenant, person, limit=limit) if person else []


def _recorded_for(found: Mapping[str, Any]) -> tuple[str, Any]:
    return str(found.get("for_session") or ""), found.get("since_ms")


def _own_session(session: Any, allowed: Allowance) -> bool:
    """A person signed in, for themselves, through a client that the host names."""
    through = _client_of(session)
    if through not in allowed.clients or session.tenant != allowed.tenant:
        return False
    return (session.actor.delegated, session.actor.used_by) in _COVERED


def _client_of(session: Any) -> str | None:
    """The client of a person's session; nothing for a service or an unknown party."""
    if session is None:
        return None
    if admitted_actor(session.actor):
        return LOCAL_CLIENT
    known = proposer_of(session)[1] == HUMAN
    return str(session.actor.asked_through) if known else None


async def remind(
    bypass: BypassApprovals,
    keys: Callable[[str], Any],
    send: Callable[[str, str], bool],
    now_ms: int,
) -> bool:
    """Tell each person once a day that their mode is on; false when nothing was due."""
    allowed = bypass.switch.allowance_of_host()
    if allowed is None:
        return False
    told = [
        await _remind_one(bypass, keys(allowed.tenant), send, (switches[0], now_ms))
        for person in allowed.people
        if (switches := await bypass.switch.standing(allowed.tenant, person))
    ]
    return any(told)


async def _remind_one(
    bypass: BypassApprovals,
    store: Any,
    send: Callable[[str, str], bool],
    about: tuple[Switch, int],
) -> bool:
    switch, now_ms = about
    # Each switching on has a message of its own, whoever did it.
    key = f"reminded:{switch.person}:{switch.since_ms}"
    if now_ms - await store.number(key) < DAY_MS:
        return False
    done = await bypass.executions(
        switch.tenant, switch.person, since_ms=now_ms - DAY_MS
    )
    count = f"{'at least ' if len(done) == MOST_COUNTED else ''}{len(done)}"
    if not send(switch.person, _REMINDER.format(count=count)):
        logger.warning("the daily reminder of the bypass did not leave")
        return False
    await store.raise_number(key, now_ms)
    return True
