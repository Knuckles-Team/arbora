"""Connector calls that a person has to look at before arbora repeats them (R918.58).

A call can end without anybody knowing whether it ran: its answer was lost, arbora died
under it, or only the connector says that it did not begin. While such a call of a person
is open, the bypass approves no other call of the same tool for that person, so an agent
that makes a new plan does not do the same thing twice. The journal entry of the call is
the record. It is closed when a person approved a later call of the tool.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.action_class import parent_class, shown_class
from arbora.api.invoke.audit import CALL_OVER_MS
from arbora.security.anonymous import client_scope

__all__ = [
    "ASKED",
    "CALL",
    "EFFECT_KIND",
    "CallEvent",
    "CallEventIllegal",
    "OpenCall",
    "OpenCalls",
    "asked_by",
    "next_state",
]

logger = logging.getLogger(__name__)

#: The WorkItem kind of one governed effect.
EFFECT_KIND = "arbora.effect"
#: Fields of the journal entry: who called what, and where the call stands.
ASKED, CALL = "asked", "call"
_PAGE, _PAGES = 100, 20


class OpenCall(StrEnum):
    """Where a connector call stands in the journal."""

    RUNNING = "running"
    #: Nobody knows whether it ran, or only the connector says that it did not.
    TO_CHECK = "to_check"
    CLOSED = "closed"


class CallEvent(StrEnum):
    ANSWER = "answer"
    LOSE = "lose"
    #: A person approved a later call of the same tool.
    LOOK = "look"


_EDGES: Mapping[tuple[OpenCall, CallEvent], OpenCall] = MappingProxyType(
    {
        (OpenCall.RUNNING, CallEvent.ANSWER): OpenCall.CLOSED,
        (OpenCall.RUNNING, CallEvent.LOSE): OpenCall.TO_CHECK,
        # Arbora died under the call, so nothing wrote that its answer was lost.
        (OpenCall.RUNNING, CallEvent.LOOK): OpenCall.CLOSED,
        (OpenCall.TO_CHECK, CallEvent.LOOK): OpenCall.CLOSED,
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


def _tools(grant: Mapping[str, Any]) -> list[str]:
    """The connector calls that a plan covers, as the journal names them."""
    whose = str(grant.get("tenant") or ""), str(grant.get("principal") or "")
    named = shown_class(str(grant.get("gate_subject") or "")).split(" and ")
    return [asked for name in named if (asked := asked_by(*whose, name))]


class OpenCalls:
    """Reads and closes the open entries of one person and one tool.

    ``client`` and ``claims`` are those of the journal: the entries of every person are
    in its graph, under the authority of the process.
    """

    def __init__(
        self,
        client: Callable[[], Awaitable[Any]],
        claims: Callable[[], Mapping[str, Any]],
    ) -> None:
        self._client, self._claims = client, claims

    async def any(self, grant: Mapping[str, Any], now_ms: int) -> bool:
        """Whether a person has to look first; also when that can not be read."""
        try:
            claims = dict(self._claims())
            client = await self._client()
            with client_scope(client, claims):
                return bool(await _open(client.work_items, claims, grant, now_ms))
        except Exception:
            logger.warning("the open calls of a tool can not be read", exc_info=True)
            return True

    async def close(self, grant: Mapping[str, Any], now_ms: int) -> None:
        """A person approved a call of this tool, so they looked at the ones before."""
        try:
            claims = dict(self._claims())
            client = await self._client()
            with client_scope(client, claims):
                for item in await _open(client.work_items, claims, grant, now_ms):
                    await _look(client.work_items, claims, item, now_ms)
        except Exception:
            logger.warning("an open call stays open", exc_info=True)


async def _open(
    work_items: Any, claims: Mapping[str, Any], grant: Mapping[str, Any], now_ms: int
) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    for asked in _tools(grant):
        found += await _entries(work_items, claims, asked, OpenCall.TO_CHECK)
        running = await _entries(work_items, claims, asked, OpenCall.RUNNING)
        found += _left_behind(running, now_ms)
    return found


async def _entries(
    work_items: Any, claims: Mapping[str, Any], asked: str, state: OpenCall
) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    cursor: str | None = None
    for _ in range(_PAGES):
        page = await work_items.list(
            tenant=str(claims["tenant"]),
            kind=EFFECT_KIND,
            metadata_match={ASKED: asked, CALL: state.value},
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


def _left_behind(
    running: Iterable[Mapping[str, Any]], now_ms: int
) -> list[Mapping[str, Any]]:
    return [
        item for item in running if now_ms - int(item["updated_at_ms"]) > CALL_OVER_MS
    ]
