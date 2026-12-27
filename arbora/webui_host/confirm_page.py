"""The page for decisions, where arbora runs without sign-in and without web interface.

A call that can not be undone waits for a person (ARBORA-IDENTITY-R004.6), and only the
process that asked can check the decision. So each process has this page, also one that
talks over stdio. It is the packaged web interface behind a filter: the page for decisions
and what it asks for, on a free loopback port. The interface is built at the first request,
because most processes never need it.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import re
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from arbora.core.environment import default_env, read_env
from arbora.security import anonymous
from arbora.security.local_access import WEB_UI_PORT_ENV
from arbora.security.local_exchange import is_page_read
from arbora.webui_host.connect_shell import ConnectShell
from arbora.webui_host.webui_co_service import (
    ACCESS_LOG_POLICY_ENV,
    WebParts,
    build_web_application,
)

__all__ = ["DecisionsOnly", "can_serve_page", "listen", "run_confirm_page"]

logger = logging.getLogger(__name__)

_LOOPBACK = "127.0.0.1"
_STOP_POLL_S = 0.5
_START = "/approvals"
#: How long a page that could not be built is not tried again.
_RETRY_S = 60.0
#: The page of one waiting request, as the web interface lists it.
_ONE_REQUEST = "/console/approve/:approvalId"
#: The pages for decisions, the files they load and their question who is there.
_READS = re.compile(
    r"/approvals|/console/(approve|confirm)/[^/]+|/console/bypass|/auth/session"
    r"|/(assets/)?[\w-]+(\.[\w-]+)*\.(js|css|svg|png|ico|woff2?|webmanifest)"
)
#: What these pages ask of arbora. Arbora itself checks each of these requests.
_ASKS = re.compile(
    r"/local/session"
    r"|/api/v1/ops/approvals\.(list|get|decide|bypass\.(get|on|off))"
    r"|/api/v1/console/confirmations/[^/]+(/confirm)?"
    r"|/api/v1/console/approvals/[^/]+(/confirm)?"
    r"|/api/v1/console/connect/(begin|finish|state|end)"
)


def can_serve_page() -> bool:
    """Whether the installed web interface has the page that a refusal names."""
    found = importlib.util.find_spec("overstory")
    if found is None or found.origin is None:
        return False
    routes = Path(found.origin).parent / "dist" / "spa-routes.json"
    try:
        return _ONE_REQUEST in json.loads(routes.read_text(encoding="utf-8"))["routes"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


_ELSEWHERE = "Only decisions are served here"
_NOT_BUILT = (
    "The page can not start. Update the web interface with "
    "'pip install --upgrade \"arbora[overstory]\"' and start arbora again."
)


async def _answer(
    send: Any, status: int, text: str = _ELSEWHERE, location: str = ""
) -> None:
    body = json.dumps({"error": text}).encode()
    headers = [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]
    headers += [(b"location", location.encode())] if location else []
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _serves(scope: Any) -> bool:
    path = str(scope.get("path", ""))
    if _ASKS.fullmatch(path):
        return scope.get("method") in {"GET", "POST"}
    return is_page_read(scope) and _READS.fullmatch(path) is not None


class _CanNotStart(RuntimeError):
    """The web interface could not be built."""


class DecisionsOnly:
    """The web interface, of which nothing is reachable but the page for decisions."""

    def __init__(self, build: Callable[[], Any]) -> None:
        self._build = build
        self._app: Any = None
        self._building = asyncio.Lock()
        self._failed: tuple[float, Exception] | None = None

    async def _built(self) -> Any:
        async with self._building:
            if self._app is None:
                self._require_retry()
                self._app = await self._try()
        return self._app

    def _require_retry(self) -> None:
        """Building takes long, so a failure counts for each request of the next minute."""
        if self._failed and time.monotonic() - self._failed[0] < _RETRY_S:
            raise _CanNotStart from self._failed[1]

    async def _try(self) -> Any:
        try:
            return await asyncio.to_thread(self._build)
        except Exception as exc:
            logger.exception("the page for decisions can not start")
            self._failed = (time.monotonic(), exc)
            raise _CanNotStart from exc

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope.get("path") == "/":
            await _answer(send, 307, location=_START)
        elif _serves(scope):
            await self._pass_on(scope, receive, send)
        else:
            await _answer(send, 404)

    async def _pass_on(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            app = await self._built()
        except _CanNotStart:
            await _answer(send, 503, _NOT_BUILT)
            return
        await app(scope, receive, send)


def listen() -> socket.socket:
    """A listener on this computer only: on the configured port while it is free."""
    wanted = int(str(read_env(WEB_UI_PORT_ENV, "") or "") or 0)
    try:
        return socket.create_server((_LOOPBACK, wanted))
    except OSError:
        return socket.create_server((_LOOPBACK, 0))


def run_confirm_page(stop_event: threading.Event, *, parts: WebParts) -> None:
    """Serve the page until ``stop_event`` is set."""
    import uvicorn

    default_env(ACCESS_LOG_POLICY_ENV, "disabled")
    listener = listen()
    port = listener.getsockname()[1]
    app = ConnectShell(
        DecisionsOnly(lambda: build_web_application(parts, _LOOPBACK, port, "none")[0])
    )
    server = uvicorn.Server(uvicorn.Config(app, access_log=False, lifespan="off"))
    # The supervisor owns the shutdown, and this is not the main thread.
    cast(Any, server).install_signal_handlers = lambda: None
    with listener, anonymous.page_served(port, full=False):
        logger.info("the page for decisions is on port %d of this computer", port)
        asyncio.run(_until_stopped(server, listener, stop_event))


async def _until_stopped(
    server: Any, listener: socket.socket, stop_event: threading.Event
) -> None:
    task = asyncio.ensure_future(server.serve(sockets=[listener]))
    try:
        while not stop_event.is_set() and not task.done():
            await asyncio.sleep(_STOP_POLL_S)
    finally:
        server.should_exit = True
        await task
