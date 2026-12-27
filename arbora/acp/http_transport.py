"""Experimental connection-local HTTP/SSE carrier for the ACP SDK codec.

This is not standardized ACP Streamable HTTP and provides no event replay.
The shared gateway must install its existing identity middleware. Only a
trusted application factory can compose the Meristem-backed agent.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import time
from collections import OrderedDict
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.core.settings import RuntimeConfig
from arbora.security.anonymous import admitted_actor
from arbora.security.session import GraphSession, ScopeError, resolve_session

from .carrier_end import last_message, over, person_standing, watched, why_ended
from .limits import AcpLimits
from .session_policy import PrincipalContext

if TYPE_CHECKING:
    from .adapter import HostedACPAgent

logger = logging.getLogger(__name__)


#: How many request ids a connection remembers to refuse one that comes twice.
_REMEMBERED_IDS = 65536
_ID_CHARS = 256


class _CarrierRefusal(ValueError):
    """A closed, public-safe transport refusal; a limit names its setting."""

    def __init__(self, reason: str, status: int = 400, *, limit: str = "") -> None:
        super().__init__(reason)
        self.status = status
        self.limit = limit

    @property
    def body(self) -> dict[str, str]:
        """What the client reads: the reason, and the setting of a limit."""
        said = {"setting": AcpLimits.setting(self.limit)} if self.limit else {}
        return {"error": str(self), **said}


def _require_counts(*values: int) -> None:
    if any(type(value) is not int or value < 1 for value in values):
        raise ValueError("ACP HTTP count limits must be positive integers")


def _require_times(*values: float) -> None:
    if not all(math.isfinite(value) and value > 0 for value in values):
        raise ValueError("ACP HTTP time limits must be above zero")


@dataclass(frozen=True)
class AcpHttpLimits:
    """Received limits for a transient connection, never durable replay state."""

    connections: int = 8
    person_connections: int = 8
    frame_bytes: int = 65536
    queued_frames: int = 32
    queued_bytes: int = 1048576
    messages: int = 128
    body_seconds: float = 60
    idle_seconds: float = 60
    lifetime_seconds: float = 600

    def __post_init__(self) -> None:
        _require_counts(
            self.connections,
            self.person_connections,
            self.frame_bytes,
            self.queued_frames,
            self.messages,
        )
        _require_times(self.body_seconds, self.idle_seconds, self.lifetime_seconds)
        if self.queued_bytes < self.frame_bytes:
            raise ValueError("ACP_QUEUED_BYTES must hold one frame of ACP_FRAME_BYTES")

    @classmethod
    def from_config(cls) -> AcpHttpLimits:
        """The settings of coding sessions, as this carrier needs them."""
        limits = AcpLimits.from_config()
        return cls(
            connections=limits.connections,
            person_connections=limits.person_connections,
            frame_bytes=limits.frame_bytes,
            queued_frames=limits.queued_frames,
            queued_bytes=limits.queued_bytes,
            messages=limits.messages,
            body_seconds=limits.timeout_seconds,
            idle_seconds=limits.session_idle_seconds,
            lifetime_seconds=limits.session_seconds,
        )


class _OutputTransport(asyncio.Transport):
    """A real StreamWriter transport backed by a bounded SSE output queue."""

    def __init__(self, connection: _Connection) -> None:
        super().__init__()
        self.connection = connection
        self.closed = False
        self.protocol: asyncio.StreamReaderProtocol | None = None

    def write(self, data: bytes | bytearray | memoryview) -> None:
        data = bytes(data)
        connection = self.connection
        if self.closed:
            raise ConnectionError("ACP connection closed")
        if len(data) > connection.limits.frame_bytes:
            raise self._over("frame_bytes", "frame limit")
        if connection.sent >= connection.limits.messages:
            raise self._over("messages", "outbound message limit")
        connection.sent += 1
        message = json.loads(data)
        if "method" in message and "id" in message:
            connection.pending.add(message["id"])
        try:
            connection.queue(data)
        except asyncio.QueueFull:
            raise self._over("queued_bytes", "output queue limit") from None

    def _over(self, limit: str, words: str) -> ConnectionError:
        """End the connection, whose client reads which limit it was."""
        self.connection.ended = over(limit)
        self.close()
        return ConnectionError(f"ACP {words}")

    def is_closing(self) -> bool:
        return self.closed

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.connection.reader.feed_eof()
        if self.protocol is not None:
            self.protocol.connection_lost(None)
        if self.connection.output.full():
            self.connection.output.get_nowait()
        self.connection.output.put_nowait(None)

    def abort(self) -> None:
        self.close()


class _Connection:
    def __init__(
        self,
        agent: HostedACPAgent,
        principal: PrincipalContext,
        authority: list[GraphSession],
        limits: AcpHttpLimits,
        connections: dict[str, _Connection],
        config: RuntimeConfig,
    ) -> None:
        self.id = uuid4().hex
        self.config = config
        self.agent, self.principal, self.limits = agent, principal, limits
        self.authority_ref = authority
        self.connections = connections
        self.reader = asyncio.StreamReader(limit=limits.frame_bytes)
        self.output: asyncio.Queue[bytes | None] = asyncio.Queue(limits.queued_frames)
        self.transport = _OutputTransport(self)
        protocol = asyncio.StreamReaderProtocol(asyncio.StreamReader())
        self.transport.protocol = protocol
        protocol.connection_made(self.transport)
        self.writer = asyncio.StreamWriter(
            self.transport, protocol, None, asyncio.get_running_loop()
        )
        self.pending: set[str | int] = set()
        self.seen: OrderedDict[str | int, None] = OrderedDict()
        self.queued = 0
        self.count = 0
        self.sent = 0
        self.subscribed = False
        #: Why arbora ended the connection; ``None`` when its client did.
        self.ended: dict[str, str] | None = None
        #: The connection ends its agent now, which nothing may break off.
        self.ending = False
        self.standing = person_standing(config, self.authority)
        self.authorization_profile = _authorization_profile(self.authority, config)
        self.task = asyncio.create_task(self._serve())

    @property
    def authority(self) -> GraphSession:
        return self.authority_ref[0]

    def queue(self, frame: bytes) -> None:
        """Hold a frame until the client reads it; a client that does not read ends."""
        if self.queued + len(frame) > self.limits.queued_bytes:
            raise asyncio.QueueFull
        self.output.put_nowait(frame)
        self.queued += len(frame)

    def remember(self, identifier: str | int) -> None:
        """Refuse a request that comes a second time."""
        if isinstance(identifier, str) and len(identifier) > _ID_CHARS:
            raise _CarrierRefusal("invalid_id")
        if identifier in self.seen:
            raise _CarrierRefusal("duplicate_request")
        self.seen[identifier] = None
        if len(self.seen) > _REMEMBERED_IDS:
            self.seen.popitem(last=False)

    def _time_left(self) -> float:
        self.authority.ensure_authority_current()
        return _lifetime(self.authority, self.limits)

    def _ends(self, end: BaseException, *, lifetime_over: bool = False) -> None:
        self.ended = self.ended or why_ended(end, lifetime_over=lifetime_over)
        self.transport.close()

    async def _serve(self) -> None:
        import acp

        tasks: list[asyncio.Task[Any]] = []
        lifetime = asyncio.timeout(self.limits.lifetime_seconds)
        try:
            async with lifetime:
                tasks = [
                    asyncio.create_task(
                        acp.run_agent(
                            self.agent,
                            use_unstable_protocol=True,  # Pinned session/close only.
                            input_stream=self.writer,
                            output_stream=self.reader,
                            receive_timeout=self.limits.idle_seconds,
                        )
                    ),
                    asyncio.create_task(watched(self._time_left, self.standing)),
                ]
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    await task
        except (
            ConnectionError,
            PermissionError,
            TimeoutError,
            acp.RequestError,
        ) as end:
            self._ends(end, lifetime_over=lifetime.expired())
        finally:
            self.ending = True
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await self.agent.aclose()
            finally:
                self.transport.close()
                self.connections.pop(self.id, None)

    async def close(self) -> None:
        """End the connection; an end that has begun runs to its last step."""
        self.transport.close()
        if not self.ending:
            self.task.cancel()
        await asyncio.wait({self.task})

    def accept(self, body: bytes) -> None:
        if self.transport.closed:
            raise _CarrierRefusal("connection_closed")
        if self.count >= self.limits.messages:
            raise _CarrierRefusal("message_limit", limit="messages")
        message = _decode_frame(body)
        self._correlate(message)
        self.count += 1
        self.reader.feed_data(body + b"\n")

    def _correlate(self, message: dict[str, Any]) -> None:
        identifier = message.get("id")
        if "method" in message:
            if "id" in message:
                assert isinstance(identifier, (str, int))
                self.remember(identifier)
        else:
            if identifier not in self.pending or ("result" in message) == (
                "error" in message
            ):
                raise _CarrierRefusal("unexpected_response")
            self.pending.remove(identifier)

    async def _frames(self) -> AsyncGenerator[bytes]:
        """What waits for the client, until the connection or its sign-in ends."""
        while (frame := await self.output.get()) is not None:
            self.queued -= len(frame)
            try:
                self.authority.ensure_authority_current()
            except PermissionError as end:
                self._ends(end)
                return
            yield b"event: message\ndata: " + frame.rstrip(b"\n") + b"\n\n"

    async def _told(self) -> AsyncGenerator[bytes]:
        """Every frame, and at last why arbora ended the connection."""
        async for frame in self._frames():
            yield frame
        if self.ended is not None:
            yield last_message(self.ended)

    async def events(self):
        try:
            yield b": connected\n\n"
            async for frame in self._told():
                yield frame
        finally:
            with anyio.CancelScope(shield=True):
                await self.close()


def _is_known(actor: Any) -> bool:
    """A verified person, or the person at a local arbora without sign-in."""
    return bool(actor.authenticated) or admitted_actor(actor)


def _authority(request: Request) -> GraphSession:
    if request.query_params or request.headers.get("last-event-id") is not None:
        raise _CarrierRefusal("query_and_replay_not_supported")
    session = resolve_session(required_scope=OWN_WORK_SCOPE)
    if not _is_known(session.actor):
        raise PermissionError("verified identity required")
    return session


async def _body(request: Request, limit: int, timeout: float) -> bytes:
    body = bytearray()
    async with asyncio.timeout(timeout):
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                raise _CarrierRefusal("frame_limit", limit="frame_bytes")
            body.extend(chunk)
    return bytes(body)


def _hosted_agent_type() -> type[Any]:
    try:
        from .adapter import HostedACPAgent
    except ModuleNotFoundError as exc:
        if exc.name not in {
            "acp",
            "pydantic_ai_harness",
            "pydantic_ai_harness.experimental.acp",
        }:
            raise
        raise _CarrierRefusal("chat_adapter_unavailable", 503) from None
    return HostedACPAgent


def _decode_frame(body: bytes) -> dict[str, Any]:
    if b"\n" in body or b"\r" in body:
        raise _CarrierRefusal("single_frame_required")
    try:
        message = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise _CarrierRefusal("invalid_frame") from None
    return _validate_frame(message)


def _validate_frame(message: Any) -> dict[str, Any]:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise _CarrierRefusal("invalid_frame")
    if "id" in message and type(message["id"]) not in (str, int):
        raise _CarrierRefusal("invalid_id")
    if "method" in message and (
        not isinstance(message["method"], str)
        or "result" in message
        or "error" in message
    ):
        raise _CarrierRefusal("invalid_frame")
    return message


def _lifetime(authority: GraphSession, limits: AcpHttpLimits) -> float:
    remaining = limits.lifetime_seconds
    actor = authority.actor
    expiry = (
        actor.credential_lease.expires_at
        if actor.credential_lease
        else actor.credential_expires_at
    )
    if expiry is not None:
        remaining = min(remaining, max(0.0, expiry - time.time()))
    if authority.continuity_expires_at is not None:
        remaining = min(
            remaining, max(0.0, authority.continuity_expires_at - time.monotonic())
        )
    return remaining


def _bound_principal(authority: GraphSession) -> PrincipalContext | None:
    try:
        authority.ensure_authority_current()
    except PermissionError:
        return None
    return PrincipalContext(
        authority.actor.actor_id, authority.tenant, authority.scopes
    )


def _authorization_profile(
    authority: GraphSession, config: RuntimeConfig
) -> tuple[Any, ...]:
    """Compare existing verified facts, not credential rotation or trace data."""
    from arbora.security.settings import security_settings

    actor, settings = authority.actor, security_settings(config)
    return (
        actor.actor_id,
        actor.actor_type,
        actor.tenant_id,
        actor.authenticated,
        actor.authority_mode,
        frozenset(actor.roles),
        frozenset(actor.groups),
        authority.tenant,
        authority.scopes,
        authority.graph,
        authority.policy_version,
        authority.audience,
        settings.auth_jwt_issuer,
        settings.auth_jwt_jwks_uri,
        settings.auth_jwt_audience,
        tuple(settings.auth_jwt_algorithms),
    )


class _Gateway:
    def __init__(self, app: Any, limits: AcpHttpLimits) -> None:
        self.app, self.limits = app, limits
        self.connections: dict[str, _Connection] = {}

    async def close(self) -> None:
        await asyncio.gather(
            *(connection.close() for connection in tuple(self.connections.values()))
        )

    def _require_room(self, principal: PrincipalContext) -> None:
        """Refuse one connection too many, of all people or of this one."""
        if len(self.connections) >= self.limits.connections:
            raise _CarrierRefusal("connection_limit", 429, limit="connections")
        own = sum(
            (held.principal.tenant, held.principal.principal_id)
            == (principal.tenant, principal.principal_id)
            for held in self.connections.values()
        )
        if own >= self.limits.person_connections:
            limit = "person_connections"
            raise _CarrierRefusal("person_connection_limit", 429, limit=limit)

    async def create(
        self, request: Request, authority: GraphSession, principal: PrincipalContext
    ) -> Response:
        factory = getattr(self.app.state, "acp_agent_factory", None)
        if factory is None:
            raise _CarrierRefusal("coding_door_not_composed", 503)
        if await _body(request, self.limits.frame_bytes, self.limits.body_seconds):
            raise _CarrierRefusal("empty_creation_body_required")
        authority.ensure_authority_current()
        self._require_room(principal)
        agent_type = _hosted_agent_type()
        authority_ref = [authority]
        config = request.app.state.host.config
        profile = _authorization_profile(authority, config)
        try:
            agent = factory(
                lambda: _bound_principal(authority_ref[0]),
                request=request,
                authority=authority,
            )
            if inspect.isawaitable(agent):
                agent = await agent
            authority.ensure_authority_current()
            if _authorization_profile(authority, config) != profile:
                raise PermissionError("Connection authorization profile changed")
        except Exception:  # injected factory/authority: refuse the carrier
            logger.warning("chat adapter construction failed", exc_info=True)
            raise _CarrierRefusal("chat_adapter_unavailable", 503) from None
        if not isinstance(agent, agent_type):
            raise _CarrierRefusal("chat_adapter_unavailable", 503)
        # Async host authentication may yield; capacity must be checked again.
        # No await between this check and the insertion.
        try:
            self._require_room(principal)
        except _CarrierRefusal:
            await agent.aclose()
            raise
        connection = _Connection(
            agent, principal, authority_ref, self.limits, self.connections, config
        )
        self.connections[connection.id] = connection
        return JSONResponse(
            {
                "connectionId": connection.id,
                "transport": "arbora-acp-http-sse-v1-experimental",
            },
            status_code=201,
        )

    def owned(self, identifier: str, principal: PrincipalContext) -> _Connection:
        connection = self.connections.get(identifier)
        if connection is None:
            raise _CarrierRefusal("unknown_connection", 404)
        if connection.principal != principal:
            raise _CarrierRefusal("principal_mismatch", 403)
        return connection

    async def exchange(self, request: Request, connection: _Connection) -> Response:
        if request.method == "DELETE":
            connection.agent.said_goodbye = True
            await connection.close()
            return Response(status_code=204)
        connection.authority.ensure_authority_current()
        if connection.transport.closed:
            raise _CarrierRefusal("connection_closed", 410)
        if request.method == "GET":
            if connection.subscribed:
                raise _CarrierRefusal("already_subscribed", 409)
            connection.subscribed = True
            return StreamingResponse(
                connection.events(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        if not connection.subscribed:
            raise _CarrierRefusal("event_stream_required", 409)
        body = await _body(request, self.limits.frame_bytes, self.limits.body_seconds)
        _authority(request).ensure_authority_current()
        connection.authority.ensure_authority_current()
        connection.accept(body)
        return Response(status_code=202)

    async def endpoint(self, request: Request) -> Response:
        try:
            authority = _authority(request)
            principal = PrincipalContext(
                authority.actor.actor_id, authority.tenant, authority.scopes
            )
            identifier = request.path_params.get("connection_id")
            if identifier is None:
                return await self.create(request, authority, principal)
            connection = self.owned(identifier, principal)
            connection.authority.ensure_authority_current()
            if (
                _authorization_profile(authority, connection.config)
                != connection.authorization_profile
            ):
                raise PermissionError("Connection authorization profile changed")
            await connection.agent.admit_transport_message(request, authority)
            if (
                _authorization_profile(authority, connection.config)
                != connection.authorization_profile
            ):
                raise PermissionError("Connection authorization profile changed")
            connection.authority.ensure_authority_current()
            authority.ensure_authority_current()
            connection.authority_ref[0] = authority
            return await self.exchange(request, connection)
        except TimeoutError:
            return JSONResponse({"error": "request_timeout"}, status_code=408)
        except ScopeError:
            return JSONResponse({"error": "scope_required"}, status_code=403)
        except PermissionError:
            return JSONResponse({"error": "authentication_required"}, status_code=401)
        except _CarrierRefusal as exc:
            return JSONResponse(exc.body, status_code=exc.status)


def register_acp_routes(
    app: Any, prefix: str = "/api/acp", *, limits: AcpHttpLimits | None = None
) -> None:
    """Register the experimental carrier with fail-closed host composition.

    ``acp_agent_factory(principal_provider, request=..., authority=...)`` returns
    HostedACPAgent, optionally awaited. Only the host authenticates the request.
    Every carrier request independently resolves and matches verified identity;
    same-identity verified bearer renewal refreshes the connection authority.
    A closed/expired connection cannot be resumed; absolute lifetime stays bounded.
    Existing application lifespan is preserved and closes all connections.
    ``app.state.acp_close_connections()`` also permits explicit host teardown.
    """
    gateway = _Gateway(app, limits or AcpHttpLimits.from_config())
    app.state.acp_close_connections = gateway.close
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: Any):
        async with previous_lifespan(application) as state:
            try:
                yield state
            finally:
                await gateway.close()

    app.router.lifespan_context = lifespan
    app.add_route(f"{prefix}/connections", gateway.endpoint, methods=["POST"])
    app.add_route(
        f"{prefix}/connections/{{connection_id}}",
        gateway.endpoint,
        methods=["GET", "POST", "DELETE"],
    )
