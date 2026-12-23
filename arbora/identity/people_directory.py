"""The engine calls behind ``arbora.security.people`` (ARBORA-IDENTITY-R009.3).

The identity broker signs a person in with ``identity:authenticate``. The host's own process
reads an existing link and the present rights with ``identity:read`` and ``security:admin``.
Neither runs as the person.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.core.settings import RuntimeConfig
from arbora.security.bearer import person_token_seconds, service_token_seconds
from arbora.security.people import DirectoryPeople, directory_people
from arbora.security.provider_claims import SIGN_IN_CLIENTS, sign_in_clients
from arbora.security.token_age import Cutoff

from .deployment_settings import own_issuer, provider_of
from .engine import IdentityUnavailable
from .present_person import PresentPerson, present_person
from .token_cutoffs import TokenCutoffs

__all__ = ["EngineDirectory", "bind_people"]

logger = logging.getLogger(__name__)

SIGN_IN_S = 5.0
READ_S = 2.0
#: The audit event of a new person or of changed roles.
ROLES_EVENT = "identity.person.roles"
_NOT_FOUND = "IDENTITY_NOT_FOUND"
#: The engine's answers for a session that ended, ran out or was made before a new mode.
_SESSION_ENDED = frozenset({_NOT_FOUND, "SESSION_EPOCH_STALE"})
#: The engine's bound of one evidence value, in bytes; role names are ASCII.
_EVIDENCE_MAX = 256


class EngineDirectory:
    """People as the engine's identity store holds them."""

    def __init__(
        self,
        connect: Callable[[], Awaitable[Any]],
        graph: str,
        *,
        broker: Callable[[], Awaitable[Mapping[str, Any]]],
        process: Callable[[], Mapping[str, Any]],
        cutoffs: TokenCutoffs,
    ) -> None:
        self._connect, self._graph = connect, graph
        self._broker, self._process = broker, process
        self._cutoffs = cutoffs

    async def _send(
        self, claims: Mapping[str, Any], op: Mapping[str, Any], limit: float
    ) -> Any:
        """The original payload of one engine ``Identity`` operation."""
        from medulla.generated.security import decode_identity, send_identity

        from arbora.security.anonymous import client_scope

        async with asyncio.timeout(limit):
            client = await self._connect()
            with client_scope(client, dict(claims)):
                answer = await send_identity(client, {"op": dict(op)}, self._graph)
        decode_identity(answer)
        return answer.payload

    async def sign_in(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        """``external_login``; the engine session it opens is closed at once.

        The engine keeps 32 sessions for each person and drops the oldest. One that
        stayed open for each token would end the person's session in the browser.
        """
        try:
            return await self.open_session(request)
        finally:
            await self._close(str(request["session_token"]))

    async def open_session(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        """``external_login``; its engine session stays open for the person's browser."""
        op = {"family": "credential", "op": "external_login", "request": dict(request)}
        payload = await self._send(await self._broker(), op, SIGN_IN_S)
        value = payload.get("value") if isinstance(payload, Mapping) else None
        if not isinstance(value, Mapping):
            raise IdentityUnavailable("the sign-in answer is outside its contract")
        return value

    async def session_holder(self, secret: str) -> str | None:
        """Whose live session this is; looking at it keeps it from ending unused."""
        op = {
            "family": "session",
            "op": "resolve",
            "request": {"session_token": secret},
        }
        try:
            payload = await self._send(await self._broker(), op, READ_S)
        except RuntimeError as error:
            if getattr(error, "code", "") in _SESSION_ENDED:
                return None
            raise
        value = payload.get("value") if isinstance(payload, Mapping) else None
        found = value.get("principal_id") if isinstance(value, Mapping) else None
        if not found:
            raise IdentityUnavailable("the session's answer is outside its contract")
        return str(found)

    async def end_session(self, secret: str) -> None:
        op = {"family": "session", "op": "revoke", "request": {"session_token": secret}}
        await self._send(await self._broker(), op, READ_S)

    async def _close(self, token: str) -> None:
        try:
            await self.end_session(token)
        except (RuntimeError, OSError, ValueError) as error:
            # A refused sign-in opened none; one that stays open expires by itself.
            logger.info("no engine session was closed: %s", error)

    async def linked(self, idp_id: str, subject: str) -> str | None:
        request = {"idp_id": idp_id, "subject": subject}
        op = {"family": "idp", "op": "resolve_link", "request": request}
        try:
            payload = await self._send(self._process(), op, READ_S)
        except RuntimeError as error:
            if getattr(error, "code", "") == _NOT_FOUND:
                return None
            raise
        value = payload.get("value") if isinstance(payload, Mapping) else None
        found = value.get("principal_id") if isinstance(value, Mapping) else None
        return str(found) if found else None

    async def current(self, principal: str) -> PresentPerson:
        """The person with the rights they hold now, read by the host's own process."""
        from arbora.security.anonymous import client_scope

        async def value(family: str, op: str, **request: Any) -> Any:
            answer = await self._send(
                self._process(), {"family": family, "op": op, **request}, READ_S
            )
            return answer.get("value") if isinstance(answer, Mapping) else None

        async def reached() -> Any:
            async with asyncio.timeout(READ_S):
                client = await self._connect()
                with client_scope(client, dict(self._process())):
                    return await client.consensus.get_identity(principal)

        return present_person(
            principal,
            *await asyncio.gather(
                value("user", "get", request={"id": principal}),
                reached(),
                value("access", "list_roles"),
                value("access", "list_groups"),
            ),
        )

    async def cutoff(self, principal: str) -> Cutoff:
        return await self._cutoffs.read(principal)

    async def end_tokens(self, principal: str, to: Cutoff) -> None:
        await self._cutoffs.move(principal, to)

    async def signed_in_at(self, principal: str) -> int:
        op = {"family": "user", "op": "get", "request": {"id": principal}}
        payload = await self._send(self._process(), op, READ_S)
        value = payload.get("value") if isinstance(payload, Mapping) else None
        if not isinstance(value, Mapping) or value.get("principal_id") != principal:
            raise IdentityUnavailable("the answer names no person")
        return int(value.get("last_login_at_ms") or 0)

    async def record(
        self, principal: str, before: str, after: str, note: str = ""
    ) -> None:
        from arbora.security.anonymous import client_scope

        evidence = {
            "principal": principal,
            "before": _bounded(before),
            "after": _bounded(after),
        }
        if note:
            evidence["note"] = note
        text = json.dumps(evidence, sort_keys=True)
        async with asyncio.timeout(READ_S):
            client = await self._connect()
            with client_scope(client, dict(self._process())):
                request = secrets.token_hex(12)
                for status in ("reserved", "ok"):  # the chain takes no outcome alone
                    await client.admin.audit_append(
                        op=ROLES_EVENT,
                        surface="identity",
                        params_sha256=hashlib.sha256(text.encode()).hexdigest(),
                        status=status,
                        request_id=request,
                        audit_class="identity_chain",
                        evidence=evidence,
                    )


def _bounded(names: str) -> str:
    """``names`` as far as one evidence value holds, with the digest of the whole."""
    if len(names) <= _EVIDENCE_MAX:
        return names
    digest = hashlib.sha256(names.encode()).hexdigest()
    return f"{names[: _EVIDENCE_MAX - 80]}...sha256:{digest}"


def bind_people(
    config: RuntimeConfig,
    broker: Any,
    *,
    connect: Callable[[], Awaitable[Any]],
    graph: str,
    tenant: Callable[[], str],
    cutoffs: TokenCutoffs,
) -> None:
    """Give the doors of this host the directory that names people."""
    idp_id, issuer = provider_of(config)
    clients = sign_in_clients()
    people, services = person_token_seconds() // 60, service_token_seconds() // 60
    logger.info(
        "access tokens may live %d minutes for people, %d for services",
        people,
        services,
    )
    if not clients:
        logger.warning(
            "No client of the identity provider may set roles: people get the rights of "
            "a new person only. Set %s to the client that people sign in with.",
            SIGN_IN_CLIENTS,
        )
    directory = EngineDirectory(
        connect, graph, broker=broker, process=broker.process_claims, cutoffs=cutoffs
    )
    directory_people(config).bind(
        DirectoryPeople(
            directory,
            idp_id=idp_id,
            issuer=issuer,
            tenant=tenant,
            clients=clients,
            own_issuer=own_issuer(issuer),
        )
    )
