"""Where arbora keeps from when on a person's tokens count (ARBORA-IDENTITY-R055).

The records are private to the identity of arbora's own process in the engine's key-value
store. Nobody else can read or write them, whatever rights they hold.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict
from importlib import import_module
from types import MappingProxyType
from typing import Any

from arbora.security.token_age import ALWAYS, Cutoff

from .engine import IdentityUnavailable
from .present_person import reached_roles

logger = logging.getLogger(__name__)

__all__ = ["CutoffAdmin", "TokenCutoffs"]

_NAMESPACE = "arbora.identity.token-cutoff"
_ANSWER_S = 2.0
_TRIES = 5


async def _client_is_loaded() -> None:
    """Load the client's models before the time of an answer runs.

    The first call of a process loads them, and that takes seconds. A host command makes
    only a few calls, so its first one never came in time and left older tokens valid.
    """
    await asyncio.to_thread(import_module, "medulla.generated.models")


class TokenCutoffs:
    """The records, read and written as arbora's process."""

    def __init__(
        self,
        connect: Callable[[], Awaitable[Any]],
        graph: str,
        process: Callable[[], Mapping[str, Any]],
    ) -> None:
        self._connect, self._graph, self._process = connect, graph, process

    async def _send(self, send: Any, principal: str, **more: Any) -> Any:
        from arbora.security.anonymous import client_scope

        where = {"namespace": _NAMESPACE, "key": principal, "shared": False}
        await _client_is_loaded()
        async with asyncio.timeout(_ANSWER_S):
            client = await self._connect()
            with client_scope(client, dict(self._process())):
                answer = await send(client, {**where, **more}, self._graph)
        return answer.payload

    async def _stored(self, principal: str) -> tuple[Cutoff | None, int]:
        """The record and its version; ``None`` for one that is damaged."""
        from medulla.generated.storage import send_kv_get

        entry = await self._send(send_kv_get, principal)
        if entry is None:
            return ALWAYS, 0
        try:
            stated = json.loads(bytes(entry["value"]))
            held = Cutoff(**{k: int(v) for k, v in stated.items()})
        except (KeyError, TypeError, ValueError, AttributeError):
            held = None
        return held, int(entry["version"])

    async def read(self, principal: str) -> Cutoff:
        """The person's times; an unreadable record raises and so refuses."""
        held, _version = await self._stored(principal)
        if held is None:
            raise IdentityUnavailable("a person's record is damaged")
        return held

    async def reached(self, principal: str) -> set[str]:
        """The roles that count for an active person now, from wherever they have them."""
        from arbora.security.anonymous import client_scope

        await _client_is_loaded()
        async with asyncio.timeout(_ANSWER_S):
            client = await self._connect()
            with client_scope(client, dict(self._process())):
                answer = await client.consensus.get_identity(principal)
        return reached_roles(principal, "active", answer)

    async def move(self, principal: str, to: Cutoff) -> None:
        """Move the person's times to those of ``to`` where they are later.

        A damaged record is replaced. Its times are unknown, so the new one counts for
        all of them.

        Raises:
            IdentityUnavailable: the record could not be written.
        """
        from medulla.generated.storage import send_kv_cas

        for _ in range(_TRIES):
            held, version = await self._stored(principal)
            if held is None:
                wanted = to.with_later(Cutoff(roles=to.tokens, everywhere=to.tokens))
            else:
                wanted = held.with_later(to)
            if wanted == held:
                return
            new = json.dumps(asdict(wanted)).encode()
            done = await self._send(
                send_kv_cas, principal, expected_version=version, new=new
            )
            if done["swapped"]:
                return
        raise IdentityUnavailable("a person's record is written by others all the time")


#: What takes something from one person: the field that names them.
_WITHDRAWS = MappingProxyType(
    {
        ("user", "set_status"): "principal_id",
        ("access", "change_user_role"): "principal_id",
        ("access", "change_membership"): "principal_id",
        ("session", "revoke_all"): "id",
    }
)
_GIVES = frozenset({"active", "add"})


def _times(family: str, now: int) -> Cutoff:
    """What a withdrawal at ``now`` writes: the end of all sessions takes no right."""
    if family == "session":
        return Cutoff(tokens=now, everywhere=now)
    return Cutoff(tokens=now, roles=now)


def _loser(family: str, op: str, request: Mapping[str, Any] | None) -> str:
    """The person who loses something by the call; empty when nobody does."""
    field = _WITHDRAWS.get((family, op))
    if field is None or request is None:
        return ""
    if request.get("status", request.get("change")) in _GIVES:
        return ""
    return str(request[field])


class CutoffAdmin:
    """The administration port that ends a person's tokens when it takes a right.

    The served operations, the directory sync, SCIM and the host commands all pass here.
    """

    def __init__(self, admin: Any, cutoffs: TokenCutoffs) -> None:
        self._admin, self._cutoffs = admin, cutoffs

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
        loser = _loser(family, op, request)
        ended = not loser or await self._end_tokens(loser, family)
        done = await self._admin.identity(
            client, claims, family, op, request, expect=expect
        )
        if not ended:
            raise IdentityUnavailable(
                "the right is taken, but older tokens could not be ended; repeat"
            )
        return done

    async def _end_tokens(self, person: str, family: str) -> bool:
        """Whether the time was written; the right is taken in any case."""
        try:
            await self._cutoffs.move(person, _times(family, int(time.time())))
        except (RuntimeError, OSError, ValueError, KeyError, TypeError) as fault:
            logger.error(
                "older tokens of a person who loses a right still count",
                exc_info=fault,
            )
            return False
        return True

    async def reached(self, principal: str) -> set[str]:
        """The roles that count for an active person now, those of the provider too."""
        return await self._cutoffs.reached(principal)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._admin, name)
