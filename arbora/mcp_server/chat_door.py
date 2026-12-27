"""What the host gives to the chats: a person, one operation, and the loop (R007.4).

The messages come in on the loop of the messaging thread. The runs, the engine and the
records live on the loop of the host. This module is the one place where a message goes from
one loop to the other, and where the person of a link gets the session of a request.

The session is made from the engine's directory, with the rights that the person holds at
this moment. No token of the person is stored or renewed.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Iterable,
    Iterator,
    Mapping,
)
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

from arbora.core.settings import RuntimeConfig
from arbora.identity.ports import web_page_origin
from arbora.messaging.chat_links import ChatLink, ChatLinks
from arbora.messaging.chat_runs import ChatRefused, ChatRuns, PersonGone
from arbora.messaging.chat_turns import ChatTurn, ChatTurns, Origin
from arbora.messaging.models import MediaAttachment, SendOutcome
from arbora.security.people import CHAT_SIGN_IN
from arbora.work_items import session_request_context

__all__ = ["ChatHost", "HostDoor", "chat_host"]

logger = logging.getLogger(__name__)

#: How long the session of one request of a chat counts.
_REQUEST_S = 300
_UNAVAILABLE = "IDENTITY_UNAVAILABLE"


class HostDoor:
    """The operations of arbora for the person of a chat."""

    def __init__(
        self,
        services: Any,
        config: RuntimeConfig,
        process_session: Callable[[], Any],
        *,
        people: Any,
        fetch: Callable[[str, MediaAttachment, int], Awaitable[bytes]],
    ) -> None:
        self._services, self._config = services, config
        self._process_session, self._people = process_session, people
        self._fetch = fetch
        self.signed_in = config.arbora_auth_mode != "none"
        self.page_origin = web_page_origin(config)

    # -- the person -----------------------------------------------------------------
    async def _standing(self, link: ChatLink) -> Any:
        """The person now, unless all their sessions were ended after they linked."""
        since = link.linked_at_ms // 1000
        try:
            person = await self._people.standing_since(link.principal, since)
        except PermissionError as refused:
            code = str(getattr(refused, "code", ""))
            if code == _UNAVAILABLE:
                raise ChatRefused(code, {}, again=True) from None
            raise PersonGone(code) from None
        if person is None:
            raise PersonGone("SIGN_IN_NOT_SET_UP")
        return person

    async def person(self, link: ChatLink | None) -> Any:
        """The session of one request of this person, or of the local person."""
        from arbora.security import anonymous

        if link is None:
            return anonymous.session()
        from arbora.security.actor_context import ActorContext, ActorType, SessionUse
        from arbora.security.person_reading import PresentRights
        from arbora.security.token_rights import role_names

        person = await self._standing(link)
        rights = (*role_names(person.roles), *person.scopes)

        async def now() -> Iterable[str]:
            return await self._people.rights(link.principal)

        host = self._process_session()
        actor = ActorContext(
            actor_id=link.principal,
            person_id=link.principal,
            person_label=person.username,
            person_sign_in=f"{CHAT_SIGN_IN}{link.link_id}",
            actor_type=ActorType.HUMAN,
            roles=rights,
            groups=tuple(person.groups),
            tenant_id=str(host.tenant),
            authenticated=True,
            credential_expires_at=int(time.time()) + _REQUEST_S,
            present_rights=PresentRights(rights, now),
            used_by=SessionUse.REQUEST,
        )
        return replace(host, actor=actor, scopes=frozenset(person.scopes))

    # -- one operation ----------------------------------------------------------------
    async def call(
        self, session: Any, op: str, params: Mapping[str, Any], key: str = ""
    ) -> Mapping[str, Any]:
        from arbora.api.errors import to_envelope
        from arbora.api.invoke.pipeline import invoke
        from arbora.api.invoke.steps import CHAT
        from arbora.api.mcp.caller import caller_from_session
        from arbora.api.registry import Surface
        from arbora.security.operation_result import OpError

        request_id = _request_id()
        caller = replace(
            caller_from_session(
                session, credential_kind="session", request_id=request_id
            ),
            # A person wrote this message, in a chat that belongs to them.
            own_request=True,
            admission=CHAT,
        )
        with _as(session):
            outcome = await invoke(
                op,
                dict(params),
                caller,
                Surface.HTTP,
                services=self._services,
                idempotency_key=key or None,
            )
        if isinstance(outcome, OpError):
            digest = self._services.registry.digest
            _status, envelope = to_envelope(
                outcome, op=op, request_id=request_id, registry_digest=digest
            )
            error = envelope["error"]
            raise ChatRefused(
                error["code"], error["details"], again=_works_later(error)
            )
        value = outcome.value
        inside = value.get("value") if isinstance(value, Mapping) else None
        return inside if isinstance(inside, Mapping) else value

    # -- files ------------------------------------------------------------------------
    async def read_files(self, session: Any, turn: ChatTurn, text: str) -> str:
        from arbora.messaging.host_ports import host_ports
        from arbora.messaging.media import normalize_files
        from arbora.modality.models import ModalityRefused

        if not turn.files or turn.origin is None:
            return text
        platform = turn.origin.platform

        async def fetch(file: MediaAttachment, limit: int) -> bytes:
            return await self._fetch(platform, file, limit)

        files = [MediaAttachment.model_validate(one) for one in turn.files]
        normalizer = host_ports().prompt_normalizer
        try:
            with _as(session):
                return await normalize_files(
                    files, normalizer, text, source=turn.key, fetch=fetch
                )
        except ModalityRefused as refused:
            reason = {"reason": refused.user_message()}
            raise ChatRefused(refused.code, reason, again=False) from None

    # -- the rest ---------------------------------------------------------------------
    @asynccontextmanager
    async def linked(self, link: ChatLink) -> AsyncIterator[None]:
        """The link stands in the audit with its person before it is made."""
        from arbora.api.invoke.audit import recorded_effect
        from arbora.api.mcp.caller import caller_from_session

        session = await self.person(link)
        caller = caller_from_session(
            session, credential_kind="session", request_id=_request_id()
        )
        context = SimpleNamespace(
            operation_services=self._services, caller=caller, surface="chat"
        )
        about = {"platform": link.platform, "link": link.link_id}
        with _as(session):
            async with recorded_effect(context, "messaging.links.made", {}, about):
                yield

    async def bypass(self, session: Any, text: str) -> str | None:
        from arbora.messaging.bypass_words import bypass_reply
        from arbora.messaging.host_ports import host_ports

        person = session.actor.person_id if self.signed_in else ""
        return await bypass_reply(person, text, host_ports().bypass)

    async def status(self) -> str:
        from arbora.messaging.service import MessagingService

        connected = MessagingService.instance().status()["connected"]
        return f"Connected: {', '.join(connected) or 'nothing'}"


def _request_id() -> str:
    return f"chat-{uuid.uuid4().hex}"


def _works_later(error: Mapping[str, Any]) -> bool:
    """Whether the same request with the same key can still get another answer."""
    return error["retryable"] is True or error["code"] == "INDETERMINATE"


@contextmanager
def _as(session: Any) -> Iterator[None]:
    from arbora.security.actor_context import use_actor
    from arbora.security.session import use_session

    with use_actor(session.actor), use_session(session):
        yield


class ChatHost:
    """The chats of this process: called from the messaging thread, working on the host's.

    It is a service of :class:`~arbora.mcp_server.background.BackgroundHost`, whose loop
    holds the runs that people start in a chat.
    """

    def __init__(
        self,
        services: Any,
        config: RuntimeConfig,
        engine_of: Callable[[], Any],
        process_session: Callable[[], Any],
        *,
        people: Any,
        burst_s: float,
    ) -> None:
        self._process_session = process_session
        self._loop: asyncio.AbstractEventLoop | None = None
        self._channels: asyncio.AbstractEventLoop | None = None
        self._send_text: Callable[[Origin, str], Awaitable[SendOutcome]] | None = None
        door = HostDoor(
            services, config, process_session, people=people, fetch=self._fetch
        )
        self.signed_in = door.signed_in
        self.links = ChatLinks(engine_of)
        self.runs = ChatRuns(
            ChatTurns(engine_of), self.links, door, self._send, burst_s=burst_s
        )

    async def run(self, should_stop: Callable[[], bool]) -> None:
        """Hold the loop on which the chats are worked on."""
        self._loop = asyncio.get_running_loop()
        try:
            while not should_stop():
                await asyncio.sleep(1.0)
        finally:
            self._loop = None

    @contextmanager
    def as_process(self) -> Iterator[None]:
        """Links and messages are arbora's own records, whoever asks about them."""
        with _as(self._process_session()):
            yield

    # -- to the channels ----------------------------------------------------------------
    async def _send(self, origin: Origin, text: str) -> SendOutcome:
        """Hand one text to the channel, on the loop that holds its connection."""
        if self._channels is None or self._send_text is None:
            return SendOutcome.REFUSED
        with self.as_process():
            sent = self._send_text(origin, text)
            return await _on(self._channels, sent)

    async def _fetch(self, platform: str, file: MediaAttachment, limit: int) -> bytes:
        from arbora.messaging.service import MessagingService
        from arbora.modality.models import ModalityRefused

        async def read() -> bytes:
            backend = await MessagingService.instance().get_backend(platform)
            if backend is None:
                raise ModalityRefused(
                    "MEDIA_UNREADABLE", "the channel is not connected"
                )
            return await backend.fetch_attachment(file, limit)

        if self._channels is None:
            raise ModalityRefused("MEDIA_UNREADABLE", "the channel is not connected")
        return cast(bytes, await _on(self._channels, read()))

    # -- from the channels --------------------------------------------------------------
    async def _here(self, work: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
        """Do ``work`` on the loop of the host and wait for it on this one."""
        if self._loop is None:
            raise RuntimeError("the host does not serve yet")
        with self.as_process():
            return await _on(self._loop, work())

    async def serve(
        self, platform: str, send: Callable[[Origin, str], Awaitable[SendOutcome]]
    ) -> None:
        self._channels, self._send_text = asyncio.get_running_loop(), send
        await self._here(lambda: self.runs.serve(platform))

    async def leave(self, platform: str) -> None:
        if self._loop is not None:
            await self._here(lambda: self.runs.leave(platform))

    async def take(self, turn: ChatTurn, name: str) -> bool:
        return bool(await self._here(lambda: self.runs.take(turn, name)))


async def _on(loop: asyncio.AbstractEventLoop, work: Any) -> Any:
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(work, loop))


def chat_host(
    services: Any,
    config: RuntimeConfig,
    engine_of: Callable[[], Any],
    process_session: Callable[[], Any],
) -> ChatHost:
    """The chats of a served host, bound where the directory and the channels find them."""
    from arbora.core.environment import read_env
    from arbora.messaging.host_ports import bind_host_ports
    from arbora.security.people import directory_people

    people = directory_people(config)
    chats = ChatHost(
        services,
        config,
        engine_of,
        process_session,
        people=people,
        burst_s=float(read_env("MESSAGING_BURST_WINDOW_S")),
    )

    async def stands(link_id: str) -> bool:
        with chats.as_process():
            return await chats.links.stands(link_id)

    people.chat_stands = stands
    bind_host_ports(chats=chats, work_context=session_request_context)
    if chats.signed_in and str(read_env("MESSAGING_ALLOWED_SENDERS")).strip():
        logger.warning(
            "MESSAGING_ALLOWED_SENDERS has no effect here: people sign in, so each of "
            "them links their own chat account in the settings"
        )
    return chats
