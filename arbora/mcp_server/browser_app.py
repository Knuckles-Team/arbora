"""Canonical browser operations: admit after ASGI mount routing settles."""

from typing import Any

from arbora.api.http.app import create_api_application
from arbora.api.http.browser_auth import BoundBrowserHTTPAuthenticator
from arbora.api.http.routes import error_response
from arbora.core.settings import RuntimeConfig
from arbora.identity.admission import BrowserAdmission
from arbora.identity.engine import IdentityUnavailable


class BrowserOperationApplication:
    """A canonical operation sub-app, not a replacement WebUI identity gate."""

    def __init__(
        self,
        app: Any,
        admission: BrowserAdmission,
        digest: str,
        *,
        max_in_flight: int = 16,
        authenticator: BoundBrowserHTTPAuthenticator,
    ):
        import threading

        if type(max_in_flight) is not int or not 1 <= max_in_flight <= 1024:
            raise ValueError("bounded browser operation capacity required")
        self.app, self.admission, self.digest = app, admission, digest
        self.authenticator = authenticator
        self._capacity = max_in_flight
        self._in_flight = 0
        self._capacity_lock = threading.Lock()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._serve(scope, receive, send)
            return
        with self._capacity_lock:
            admitted = self._in_flight < self._capacity
            if admitted:
                self._in_flight += 1
        if not admitted:
            response = error_response(
                "UNAVAILABLE", digest=self.digest, op="api.browser"
            )
            await response(scope, receive, send)
            return
        try:
            await self._serve(scope, receive, send)
        finally:
            with self._capacity_lock:
                self._in_flight -= 1

    async def _serve(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 4401})
            return
        if scope.get("type") != "http":
            raise RuntimeError("unsupported browser operation transport")
        status = _framing_refusal(scope)
        if status is not None:
            response = _refused_framing(status, digest=self.digest)
            await response(scope, receive, send)
            return
        await self._admit_and_forward(scope, _bounded_receive(receive), receive, send)

    async def _admit_and_forward(
        self, scope: Any, bounded_receive: Any, receive: Any, send: Any
    ) -> None:
        # Catch only admission-entry failures. Exceptions after dispatch may
        # describe unknown effect outcomes and must not become auth refusals.
        from contextlib import AsyncExitStack

        async with AsyncExitStack() as lifetime:
            try:
                forwarded = await lifetime.enter_async_context(
                    self.admission.request(scope)
                )
            except PermissionError:
                response = error_response(
                    "UNAUTHENTICATED", digest=self.digest, op="api.browser"
                )
                await response(scope, receive, send)
                return
            except IdentityUnavailable:
                response = error_response(
                    "UNAVAILABLE", digest=self.digest, op="api.browser"
                )
                await response(scope, receive, send)
                return
            await self.app(forwarded, bounded_receive, send)


def _framing_is_invalid(lengths: list[bytes], transfers: list[bytes]) -> bool:
    """True for repeated, mixed, non-numeric or non-chunked length framing headers."""
    if len(lengths) > 1 or len(transfers) > 1 or bool(lengths and transfers):
        return True
    return any(not value.isdigit() or len(value) > 20 for value in lengths) or any(
        value.lower() != b"chunked" for value in transfers
    )


def _framing_refusal(scope: Any) -> int | None:
    """The refusal status of a request whose framing is invalid or oversized, else ``None``."""
    from arbora.api.http.routes import MAX_BODY_BYTES

    headers = scope.get("headers", ())
    lengths = [v for k, v in headers if k.lower() == b"content-length"]
    transfers = [v for k, v in headers if k.lower() == b"transfer-encoding"]
    if _framing_is_invalid(lengths, transfers):
        return 400
    return 413 if lengths and int(lengths[0]) > MAX_BODY_BYTES else None


def _refused_framing(status: int, *, digest: str) -> Any:
    from fastapi.responses import JSONResponse

    from arbora.api.http.routes import too_large_response

    if status == 413:
        return too_large_response(digest=digest)
    return JSONResponse(
        {"detail": "Request rejected"},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def _bounded_receive(receive: Any) -> Any:
    """``receive`` that refuses a body past the byte bound as 413."""
    from arbora.api.http.routes import MAX_BODY_BYTES, BodyTooLarge

    received = 0

    async def bounded_receive():
        nonlocal received
        message = await receive()
        if message.get("type") == "http.request":
            received += len(message.get("body", b""))
            if received > MAX_BODY_BYTES:
                # The canonical app's own privacy handler catches this,
                # before its server-error middleware could emit a 500.
                raise BodyTooLarge
        return message

    return bounded_receive


def create_browser_api_application(
    *,
    admission: BrowserAdmission,
    services: Any,
    visibility: Any,
    invoke: Any,
    config: RuntimeConfig,
    max_in_flight: int = 16,
) -> Any:
    """Compose a cookie-only canonical sub-app with one exact authority owner.

    Mount this returned ASGI application at the final operation prefix. Never
    put admission outside another Mount: root-path mutation invalidates its
    immutable request binding. Existing WebUI local routes are not authorized
    by this application, and no issuer or deployment is created here.
    """
    if not isinstance(admission, BrowserAdmission):
        raise IdentityUnavailable("qualified browser admission required")
    auth = BoundBrowserHTTPAuthenticator(
        admission.browser_authority,
        console_origin=admission.trusted_origin,
        config=config,
    )
    app = create_api_application(
        services=services,
        visibility=visibility,
        authenticator=auth,
        invoke=invoke,
        config=config,
    )
    return BrowserOperationApplication(
        app,
        admission,
        services.registry.digest,
        max_in_flight=max_in_flight,
        authenticator=auth,
    )


def create_webui_session_boundary(
    *,
    admission: BrowserAdmission,
    auth_app: Any,
    operations: Any,
    request_dispatch: Any = None,
) -> Any:
    """Build the WebUI host session boundary from a qualified admission.

    This is the composition root for the boundary: it checks the concrete
    :class:`BrowserAdmission` type here, because ``arbora.webui_host`` holds
    only the identity port and never imports the concrete runtime. Anything
    else refuses to build. The boundary itself still refuses to install
    unless ``operations`` carries this same admission object.
    """
    if not isinstance(admission, BrowserAdmission):
        raise IdentityUnavailable("qualified browser admission required")
    if not isinstance(operations, BrowserOperationApplication) or (
        operations.admission is not admission
    ):
        raise IdentityUnavailable(
            "WebUI shared caller and invocation fence are not qualified"
        )
    from arbora.webui_host.session_boundary import WebUISessionBoundary

    return WebUISessionBoundary(
        admission, auth_app, operations=operations, request_dispatch=request_dispatch
    )
