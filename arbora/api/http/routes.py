"""One HTTP endpoint factory for generic and resource-style operations."""

from __future__ import annotations

import logging
import math
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from secrets import token_hex
from types import MappingProxyType
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from arbora.api.http.held_write import OpenPlans, ask_or_plan, request_name
from arbora.api.registry import Effect, Invoke
from arbora.core.caller_line import on_a_line

from .auth import HTTPAuthenticationError


@contextmanager
def caller_session_scope(caller: Any) -> Iterator[None]:
    """Bind the authenticated caller's own verified session for one request.

    Handlers that reach the engine through the served client read the ambient
    ``GraphSession`` and actor, which the MCP transport binds per tool call.
    The REST surface binds the same authority here, from the session the
    request's bearer verified to -- never a process or synthesized one.
    """
    session = getattr(caller, "session", None)
    if session is None:
        yield None
        return
    from arbora.security.actor_context import use_actor
    from arbora.security.session import use_session

    with use_actor(session.actor), use_session(session):
        yield None


MAX_BODY_BYTES = 1_048_576
MAX_KEY_LENGTH = 256


def _www_authenticate(resource_metadata: str | None) -> str:
    """The RFC 6750 challenge; with a document it names the metadata URL."""
    if not resource_metadata:
        return "Bearer"
    return f'Bearer resource_metadata="{resource_metadata}"'


class BodyTooLarge(HTTPException):
    """A request with a larger body than arbora reads; its answer names the limit."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="PAYLOAD_TOO_LARGE")


def too_large_response(*, digest: str) -> JSONResponse:
    return error_response(
        "PAYLOAD_TOO_LARGE",
        digest=digest,
        op="api.request",
        details={"field": "request", "limit": MAX_BODY_BYTES},
    )


def error_response(
    code: str,
    *,
    digest: str,
    op: str,
    request_id: str = "",
    resource_metadata: str | None = None,
    details: Mapping[str, Any] = MappingProxyType({}),
) -> JSONResponse:
    from arbora.api.errors import ArboraErrorCode, ArboraRefusal, to_envelope

    status, envelope = to_envelope(
        ArboraRefusal(ArboraErrorCode(code), details=details),
        op=op,
        request_id=request_id or token_hex(12),
        registry_digest=digest,
    )
    headers = {"Cache-Control": "no-store"}
    if status == 401:
        # RFC 6750 section 3: a 401 names the scheme, as the MCP endpoint does.
        # With a public base URL configured the challenge also names the RFC
        # 9728 document of the operation API (ARBORA-IDENTITY-R030.3.1).
        headers["WWW-Authenticate"] = _www_authenticate(resource_metadata)
    return JSONResponse(envelope, status_code=status, headers=headers)


def _no_number(text: str) -> float:
    raise ValueError(f"{text[:20]} is no number that can be passed on")


def _finite(text: str) -> float:
    """A number that nobody could write down again changes what a person approves."""
    read = float(text)
    return read if math.isfinite(read) else _no_number(text)


async def _json_body_params(request: Request) -> dict[str, Any]:
    """Parse and bound a non-GET request's JSON object body."""

    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise ValueError("JSON content type required")
    length = request.headers.get("content-length")
    if length is not None and int(length) > MAX_BODY_BYTES:
        raise BodyTooLarge
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY_BYTES:
            raise BodyTooLarge
        raw.extend(chunk)
    import json

    parsed = json.loads(raw, parse_constant=_no_number, parse_float=_finite)
    if not isinstance(parsed, dict):
        raise ValueError("Object body required")
    return parsed


def _merge_resource_params(request: Request, data: dict[str, Any]) -> None:
    """Add a resource-style endpoint's query and path parameters in place."""

    for name, value in request.query_params.multi_items():
        if name in data or len(request.query_params.getlist(name)) != 1:
            raise ValueError("Duplicate parameter")
        data[name] = value
    for name, value in request.path_params.items():
        if name in data:
            raise ValueError("Duplicate parameter")
        data[name] = value


async def _params(request: Request, *, generic: bool) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if request.method != "GET":
        data.update(await _json_body_params(request))
    if not generic:
        _merge_resource_params(request, data)
    return data


async def _request_params(
    request: Request, op: Any, *, generic: bool
) -> tuple[dict[str, Any], bool]:
    """The operation's params and the request-level ``require_plan`` control.

    The control is a boolean in the body (ARBORA-OPS-R007.3). An operation that
    declares a parameter of that name keeps it as its own. Any other value
    raises ``ValueError``, which the caller answers as ``INVALID_ARGUMENT``.
    """
    params = await _params(request, generic=generic)
    fields = getattr(getattr(op, "params", None), "model_fields", {})
    if "require_plan" not in params or "require_plan" in fields:
        return params, False
    value = params.pop("require_plan")
    if not isinstance(value, bool):
        raise ValueError("require_plan must be a boolean")
    return params, value


#: ``request.state.invoked`` before the call: operation, only reads, request ID.
NOTHING_INVOKED = ("", True, "")


def answer_failures(app: FastAPI, *, digest: str) -> None:
    """Answer every request of ``app`` that raises with the error envelope.

    The framework sends this answer and then raises the cause again.
    """

    @app.exception_handler(Exception)
    async def failed(request: Request, exc: Exception) -> JSONResponse:
        return _unanswered(request, exc, digest=digest)


def _unanswered(request: Request, exc: Exception, *, digest: str) -> JSONResponse:
    """The envelope of a request whose answer could not be built.

    An operation that is no read may have taken effect once it was invoked, so it
    answers ``INDETERMINATE``. So does a request of a route that names no operation,
    unless its method only reads. Everything else answers ``INTERNAL``. The log has
    the cause under the same request ID.
    """
    by_method = ("", request.method in {"GET", "HEAD"}, "")
    op_id, read, request_id = getattr(request.state, "invoked", by_method)
    op_id, request_id = op_id or "api.request", request_id or token_hex(12)
    logging.getLogger(__name__).error(
        "operation %s has no answer (%s)", op_id, request_id, exc_info=exc
    )
    return error_response(
        "INTERNAL" if read else "INDETERMINATE",
        digest=digest,
        op=op_id,
        request_id=request_id,
    )


def _invalid_header(value: str | None) -> bool:
    """A present idempotency or plan-ref header must be nonempty and bounded."""

    return value is not None and (not value or len(value) > MAX_KEY_LENGTH)


def _surface_for(
    request: Request,
    caller: Any,
    is_console_request: Callable[[Request, Any], bool] | None,
) -> Any:
    from arbora.api.registry import Surface

    if is_console_request is not None and is_console_request(request, caller):
        return Surface.CONSOLE
    return Surface.HTTP


def _operation_surface(
    request: Request,
    caller: Any,
    is_console_request: Callable[[Request, Any], bool] | None,
    op: Any,
) -> Any:
    """The console for a request of arbora's own page, where ``op`` is served there.

    Most operations are not: the page calls them like every other client.
    """
    from arbora.api.registry import Surface

    served = Surface.CONSOLE in getattr(op, "surfaces", ())
    return _surface_for(request, caller, is_console_request if served else None)


def make_endpoint(
    op: Any,
    *,
    services: Any,
    authenticate: Callable[[Request], Awaitable[Any]],
    invoke: Invoke,
    response: Callable[[Any, Any, str], JSONResponse],
    generic: bool,
    is_console_request: Callable[[Request, Any], bool] | None = None,
    operation_authority: Any = None,
    derive_key: Callable[[dict[str, Any]], str] | None = None,
    resource_metadata: str | None = None,
    open_plans: OpenPlans | None = None,
) -> Callable[[Request], Awaitable[JSONResponse]]:
    """Return the single handler used by every registered HTTP operation.

    ``invoke`` is the single invocation chokepoint (ARBORA-OPS-R007),
    supplied by the server composition root; this module never imports it
    directly so it does not need that pipeline to exist to be importable.
    """

    plans = OpenPlans.shared(open_plans)

    async def invoke_for_caller(request: Request, caller: Any) -> JSONResponse:
        digest = services.registry.digest
        try:
            params, require_plan = await _request_params(request, op, generic=generic)
        except (ValueError, TypeError):
            return error_response("INVALID_ARGUMENT", digest=digest, op=op.id)
        key = request.headers.get("idempotency-key")
        if key is None and derive_key is not None:
            # A protocol client that cannot send the header (an OTLP exporter)
            # is keyed by its body, so a retry of the same body replays.
            key = derive_key(params)
        plan_ref = request.headers.get("arbora-plan-ref")
        if _invalid_header(key) or _invalid_header(plan_ref):
            return error_response("INVALID_ARGUMENT", digest=digest, op=op.id)
        if operation_authority is not None:
            from arbora.identity.engine import IdentityUnavailable

            try:
                await operation_authority.before_invocation(request, caller)
            except HTTPAuthenticationError:
                return error_response(
                    "UNAUTHENTICATED",
                    digest=digest,
                    op=op.id,
                    resource_metadata=resource_metadata,
                )
            except IdentityUnavailable:
                return error_response("UNAVAILABLE", digest=digest, op=op.id)
        request.state.invoked = (
            op.id,
            getattr(op, "effect", None) is Effect.READ,
            getattr(caller, "request_id", ""),
        )
        surface = _operation_surface(request, caller, is_console_request, op)

        async def run(require_plan: bool) -> Any:
            return await invoke(
                op.id,
                params,
                caller,
                surface,
                services=services,
                plan_ref=plan_ref,
                idempotency_key=key,
                require_plan=require_plan,
            )

        with caller_session_scope(caller), on_a_line(op.id):
            outcome = await ask_or_plan(
                run,
                plans,
                lambda: request_name(caller, op.id, params, key),
                require_plan,
                plan_ref,
            )
        return response(outcome, op, caller.request_id)

    async def endpoint(request: Request) -> JSONResponse:
        from contextlib import AsyncExitStack

        from arbora.identity.engine import IdentityUnavailable

        request.state.invoked = NOTHING_INVOKED

        async with AsyncExitStack() as lifetime:
            try:
                if operation_authority is not None:
                    caller = await lifetime.enter_async_context(
                        operation_authority.operation_scope(request)
                    )
                else:
                    caller = await authenticate(request)
            except HTTPAuthenticationError as refusal:
                return error_response(
                    refusal.code,
                    digest=services.registry.digest,
                    op=op.id,
                    resource_metadata=resource_metadata,
                )
            except IdentityUnavailable:
                return error_response(
                    "UNAVAILABLE", digest=services.registry.digest, op=op.id
                )
            # Never reinterpret an invocation failure as pre-dispatch refusal.
            return await invoke_for_caller(request, caller)

    endpoint.__name__ = f"http_{op.id.replace('.', '_')}"
    return endpoint
