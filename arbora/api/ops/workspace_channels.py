"""Channel admission for the workspace endpoint (ARBORA-OPS-R946.2).

``workspace.channel.open`` is the only admission. It opens the host channel through the
relay port, parks it behind a one-use ticket bound to the principal, the workspace and the
kind, and returns the ``ChannelOpen`` record. The WebSocket upgrade redeems the ticket (the
subprotocol ``arbora.channel.<channel_id>``) and relays frames.

The ticket is the explicit state machine ``channel-ticket``: states ``Issued``, ``Active``,
``Expired`` and ``Closed``; events ``Redeem``, ``Expire``, ``Close`` and ``Revoke``; one
transition function; the state is a field of the ticket record. A used, expired or
mismatched ticket refuses ``CHANNEL_STATE_ILLEGAL`` (a code of the shared refusal registry
``SCION-CONNECTOR-CONTROL-R025.10``), with one answer for all three.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from arbora.api.invoke.pipeline import OperationRefused

logger = logging.getLogger(__name__)

TICKET_TTL_S = 30.0
PER_PRINCIPAL_CAP = 32
QUEUE_FRAMES = 256
REVOCATION_POLL_S = 1.0
SUBPROTOCOL_PREFIX = "arbora.channel."

#: The scope each kind needs to open (ARBORA-OPS-R946.2, exec kinds in R946.3).
KIND_SCOPES: Mapping[str, str] = MappingProxyType(
    {
        "watch": "workspace:read",
        "presence": "workspace:read",
        "collab": "workspace:write",
        "terminal": "workspace:exec",
        "lsp": "workspace:exec",
        "dap": "workspace:exec",
        "task": "workspace:exec",
    }
)
EXEC_KINDS = frozenset(k for k, s in KIND_SCOPES.items() if s == "workspace:exec")


class TicketState(StrEnum):
    ISSUED = "Issued"
    ACTIVE = "Active"
    EXPIRED = "Expired"
    CLOSED = "Closed"


class TicketEvent(StrEnum):
    REDEEM = "Redeem"
    EXPIRE = "Expire"
    CLOSE = "Close"
    REVOKE = "Revoke"


_S, _E = TicketState, TicketEvent
TICKET_EDGES: Mapping[tuple[TicketState, TicketEvent], TicketState] = MappingProxyType(
    {
        (_S.ISSUED, _E.REDEEM): _S.ACTIVE,
        (_S.ISSUED, _E.EXPIRE): _S.EXPIRED,
        (_S.ISSUED, _E.CLOSE): _S.CLOSED,
        (_S.ISSUED, _E.REVOKE): _S.CLOSED,
        (_S.ACTIVE, _E.CLOSE): _S.CLOSED,
        (_S.ACTIVE, _E.REVOKE): _S.CLOSED,
    }
)


@dataclass(frozen=True, slots=True)
class Ticket:
    """One admitted channel. The state is data; only :func:`ticket_transition` changes it."""

    channel_id: str
    principal: str
    tenant: str
    workspace_id: str
    kind: str
    session_id: str
    expires_at: float
    state: TicketState = TicketState.ISSUED


def ticket_transition(
    ticket: Ticket,
    event: TicketEvent,
    *,
    principal: str = "",
    workspace_id: str = "",
    kind: str = "",
    now: float = 0.0,
) -> Ticket:
    """The ticket in its next state, or ``CHANNEL_STATE_ILLEGAL``.

    ``Redeem`` is guarded: the presenter, workspace and kind must equal the bound ones and
    the ticket must be unexpired. A failed guard and an illegal edge refuse the same way.
    """
    try:
        target = TICKET_EDGES[(TicketState(ticket.state), TicketEvent(event))]
    except KeyError:
        raise OperationRefused("CHANNEL_STATE_ILLEGAL") from None
    if event is TicketEvent.REDEEM and not (
        principal == ticket.principal
        and workspace_id == ticket.workspace_id
        and kind == ticket.kind
        and now < ticket.expires_at
    ):
        raise OperationRefused("CHANNEL_STATE_ILLEGAL")
    return replace(ticket, state=target)


class RelayFrame(Protocol):
    seq: int
    payload: Any
    heartbeat: bool


class RelayChannel(Protocol):
    """One open host channel as the relay sees it (the SDK ``ChannelClient`` shape)."""

    session_id: str
    last_received: int

    async def send(self, payload: Any) -> int: ...

    async def receive(self) -> RelayFrame: ...

    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class RelayOpened:
    channel: RelayChannel
    required_scope: str
    secret_bearing: bool
    max_message_bytes: int
    replay_bytes: int
    resume_window_ms: int


class ChannelRelay(Protocol):
    """The port to the host's channel runtime (``SCION-CONNECTOR-CONTROL-R962.3``)."""

    async def open(
        self,
        *,
        kind: str,
        principal: str,
        tenant: str,
        params: Mapping[str, Any],
        resume: tuple[str, int] | None,
    ) -> RelayOpened: ...


class _SdkChannel:
    """An SDK ``ChannelClient`` whose refusals are operation refusals."""

    def __init__(self, client: Any, refusal: type[Exception]) -> None:
        self._client, self._refusal = client, refusal
        self.session_id = client.session_id

    @property
    def last_received(self) -> int:
        return int(self._client.last_received)

    def _refused(self, refusal: Any) -> OperationRefused:
        return OperationRefused(str(refusal.reason))

    async def send(self, payload: Any) -> int:
        try:
            return int(await self._client.send(payload))
        except self._refusal as refusal:
            raise self._refused(refusal) from None

    async def receive(self) -> RelayFrame:
        try:
            frame: RelayFrame = await self._client.receive()
            return frame
        except self._refusal as refusal:
            raise self._refused(refusal) from None

    async def close(self) -> None:
        await self._client.close()


class SdkChannelRelay:
    """The relay over the SDK channel client adapter and one connector transport."""

    def __init__(self, transport: Any) -> None:
        self._transport = transport

    async def open(
        self,
        *,
        kind: str,
        principal: str,
        tenant: str,
        params: Mapping[str, Any],
        resume: tuple[str, int] | None,
    ) -> RelayOpened:
        from scion_sdk.channel.client import ChannelCallContext, open_channel
        from scion_sdk.channel.session import ChannelRefusal

        context = ChannelCallContext(principal=principal, tenant=tenant)
        try:
            client = await open_channel(self._transport, kind, context, dict(params))
            if resume is not None:
                await client.resume(resume[0], resume[1])
        except ChannelRefusal as refusal:
            raise OperationRefused(str(refusal.reason)) from None
        spec = client.spec
        return RelayOpened(
            channel=_SdkChannel(client, ChannelRefusal),
            required_scope=spec.required_scope,
            secret_bearing=spec.secret_bearing,
            max_message_bytes=spec.max_message_bytes,
            replay_bytes=spec.replay_bytes,
            resume_window_ms=spec.idle_timeout_s * 1000,
        )


@dataclass(slots=True)
class _Parked:
    ticket: Ticket
    opened: RelayOpened
    on_close: Callable[[], Awaitable[None]] | None = None


async def caller_revocation(ticket: Ticket) -> str | None:
    """The reason the principal was revoked (``ARBORA-IDENTITY-R008.2``), or ``None``."""
    from arbora.security.actor_context import ActorContext
    from arbora.security.run_authority import CALLER_REVOCATIONS

    actor = ActorContext(
        actor_id=ticket.principal, tenant_id=ticket.tenant, authenticated=True
    )
    return await CALLER_REVOCATIONS(actor)


def id_hash(channel_id: str) -> str:
    """The 4-byte hash prefix a log or trace line may carry of a ``channel_id``."""
    return hashlib.sha256(channel_id.encode()).hexdigest()[:8]


class ChannelBroker:
    """The per-principal count and the one-use tickets; one lock guards both."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        ttl_s: float = TICKET_TTL_S,
        cap: int = PER_PRINCIPAL_CAP,
        revocation: Callable[[Ticket], Awaitable[str | None]] = caller_revocation,
    ) -> None:
        self._clock, self._ttl, self._cap = clock, ttl_s, cap
        self._revocation = revocation
        self._parked: dict[str, _Parked] = {}
        self._reserved: dict[str, int] = {}
        self._lock = asyncio.Lock()

    async def revocation(self, ticket: Ticket) -> str | None:
        """The reason this ticket's principal was revoked, or ``None`` (R946.2, 5 s)."""
        return await self._revocation(ticket)

    def count(self, principal: str) -> int:
        return self._reserved.get(principal, 0)

    async def reserve(self, principal: str) -> None:
        """Take one of the principal's channel slots, or ``CHANNEL_LIMIT``."""
        async with self._lock:
            if self._reserved.get(principal, 0) >= self._cap:
                raise OperationRefused("CHANNEL_LIMIT", {"limit": self._cap})
            self._reserved[principal] = self._reserved.get(principal, 0) + 1

    async def release(self, principal: str) -> None:
        async with self._lock:
            left = self._reserved.get(principal, 0) - 1
            if left > 0:
                self._reserved[principal] = left
            else:
                self._reserved.pop(principal, None)

    async def issue(
        self,
        *,
        principal: str,
        tenant: str,
        workspace_id: str,
        kind: str,
        opened: RelayOpened,
        on_close: Callable[[], Awaitable[None]] | None = None,
    ) -> Ticket:
        """Park an opened channel behind a fresh ticket (the slot is already reserved)."""
        ticket = Ticket(
            channel_id=secrets.token_urlsafe(32),
            principal=principal,
            tenant=tenant,
            workspace_id=workspace_id,
            kind=kind,
            session_id=opened.channel.session_id,
            expires_at=self._clock() + self._ttl,
        )
        async with self._lock:
            self._parked[ticket.channel_id] = _Parked(ticket, opened, on_close)
        return ticket

    async def redeem(
        self,
        channel_id: str,
        *,
        workspace_id: str,
        kind: str,
        principal: str | None = None,
    ) -> tuple[Ticket, RelayOpened]:
        """Redeem a ticket once. An upgrade carries no credential, so it names no principal: the
        ticket holds the principal it was issued to. A caller that knows one passes it."""
        lapsed: _Parked | None = None
        async with self._lock:
            parked = self._parked.get(channel_id)
            if parked is None:
                raise OperationRefused("CHANNEL_STATE_ILLEGAL")
            now = self._clock()
            if (
                parked.ticket.state is TicketState.ISSUED
                and now >= parked.ticket.expires_at
            ):
                parked.ticket = ticket_transition(parked.ticket, TicketEvent.EXPIRE)
                self._parked.pop(channel_id, None)
                lapsed = parked
            else:
                parked.ticket = ticket_transition(
                    parked.ticket,
                    TicketEvent.REDEEM,
                    principal=parked.ticket.principal
                    if principal is None
                    else principal,
                    workspace_id=workspace_id,
                    kind=kind,
                    now=now,
                )
                return parked.ticket, parked.opened
        await lapsed.opened.channel.close()
        await self.release(lapsed.ticket.principal)
        raise OperationRefused("CHANNEL_STATE_ILLEGAL")

    async def close(
        self, channel_id: str, event: TicketEvent = TicketEvent.CLOSE
    ) -> None:
        """Move the ticket to ``Closed``, close its host channel and free the slot."""
        async with self._lock:
            parked = self._parked.get(channel_id)
            if parked is None or parked.ticket.state in (
                TicketState.CLOSED,
                TicketState.EXPIRED,
            ):
                return
            parked.ticket = ticket_transition(parked.ticket, event)
            self._parked.pop(channel_id, None)
        await parked.opened.channel.close()
        try:
            if parked.on_close is not None:
                await parked.on_close()
        except (OperationRefused, RuntimeError, ValueError, OSError):
            # a failed receipt pull never keeps a channel open
            logger.warning("channel close receipts failed id=%s", id_hash(channel_id))
        finally:
            await self.release(parked.ticket.principal)

    async def sweep(self) -> int:
        """Close every unredeemed ticket past its 30 s. Returns how many closed."""
        now = self._clock()
        async with self._lock:
            lapsed = [
                p
                for p in self._parked.values()
                if p.ticket.state is TicketState.ISSUED and now >= p.ticket.expires_at
            ]
            for parked in lapsed:
                parked.ticket = ticket_transition(parked.ticket, TicketEvent.EXPIRE)
                self._parked.pop(parked.ticket.channel_id, None)
        for parked in lapsed:
            await parked.opened.channel.close()
            await self.release(parked.ticket.principal)
        return len(lapsed)


_DEFAULT = ChannelBroker()


def default_broker() -> ChannelBroker:
    """The process broker; ``services['workspace_channels']`` replaces it in a test."""
    return _DEFAULT
