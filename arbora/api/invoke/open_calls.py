"""Connector calls that a person has to look at before arbora repeats them (R918.58).

A call can end without anybody knowing whether it ran: its answer was lost, arbora died
under it, or only the connector says that it did not begin. While such a call of a person
is open, the bypass approves no other call of the same tool for that person, so an agent
that makes a new plan does not do the same thing twice. A call that still runs holds the
next one back as well, but asks nobody: it is over soon. The journal entry of the call is
the record. It is closed when a person approved a later call of the tool.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, NamedTuple

from arbora.api.invoke.action_class import joint_of, parent_class
from arbora.api.invoke.audit import CALL_OVER_MS
from arbora.security.anonymous import client_scope

__all__ = [
    "ALIKE",
    "ASKED",
    "CALL",
    "PLAN",
    "EFFECT_KIND",
    "CallEvent",
    "CallEventIllegal",
    "Called",
    "Earlier",
    "OpenCall",
    "OpenCalls",
    "asked_by",
    "asked_fields",
    "connectors_of",
    "next_state",
]

logger = logging.getLogger(__name__)

#: The WorkItem kind of one governed effect.
EFFECT_KIND = "arbora.effect"
#: Fields of the journal entry: who called what, and where the call stands.
ASKED, CALL = "asked", "call"
#: The same with the connector instead of its server name, and the plan of the call.
ALIKE, PLAN = "alike", "plan"
_PAGE, _PAGES = 100, 20


class OpenCall(StrEnum):
    """Where a connector call stands in the journal."""

    RUNNING = "running"
    #: Nobody knows whether it ran, or only the connector says that it did not.
    TO_CHECK = "to_check"
    CLOSED = "closed"
    #: Its plan was not used and nothing was sent, so the same call can come again.
    NOT_BEGUN = "not_begun"


class Earlier(StrEnum):
    """What earlier calls of the same person and tool say about the next one."""

    NONE = "none"
    #: One still runs, so the next one is tried again later.
    RUNNING = "running"
    #: Nobody knows how one ended, so a person looks first.
    TO_CHECK = "to_check"


class CallEvent(StrEnum):
    ANSWER = "answer"
    LOSE = "lose"
    #: A person approved a later call of the same tool.
    LOOK = "look"
    #: The plan could not be used just now.
    RELEASE = "release"
    #: The same call came again with its plan.
    TAKE_UP = "take_up"
    #: Its attempt ended before the plan was used, and the same call came again.
    TAKE_OVER = "take_over"


_EDGES: Mapping[tuple[OpenCall, CallEvent], OpenCall] = MappingProxyType(
    {
        (OpenCall.RUNNING, CallEvent.ANSWER): OpenCall.CLOSED,
        (OpenCall.RUNNING, CallEvent.LOSE): OpenCall.TO_CHECK,
        # Arbora died under the call, so nothing wrote that its answer was lost.
        (OpenCall.RUNNING, CallEvent.LOOK): OpenCall.CLOSED,
        (OpenCall.TO_CHECK, CallEvent.LOOK): OpenCall.CLOSED,
        (OpenCall.RUNNING, CallEvent.RELEASE): OpenCall.NOT_BEGUN,
        (OpenCall.NOT_BEGUN, CallEvent.TAKE_UP): OpenCall.RUNNING,
        (OpenCall.RUNNING, CallEvent.TAKE_OVER): OpenCall.RUNNING,
    }
)


class CallEventIllegal(RuntimeError):
    """The entry can not take this event where it stands."""

    def __init__(self, state: OpenCall, event: CallEvent) -> None:
        super().__init__(f"a call that is {state} takes no {event}")
        self.state, self.event = state, event


def next_state(state: OpenCall, event: CallEvent) -> OpenCall:
    try:
        return _EDGES[state, event]
    except KeyError:
        raise CallEventIllegal(state, event) from None


def asked_by(tenant: str, principal: str, called: str) -> str:
    """One person and one connector tool; empty when ``called`` is no connector call."""
    if parent_class(called) is None:
        return ""
    return hashlib.sha256(json.dumps([tenant, principal, called]).encode()).hexdigest()


class Called(NamedTuple):
    """One call as its journal entry names it."""

    tenant: str
    principal: str
    action_class: str
    plan_ref: str = ""


def _nobody_knows(_server: str) -> str:
    return ""


def connectors_of(declarations: Any) -> Callable[[str], str]:
    """How to find the connector that a server states in its accepted pack."""

    def connector_of(server: str) -> str:
        said = None if declarations is None else declarations.declaration_of(server)
        return str((said or {}).get("connector") or "")

    return connector_of


def _alike(called: Called, connector_of: Callable[[str], str]) -> str:
    """The same connector under another server name; empty when it is not known."""
    server, _, tool = called.action_class.partition(":")[2].partition(":")
    connector = connector_of(server)
    whose = [called.tenant, called.principal, "connector", connector, tool]
    return hashlib.sha256(json.dumps(whose).encode()).hexdigest() if connector else ""


def asked_fields(
    called: Called | None, connector_of: Callable[[str], str] = _nobody_knows
) -> dict[str, str]:
    """What the entry of a connector call says besides its binding; else nothing."""
    asked = "" if called is None else asked_by(*called[:3])
    if called is None or not asked:
        return {}
    return {
        ASKED: asked,
        ALIKE: _alike(called, connector_of),
        PLAN: called.plan_ref,
        CALL: OpenCall.RUNNING.value,
    }


def _classes(subject: str) -> tuple[str, ...]:
    """The classes that a plan covers; a tool may have any text in its name."""
    joint = joint_of(subject)
    return (subject,) if joint is None else (joint.outer, joint.inner)


class OpenCalls:
    """Reads and closes the open entries of one person and one tool.

    ``client`` and ``claims`` are those of the journal: the entries of every person are
    in its graph, under the authority of the process.
    """

    def __init__(
        self,
        client: Callable[[], Awaitable[Any]],
        claims: Callable[[], Mapping[str, Any]],
        connector_of: Callable[[str], str] = _nobody_knows,
    ) -> None:
        self._client, self._claims = client, claims
        self._connector_of = connector_of

    async def earlier(self, plan: Mapping[str, Any], now_ms: int) -> Earlier:
        """What the calls before ``plan`` say; a person looks when that can not be read."""
        try:
            claims = dict(self._claims())
            client = await self._client()
            with client_scope(client, claims):
                found = await self._entries_of(client.work_items, claims, plan["grant"])
        except Exception:
            logger.warning("the open calls of a tool can not be read", exc_info=True)
            return Earlier.TO_CHECK
        if _doubtful(found, now_ms):
            return Earlier.TO_CHECK
        own = str(plan["lease_id"])
        others = (item for item in found if item["metadata"].get(PLAN) != own)
        return Earlier.RUNNING if any(others) else Earlier.NONE

    async def _entries_of(
        self, work_items: Any, claims: Mapping[str, Any], grant: Mapping[str, Any]
    ) -> list[Mapping[str, Any]]:
        """Every entry of the plan's calls that is not closed."""
        whose = str(grant.get("tenant") or ""), str(grant.get("principal") or "")
        found: dict[str, Mapping[str, Any]] = {}
        for name in _classes(str(grant.get("gate_subject") or "")):
            fields = asked_fields(Called(*whose, name), self._connector_of)
            for match in _matches(fields):
                for item in await _entries(work_items, claims, match):
                    found[str(item["work_item_id"])] = item
        return list(found.values())

    async def close(self, grant: Mapping[str, Any], now_ms: int) -> None:
        """A person approved a call of this tool, so they looked at the ones before."""
        try:
            claims = dict(self._claims())
            client = await self._client()
            with client_scope(client, claims):
                found = await self._entries_of(client.work_items, claims, grant)
                for item in _doubtful(found, now_ms):
                    await _look(client.work_items, claims, item, now_ms)
        except Exception:
            logger.warning("an open call stays open", exc_info=True)


def _matches(fields: Mapping[str, str]) -> list[dict[str, str]]:
    """What the entries to look for say: by server name, and by connector if known."""
    return [
        {name: fields[name], CALL: state.value}
        for name in (ASKED, ALIKE)
        if fields.get(name)
        for state in (OpenCall.TO_CHECK, OpenCall.RUNNING)
    ]


async def _entries(
    work_items: Any, claims: Mapping[str, Any], match: Mapping[str, str]
) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    cursor: str | None = None
    for _ in range(_PAGES):
        page = await work_items.list(
            tenant=str(claims["tenant"]),
            kind=EFFECT_KIND,
            metadata_match=dict(match),
            cursor=cursor,
            limit=_PAGE,
        )
        found += page["items"]
        cursor = page.get("next_cursor")
        if cursor is None:
            return found
    raise RuntimeError("too many open calls of one tool")


async def _look(
    work_items: Any, claims: Mapping[str, Any], item: Mapping[str, Any], now_ms: int
) -> None:
    written = dict(item["metadata"])
    state = next_state(OpenCall(written[CALL]), CallEvent.LOOK)
    stored = await work_items.cas_metadata(
        tenant=str(claims["tenant"]),
        work_item_id=str(item["work_item_id"]),
        expected_status=[str(item["status"])],
        now_ms=now_ms,
        expected_metadata=written,
        set_metadata={**written, CALL: state.value},
    )
    if stored.get("outcome") != "applied":
        raise RuntimeError("the entry changed meanwhile")


def _doubtful(found: list[Mapping[str, Any]], now_ms: int) -> list[Mapping[str, Any]]:
    """Not one that still runs: nobody has looked at its end yet."""
    return [item for item in found if _in_doubt(item, now_ms)]


def _in_doubt(item: Mapping[str, Any], now_ms: int) -> bool:
    """Whether nobody knows how the call ended; arbora may have died under it."""
    if item["metadata"][CALL] == OpenCall.TO_CHECK:
        return True
    return now_ms - int(item["updated_at_ms"]) > CALL_OVER_MS
