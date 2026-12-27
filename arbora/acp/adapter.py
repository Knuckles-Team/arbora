"""Bounded ACP wire projection; AU alone executes the admitted run."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping
from contextlib import aclosing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import acp
from acp import schema
from meristem.graph import RunRequest, hosted_run
from meristem.host_ports import ClientCapabilityRefused

from arbora.access.call_words import DeclaredOf
from arbora.core.call_secrets import with_call_secrets

from .carried_turn import CarriedTurn, carried
from .client_transport import ClientTransport
from .client_words import (
    CLIENT_TOOLS,
    declared,
    folder_kind,
    model_of,
    place_of,
    prompt_text,
    refusal_error,
    validate_session_options,
    wants_folder_only,
)
from .coding_session import (
    ClientCapability,
    CodingSessionAdmission,
    CodingSessionAdmitted,
    CodingSessionRequest,
    FolderKind,
    no_client_folders,
)
from .limits import AcpLimits
from .run_failure import limit_reached, run_failure
from .run_updates import RunUpdates, nothing_said
from .session_policy import (
    AcpRefusal,
    AcpSessionAdmission,
    AcpSessionPolicy,
    PrincipalContext,
)
from .stored_sessions import SessionRequests, session_capabilities
from .trace import AcpTraceRecord, emit_acp_record

logger = logging.getLogger(__name__)

RequestFactory = Callable[
    [PrincipalContext, str, str], RunRequest | Awaitable[RunRequest]
]


#: The events that a run ends with.
_RUN_ENDS = frozenset({"error", "graph_complete"})


@dataclass
class _Session:
    admission: CodingSessionAdmitted
    active: asyncio.Task[schema.PromptResponse] | None = None
    output_bytes: int = 0
    #: The limit that ended the turn, when one did.
    ended: acp.RequestError | None = None
    #: Whether its runs have the tools of the folder only.
    folder_only: bool = False
    #: Whether a file with secrets was read in it; it stays so until the session ends.
    read_secrets: bool = False
    #: Where the person works, as the client names it: a turn goes on for this place.
    place: str = ""
    turn: CarriedTurn | None = None
    #: The model that the person chose for the present turn.
    model: str = ""


class HostedACPAgent(SessionRequests):
    """Connection-local protocol state, never an agent loop or durable store.

    ``principal`` must resolve host-verified authority, not ACP payload fields.
    ``request_factory`` must return a host-admitted request including any history
    binding. It is deliberately absent by default, so no execution is implied.
    """

    def __init__(
        self,
        principal: Callable[[], PrincipalContext | None],
        *,
        policy: AcpSessionPolicy,
        trusted_roots: frozenset[str],
        request_factory: RequestFactory | None = None,
        hosted_turn: Callable[[str, str, RunUpdates], Awaitable[None]] | None = None,
        completed: Callable[[RunRequest, dict[str, Any]], Awaitable[None]]
        | None = None,
        closed: Callable[[str], Awaitable[None]] | None = None,
        transport_admission: Callable[[Any, Any], Awaitable[None]] | None = None,
        max_sessions: int = 16,
        max_prompt_bytes: int = 65536,
        max_output_bytes: int = 1_048_576,
        max_question_bytes: int = 4_128_768,
        max_answer_bytes: int = 1_048_576,
        client_folders: Callable[[], None] = no_client_folders,
        show_thinking: Callable[[], bool] = lambda: False,
    ) -> None:
        if any(
            type(value) is not int or value < 1
            for value in (
                max_sessions,
                max_prompt_bytes,
                max_output_bytes,
                max_question_bytes,
                max_answer_bytes,
            )
        ):
            raise ValueError("ACP limits must be positive integers")
        if hosted_turn is not None and (
            request_factory is not None or completed is not None
        ):
            raise ValueError("Choose one host execution authority")
        self._principal = principal
        self._factory = request_factory
        self._hosted_turn = hosted_turn
        self._completed = completed
        self._closed = closed
        self._transport_admission = transport_admission
        self._harness_available = (
            "stream_observer"
            in inspect.signature(hosted_run.iterate_client_run).parameters
        )
        self._policy = AcpSessionAdmission(policy)
        self._admission = CodingSessionAdmission(
            policy, trusted_roots=trusted_roots, client_folders=client_folders
        )
        self.max_answer_bytes = max_answer_bytes
        self._max_sessions = max_sessions
        self._max_prompt_bytes = max_prompt_bytes
        self._max_output_bytes = max_output_bytes
        self._max_question_bytes = max_question_bytes
        self._show_thinking = show_thinking
        self._sessions: dict[str, _Session] = {}
        #: The sessions that another window of the person took over from this one.
        self._taken: set[str] = set()
        self._client: acp.Client | None = None
        self._capabilities: frozenset[ClientCapability] = frozenset()
        self._initialized = False
        self._closing = False
        #: What the tools of the fleet declare; the host of the door sets it.
        self.declared: DeclaredOf = nothing_said
        #: The connection of a signed-in person, whose runs work on without it.
        self.connection: Any = None
        #: Whether the client itself ended the connection, and so its turns.
        self.said_goodbye = False

    @property
    def available(self) -> bool:
        """Whether a run can start behind this agent."""
        hosted = self._factory is not None and self._harness_available
        return self._hosted_turn is not None or hosted

    @property
    def client_tools(self) -> tuple[str, ...]:
        """The tools of a run that this client can serve (ARBORA-ACP-R001.10.2)."""
        return tuple(
            tool for tool, needed in CLIENT_TOOLS if needed <= self._capabilities
        )

    def in_client_folder(self, session_id: str) -> bool:
        """Whether the session works in a folder of the person (R001.11.1)."""
        session = self._session(session_id, touch=False)
        return session.admission.request.folder is FolderKind.CLIENT

    def folder_only(self, session_id: str) -> bool:
        """Whether the person wants the tools of the folder only in this session."""
        return self._session(session_id, touch=False).folder_only

    def model_of(self, session_id: str) -> str:
        """The model that the person chose for the present turn, if any."""
        return self._session(session_id, touch=False).model

    def label_of(self, session_id: str) -> str:
        """The folder of the session, as the machine of the person names it."""
        session = self._session(session_id, touch=False)
        return session.admission.request.workspace_root

    def signed_in(self, session_id: str) -> bool:
        """Whether the person of the session is behind this connection just now."""
        session = self._sessions.get(session_id)
        known = session and session.admission.snapshot.principal
        return known is not None and self._principal() == known

    def admission_of(self, session_id: str) -> CodingSessionAdmitted:
        """What the session was admitted with, also when its rights have ended."""
        return self._session(session_id, teardown=True).admission

    def turn_of(self, session_id: str) -> CarriedTurn | None:
        """The turn that works in the session."""
        session = self._sessions.get(session_id)
        return session.turn if session else None

    async def admit_transport_message(self, request: Any, authority: Any) -> None:
        """Trusted carrier hook; protocol bodies never establish HTTP identity."""
        if self._transport_admission is not None:
            await self._transport_admission(request, authority)

    def on_connect(self, conn: acp.Client) -> None:
        if self._client is not None or self._initialized or self._closing:
            raise RuntimeError("ACP adapter instances cannot be rebound")
        self._client = conn

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: schema.ClientCapabilities | None = None,
        client_info: schema.Implementation | None = None,
        **kwargs: Any,
    ) -> schema.InitializeResponse:
        del client_info  # Client display metadata conveys no authority or capability.
        if self._initialized:
            raise acp.RequestError.invalid_request({"reason": "already_initialized"})
        if self._principal() is None:
            raise acp.RequestError.auth_required()
        self._initialized = True
        self._capabilities = declared(client_capabilities)
        return schema.InitializeResponse(
            protocol_version=1,
            agent_info=schema.Implementation(name="arbora", version="experimental"),
            agent_capabilities=schema.AgentCapabilities(
                load_session=self.stored is not None,
                session_capabilities=session_capabilities(self.stored),
            ),
        )

    async def new_session(
        self,
        cwd: str,
        additional_directories: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        **kwargs: Any,
    ) -> schema.NewSessionResponse:
        self._require_ready()
        validate_session_options(cwd, additional_directories, mcp_servers)
        folder, session_id = folder_kind(kwargs.get("arbora")), uuid4().hex
        alone = wants_folder_only(kwargs.get("arbora"))
        self._open(session_id, cwd, folder)
        self._sessions[session_id].folder_only = alone
        self._place(session_id, place_of(kwargs.get("arbora")))
        if folder is FolderKind.CLIENT and self.stored is not None:
            await self.stored.hold(session_id)
        return schema.NewSessionResponse(session_id=session_id)

    def _require_ready(self) -> None:
        if not self._initialized or self._client is None or self._closing:
            raise acp.RequestError.invalid_request({"reason": "not_initialized"})

    def note_secrets(self, session_id: str) -> None:
        """A file with secrets was read in this session before it was opened here."""
        self._sessions[session_id].read_secrets = True

    def _place(self, session_id: str, place: str) -> None:
        """Only a run with rights of its own can work on after its connection."""
        if self.connection is not None:
            self._sessions[session_id].place = place

    async def reopen(
        self, session_id: str, folder: str, *, alone: bool, place: str = ""
    ) -> None:
        """Open a stored session here; what was allowed in it before is gone."""
        if session_id in self._sessions:
            raise acp.RequestError(-32001, "Session open", {"reason": "session_open"})
        self._open(session_id, folder, FolderKind.CLIENT)
        self._sessions[session_id].folder_only = alone
        self._place(session_id, place)

    def _open(self, session_id: str, cwd: str, folder: FolderKind) -> None:
        """Admit one session with the rights of this moment."""
        if len(self._sessions) >= self._max_sessions:
            raise acp.RequestError(-32001, "Session limit reached")
        asked = CodingSessionRequest(cwd, self._capabilities, folder)
        principal = self._principal()
        record = AcpTraceRecord(
            session_id="",
            principal_id=principal.principal_id if principal else "",
            tenant=principal.tenant if principal else "",
            workspace_root=asked.traced_root,
        )
        try:
            admitted = self._admission.admit(
                principal, asked, chat_adapter_available=self.available
            )
        except AcpRefusal as exc:
            emit_acp_record(replace(record, refusal_reason=exc.reason.value))
            raise refusal_error(exc) from None
        self._taken.discard(session_id)
        self._sessions[session_id] = _Session(admitted)
        emit_acp_record(replace(record, session_id=session_id))

    def _session(
        self, session_id: str, *, teardown: bool = False, touch: bool = True
    ) -> _Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise self._missing(session_id)
        if teardown:
            if self._principal() != session.admission.snapshot.principal:
                raise acp.RequestError.auth_required()
            return session
        bound = session.admission.snapshot
        if session.active is not None:
            # A run that works, or waits for a person, is no idle session.
            bound = bound.touched(datetime.now(UTC))
        try:
            snapshot = self._policy.check_bound_message(
                bound,
                self._principal(),
                chat_adapter_available=self.available,
            )
        except AcpRefusal as exc:
            raise refusal_error(exc) from None
        if touch:
            session.admission = replace(session.admission, snapshot=snapshot)
        return session

    def _missing(self, session_id: str) -> acp.RequestError:
        if session_id in self._taken:
            said = {"reason": "session_open_elsewhere"}
            return acp.RequestError(-32001, "Session open elsewhere", said)
        return acp.RequestError.invalid_params({"reason": "unknown_session"})

    async def prompt(
        self,
        session_id: str,
        prompt: list[Any],
        **kwargs: Any,
    ) -> schema.PromptResponse:
        session = self._session(session_id, touch=False)
        if session.active is not None:
            raise acp.RequestError(
                -32001, "Session already running", {"reason": "session_busy"}
            )
        text = prompt_text(prompt, self._max_prompt_bytes)
        session.model = model_of(kwargs.get("arbora"))
        self._session(session_id)
        session.output_bytes, session.ended = 0, None
        session.turn = turn = CarriedTurn(self, session_id, text)
        try:
            return await turn.run(self._run(session_id, session, text))
        except asyncio.CancelledError:
            # Protocol dispatcher teardown must propagate cancellation; only a
            # separately cancelled AU task is an ACP session/cancel response.
            caller = asyncio.current_task()
            if caller is not None and caller.cancelling():
                raise
            return schema.PromptResponse(stop_reason="cancelled")
        except acp.RequestError:
            raise
        except Exception:  # top-level request boundary: converts to a typed error
            logger.warning("ACP prompt run failed", exc_info=True)
            raise acp.RequestError(-32001, "Run failed") from None

    @with_call_secrets
    async def _run(
        self, session_id: str, session: _Session, text: str
    ) -> schema.PromptResponse:
        updates = RunUpdates(
            carried(self, session_id).send,
            thinking=self._show_thinking(),
            declared=self.declared,
        )

        if self._hosted_turn is not None:
            return await self._hosted(self._hosted_turn, session_id, text, updates)

        request = await self._request(session_id, session, text)
        transport = ClientTransport(self, session_id, updates)
        async with aclosing(
            hosted_run.iterate_client_run(
                request, transport, stream_observer=updates.observe
            )
        ) as run:
            async for event in run:
                if event["type"] in _RUN_ENDS:
                    await updates.let_out()
                    return await self._run_ended(session_id, session, request, event)
        raise acp.RequestError(-32001, "Run incomplete")

    async def _hosted(
        self, turn: Any, session_id: str, text: str, updates: RunUpdates
    ) -> schema.PromptResponse:
        """One turn that the host runs; a limit that ended it is the reason."""
        here = carried(self, session_id)
        try:
            await turn(session_id, text, updates)
            await updates.let_out()
        except Exception:
            if here.session.ended is not None:
                raise here.session.ended from None
            raise
        here.require_open()
        return schema.PromptResponse(stop_reason="end_turn")

    async def _request(
        self, session_id: str, session: _Session, text: str
    ) -> RunRequest:
        """The request that the host admits for this turn."""
        assert self._factory is not None
        made = self._factory(session.admission.snapshot.principal, session_id, text)
        request = await made if inspect.isawaitable(made) else made
        self._session(session_id)
        if not isinstance(request, RunRequest) or request.task != text:
            raise acp.RequestError(-32001, "Host request refused")
        return request

    async def _run_ended(
        self,
        session_id: str,
        session: _Session,
        request: RunRequest,
        event: dict[str, Any],
    ) -> schema.PromptResponse:
        result = event["result"]
        if event["type"] == "error" or event["status"] != "completed":
            raise session.ended or run_failure(result["error"])
        self._session(session_id, touch=False)
        if self._completed is not None:
            await self._completed(request, result)
        return schema.PromptResponse(stop_reason="end_turn")

    async def _send_update(self, session_id: str, update: Any) -> None:
        session = self._session(session_id, touch=False)
        if self._client is None:
            raise ClientCapabilityRefused("client_disconnected")
        self._charge(session, update, session_id)
        await self._client.session_update(session_id, update)

    def _charge(self, session: _Session, sent: Any, session_id: str) -> None:
        """Count what one turn sends to the client; too much ends the turn."""
        size = len(sent.model_dump_json().encode()) + len(session_id) + 128
        if session.output_bytes + size > self._max_output_bytes:
            session.ended = limit_reached("turn_bytes")
            raise session.ended
        session.output_bytes += size

    def charge_question(self, session_id: str, question: Any) -> None:
        """Refuse a question that the connection can not carry, before it is sent."""
        size = len(question.model_dump_json().encode())
        if size > self._max_question_bytes:
            limit = AcpLimits.setting("frame_bytes")
            raise ClientCapabilityRefused("request_limit", limit=limit)
        try:
            self._charge(self._session(session_id), question, session_id)
        except acp.RequestError:
            limit = AcpLimits.setting("turn_bytes")
            raise ClientCapabilityRefused("request_limit", limit=limit) from None

    async def ask_person(
        self, session_id: str, call: Any, options: Any, about: Mapping[str, Any]
    ) -> str | None:
        """Put one question to the person; the option that they chose, or nothing."""
        self.charge_question(session_id, call)
        if self._client is None:
            raise ClientCapabilityRefused("client_disconnected")
        answer = await self._client.request_permission(
            session_id=session_id, options=options, tool_call=call, arbora=dict(about)
        )
        if getattr(answer.outcome, "outcome", None) != "selected":
            return None
        return str(getattr(answer.outcome, "option_id", "reject"))

    async def tell_person(self, session_id: str, update: Any) -> None:
        await self._send_update(session_id, update)

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        session = self._session(session_id, teardown=True)
        if session.active is not None:
            session.active.cancel()

    async def close_session(
        self, session_id: str, **kwargs: Any
    ) -> schema.CloseSessionResponse:
        self._session(session_id, teardown=True)
        await self._end(session_id)
        return schema.CloseSessionResponse()

    async def let_go(self, session_id: str) -> None:
        """Another window of this person has the session now."""
        if session_id in self._sessions:
            self._taken.add(session_id)
            await self._end(session_id)

    def leave(self, session_id: str) -> None:
        """The turn of the session works on without this connection (R001.11.18)."""
        session = self._sessions.pop(session_id)
        self._taken.add(session_id)
        self._admission.withdraw(session.admission)
        if self.stored is not None and session.turn is not None:
            self.stored.leave(session.turn)

    def _leave_all(self) -> None:
        """A connection that broke ends no turn whose place is known."""
        if self.said_goodbye:
            return
        for key, session in tuple(self._sessions.items()):
            if session.turn is not None and session.turn.place:
                self.leave(key)

    async def _end(self, session_id: str) -> None:
        session = self._sessions.pop(session_id)
        self._admission.withdraw(session.admission)
        if session.active is not None:
            session.active.cancel()
            await asyncio.gather(session.active, return_exceptions=True)
        if self._closed is not None:
            await self._closed(session_id)

    async def aclose(self) -> None:
        self._closing = True
        self._leave_all()
        sessions, self._sessions = self._sessions, {}
        tasks = [s.active for s in sessions.values() if s.active is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            if self._closed is not None:
                outcomes = await asyncio.gather(
                    *(self._closed(key) for key in sessions),
                    return_exceptions=True,
                )
                for outcome in outcomes:
                    if isinstance(outcome, BaseException):
                        raise outcome
        finally:
            self._sessions.clear()
            self._client = None

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._extension(method)(str(params.get("sessionId")))

    def _extension(self, method: str) -> Callable[[str], Awaitable[dict[str, Any]]]:
        known = {
            "session/delete": self._delete,
            "session/standing": self._standing,
            "session/withdraw": self._withdraw,
        }
        if method not in known:
            raise acp.RequestError.method_not_found(method)
        return known[method]

    async def _withdraw(self, session_id: str) -> dict[str, Any]:
        """End every yes that a person gave for the session (R001.11.7)."""
        session = self._session(session_id, teardown=True)
        self._admission.withdraw(session.admission)
        return await self._standing(session_id)

    async def _standing(self, session_id: str) -> dict[str, Any]:
        """What a person allowed for the session (R001.11.7)."""
        session = self._session(session_id, teardown=True)
        return {
            "folder": session.admission.request.workspace_root,
            "allowed": list(self._admission.standing(session.admission)),
        }

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        raise acp.RequestError.method_not_found(method)


async def serve_acp_stdio(agent: HostedACPAgent) -> None:
    """Serve an explicitly composed host; no implicit local or remote fallback."""
    from .stdio_transport import serve

    await serve(agent)
