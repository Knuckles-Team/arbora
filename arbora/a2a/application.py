"""The one A2A address: the Agent Card, JSON-RPC and the event streams (ARBORA-A2A-R001).

A request becomes one operation of the shared path (``methods.py``). What is here reads the
envelope, asks who calls, and puts the outcome into the words of the protocol.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import lru_cache, partial
from secrets import token_hex
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ValidationError

from arbora.api.http.auth import HTTPAuthenticationError
from arbora.core.a2a_errors import A2ARefusal
from arbora.core.agent_names import PUBLIC_CARD_PATHS
from arbora.core.caller_line import on_a_line
from arbora.identity.engine import IdentityUnavailable
from arbora.security.operation_result import OpError, OpResult
from arbora.security.people import SENTENCES, PersonRefused, directory_people

from .event_log import A2AEventGap, A2AEventStream, wire_event
from .faults import answered_with_code, frames_with_code
from .methods import CARD_OPERATION, METHODS, OP_INVOKE, Call, Method, TaskEnded
from .service import A2AService
from .stream_standing import Admitted, stream_standing

if TYPE_CHECKING:
    from arbora.api.http.auth import AmbientHTTPAuthenticator
    from arbora.api.invoke.pipeline_services import InvokeServices
    from arbora.api.invoke.steps import RequestCaller

__all__ = ["CARD_PATHS", "ENDPOINT", "create_a2a_application", "create_a2a_handlers"]

logger = logging.getLogger(__name__)

ENDPOINT = "/a2a"
CARD_PATHS = tuple(sorted(PUBLIC_CARD_PATHS))
_NO_STORE: Mapping[str, str] = MappingProxyType({"Cache-Control": "no-store"})
_NO_TASK = (-32001, 404)
_CONFIRM_HERE = "A plan is confirmed by a person on the page of arbora, never over A2A"
#: What helps where another door would say how to send the plan back.
_NOT_CONFIRMED = (
    "Nothing has run, and nothing sent over A2A confirms it. A person with the right to do "
    "this can do it on the page of arbora, after signing in. The operator can let a program "
    "do it. A program in which a person writes the messages is named by its client in the "
    "setting AUTH_PERSON_CLIENTS. For any other program that a person has signed in to, a "
    "row in standing_authorizations.json in the folder of arbora's configuration does it."
)
#: How many refused fields one answer and one log line name.
_MAX_NAMED_FIELDS = 16


def _endpoint(request: Request) -> str:
    return str(request.url.replace(path=ENDPOINT, query=""))


@contextmanager
def caller_session_scope(caller: RequestCaller) -> Iterator[None]:
    """Bind the verified caller, for the reads of an open stream."""
    from arbora.security.actor_context import use_actor
    from arbora.security.session import use_session

    with use_actor(caller.session.actor), use_session(caller.session):
        yield


def _error(
    request_id: Any,
    code: int,
    message: str,
    status: int = 400,
    data: Mapping[str, Any] | None = None,
) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return JSONResponse(
        {"jsonrpc": "2.0", "id": request_id, "error": error},
        status_code=status,
        headers=dict(_NO_STORE),
    )


async def _request_envelope(
    request: Request,
) -> tuple[Any, str, dict[str, Any]] | JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return _error(None, -32700, "Parse error")
    if not isinstance(body, dict):
        return _error(None, -32600, "Invalid Request")
    return _read_envelope(body)


def _read_envelope(
    body: dict[str, Any],
) -> tuple[Any, str, dict[str, Any]] | JSONResponse:
    request_id = body.get("id")
    if body.get("jsonrpc") != "2.0":
        return _error(request_id, -32600, "Invalid Request")
    method, params = body.get("method"), body.get("params")
    if not isinstance(method, str) or not isinstance(params or {}, dict):
        return _error(request_id, -32602, "Invalid params")
    return request_id, method, params or {}


@lru_cache(maxsize=1)
def _declared_fields() -> frozenset[str]:
    """Every field name and alias that the A2A wire models declare."""
    from arbora.api.domain.a2a import models

    from . import methods

    known: set[str] = set()
    for item in (*vars(models).values(), *vars(methods).values()):
        if isinstance(item, type) and issubclass(item, BaseModel):
            for name, field in item.model_fields.items():
                known |= {name, str(field.alias or name)}
    return frozenset(known)


def _refused_fields(error: ValidationError) -> list[str]:
    """The fields a refusal is about; a name that the caller chose reads ``?``."""
    known = _declared_fields()
    found = error.errors(include_input=False, include_url=False, include_context=False)
    return [
        ".".join(
            str(part) if isinstance(part, int) or part in known else "?"
            for part in item["loc"]
        )
        for item in found[:_MAX_NAMED_FIELDS]
    ]


def _invalid(request_id: Any, error: ValidationError) -> JSONResponse:
    # The text of the error may echo the caller's message; neither answer nor log has it.
    fields = _refused_fields(error)
    logger.warning("A2A request refused as invalid params: fields=%s", ",".join(fields))
    return _error(request_id, -32602, "Invalid params", 400, {"fields": fields})


def _refused_person(request_id: Any, error: HTTPAuthenticationError) -> Any:
    """A verified person learns why they may not come in."""
    data = {"code": error.code}
    return _error(request_id, -32001, str(error), error.status_code, data)


class _Door:
    """One request after another; it holds the path of the operations and nothing else."""

    def __init__(
        self,
        service: A2AService,
        services: InvokeServices,
        authenticator: AmbientHTTPAuthenticator,
    ) -> None:
        self._service = service
        self._services = services
        self._authenticator = authenticator

    # -- the answer ---------------------------------------------------------------

    def _refused(
        self, request_id: Any, outcome: OpError, op: str, caller_id: str = ""
    ) -> JSONResponse:
        """A refusal of the operation, with the code that every other door gives."""
        from arbora.api.errors import a2a_error_status, to_envelope

        status, payload = to_envelope(
            outcome,
            op=op,
            request_id=caller_id or token_hex(12),
            registry_digest=self._services.registry.digest,
        )
        if outcome.code == "CONFIRMATION_REQUIRED":
            payload["error"]["details"]["next_step"] = _NOT_CONFIRMED
        code, status = a2a_error_status(outcome.code, source=outcome.source)
        if outcome.code == "NOT_FOUND" and op.startswith("agents.tasks."):
            code, status = _NO_TASK
        answer = _error(request_id, code, payload["error"]["message"], status, payload)
        again = payload["error"].get("details", {}).get("retry_after_s")
        if again is not None:
            answer.headers["Retry-After"] = str(again)
        return answer

    def _answered(self, request_id: Any, name: str, method: Method, value: Any) -> Any:
        """The value of the operation as the result of the method."""
        if name == OP_INVOKE:
            meta = {
                "registry_digest": self._services.registry.digest,
                "api_version": "v1",
            }
            result = {"ok": True, "result": jsonable_encoder(value), "meta": meta}
        else:
            result = method.answer(value["value"])
        return JSONResponse(
            {"jsonrpc": "2.0", "id": request_id, "result": result},
            headers=dict(_NO_STORE),
        )

    # -- the one path ---------------------------------------------------------------

    async def _invoke(
        self, request: Request, call: Call, caller: RequestCaller
    ) -> OpResult | OpError:
        from arbora.api.invoke.pipeline import invoke
        from arbora.api.registry import Surface

        with caller_session_scope(caller), on_a_line(call.op):
            outcome = await invoke(
                call.op,
                call.params,
                caller,
                Surface.A2A,
                services=self._services,
                idempotency_key=request.headers.get("Idempotency-Key") or call.key,
            )
        if isinstance(outcome, OpResult) and outcome.code != "OK":
            # A question to a person is no result: nothing was done.
            return OpError(outcome.code, outcome.details)
        return outcome

    async def _caller(self, request: Request, op: str, request_id: Any) -> Any:
        """The verified caller, or the answer that refuses them."""
        try:
            return await self._authenticator.authenticate(request)
        except HTTPAuthenticationError as error:
            if error.code in SENTENCES:
                return _refused_person(request_id, error)
            return self._refused(request_id, OpError("UNAUTHENTICATED"), op)
        except IdentityUnavailable:
            return self._refused(request_id, OpError("UNAVAILABLE"), op)

    async def answer(
        self, request: Request, request_id: Any, name: str, params: dict[str, Any]
    ) -> Any:
        method = METHODS.get(name)
        if method is None:
            return _error(request_id, -32601, "Method not found", 404)
        try:
            call = method.call(method.reads.model_validate(params))
        except ValidationError as error:
            return _invalid(request_id, error)
        except A2ARefusal as error:
            told = OpError(error.code, error.details())
            return self._refused(request_id, told, name)
        caller = await self._caller(request, call.op, request_id)
        if isinstance(caller, JSONResponse):
            return caller
        refused = partial(
            self._refused, request_id, op=call.op, caller_id=caller.request_id
        )
        outcome = self._not_here(name, method, params) or await self._invoke(
            request, call, caller
        )
        if isinstance(outcome, OpError):
            return refused(outcome)
        return await self._told(
            request, request_id, name, method, call, caller, outcome, refused
        )

    def _not_here(
        self, name: str, method: Method, params: Mapping[str, Any]
    ) -> OpError | None:
        """What this door never does, or can not do at the moment."""
        if name == OP_INVOKE and params.get("planRef", params.get("plan_ref")):
            details = {"field": "plan_ref", "reason": _CONFIRM_HERE}
            return OpError("INVALID_ARGUMENT", details)
        if method.streams and self._service.streaming is None:
            return OpError("UNAVAILABLE", {"reason": "task_events_unavailable"})
        return None

    async def _told(
        self,
        request: Request,
        request_id: Any,
        name: str,
        method: Method,
        call: Call,
        caller: RequestCaller,
        outcome: OpResult,
        refused: Callable[[OpError], JSONResponse],
    ) -> Any:
        """The outcome of the operation in the words of the protocol."""
        if call.op == CARD_OPERATION:
            outcome.value["value"]["url"] = _endpoint(request)
        if method.streams:
            return await self._followed(
                request_id, name, method, call, caller, outcome.value["value"], refused
            )
        try:
            return self._answered(request_id, name, method, outcome.value)
        except TaskEnded:
            return _error(request_id, -32002, "Task cannot be canceled", 409)

    async def _followed(
        self,
        request_id: Any,
        name: str,
        method: Method,
        call: Call,
        caller: RequestCaller,
        value: Any,
        refused: Callable[[OpError], JSONResponse],
    ) -> Any:
        """The durable events of the task that the operation answered (R001.4.1)."""
        task = method.answer(value)
        streaming: Any = self._service.streaming
        try:
            with caller_session_scope(caller):
                stream = await streaming.resume_from_cursor(task["id"], call.after_seq)
        except A2AEventGap as gap:
            return _error(request_id, -32010, str(gap), 409)
        except A2ARefusal as error:
            return refused(OpError(error.code, error.details()))
        if stream is None:
            return refused(OpError("NOT_FOUND"))
        first = task if name == "message/stream" else None
        admitted = stream_standing(directory_people(self._service.config), caller)
        frames = _event_frames(first, stream, caller, request_id, admitted)
        return StreamingResponse(
            frames_with_code(request_id, frames),
            media_type="text/event-stream",
            headers={**_NO_STORE, "X-Accel-Buffering": "no"},
        )


def _sse_frame(payload: dict[str, Any], event_seq: int | None = None) -> bytes:
    prefix = "" if event_seq is None else f"id: {event_seq}\n"
    return f"{prefix}data: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


def _why(end: A2AEventGap | PersonRefused) -> dict[str, Any]:
    """The error of the last frame of a stream that ends early."""
    if isinstance(end, A2AEventGap):
        return {"code": -32010, "message": str(end)}
    return {"code": -32001, "message": end.sentence, "data": {"code": end.code}}


async def _event_frames(
    first: dict[str, Any] | None,
    stream: A2AEventStream,
    caller: RequestCaller,
    request_id: Any,
    admitted: Admitted,
) -> AsyncGenerator[bytes]:
    """Replay the durable events after the cursor, then follow live ones.

    Each batch is read inside the caller's session scope; the scope is never
    held across a ``yield``. ``admitted`` is asked before each one.
    """

    def envelope(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    try:
        if first is not None:
            yield _sse_frame(envelope(first))
        while True:
            await admitted()
            with caller_session_scope(caller):
                records = await stream.batch()
            for record in records:
                yield _sse_frame(envelope(wire_event(record)), int(record["event_seq"]))
            if stream.finished:
                return
            if not records:
                await stream.wait()
    except (A2AEventGap, PersonRefused) as end:
        yield _sse_frame({"jsonrpc": "2.0", "id": request_id, "error": _why(end)})
    finally:
        stream.close()


Handler = Callable[[Request], Awaitable[Any]]


def create_a2a_handlers(
    *,
    service: A2AService,
    operation_services: InvokeServices,
    operation_authenticator: AmbientHTTPAuthenticator,
) -> tuple[Handler, Handler]:
    """The card and the JSON-RPC handler, for FastAPI and FastMCP alike."""
    door = _Door(service, operation_services, operation_authenticator)

    async def public_card(request: Request) -> JSONResponse:
        """The public card: what this door serves, and nothing about what is installed."""
        card = service.agent_card(_endpoint(request))
        return JSONResponse(
            card.model_dump(mode="json", by_alias=True), headers=dict(_NO_STORE)
        )

    async def json_rpc(request: Request) -> Any:
        envelope = await _request_envelope(request)
        if isinstance(envelope, JSONResponse):
            return envelope
        request_id, name, params = envelope
        answer = door.answer(request, request_id, name, params)
        return await answered_with_code(request_id, answer)

    return public_card, json_rpc


def _serve_cards(app: FastAPI, handler: Handler) -> None:
    for path in CARD_PATHS:
        app.add_api_route(path, handler, methods=["GET"])


def create_a2a_application(
    *,
    service: A2AService,
    operation_services: InvokeServices,
    operation_authenticator: AmbientHTTPAuthenticator,
) -> FastAPI:
    metadata = service.card_metadata
    app = FastAPI(title=f"{metadata.name} A2A", version=metadata.version)
    card_handler, rpc_handler = create_a2a_handlers(
        service=service,
        operation_services=operation_services,
        operation_authenticator=operation_authenticator,
    )
    _serve_cards(app, card_handler)
    app.add_api_route(ENDPOINT, rpc_handler, methods=["POST"])
    return app
