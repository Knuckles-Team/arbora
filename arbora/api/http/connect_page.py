"""The requests of the page on which a person connects an account (ARBORA-IDENTITY-R059.2).

The person presses "connect", goes to the provider and comes back with an answer. All four
requests come from arbora's own page, from the person themselves. What the provider sends
back is taken only with the cookie of the browser that began, which no script can read.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict
from functools import partial
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from arbora.api.domain.fleet.account_contract import (
    CONNECTED_ACCOUNTS,
    AccountRefused,
    Answer,
)
from arbora.identity.engine import IdentityUnavailable

from .auth import HTTPAuthenticationError
from .routes import caller_session_scope

__all__ = ["CONNECT_CALLBACK", "ConnectPage", "mount_connect_page"]

logger = logging.getLogger(__name__)

#: The page to which the providers send the browser back, each to its own part below it.
CONNECT_CALLBACK = "/auth/connect/callback"
_COOKIE = "arbora_connect_"
_COOKIE_S = 300
_MOST_SENT = 16_384
_LONGEST = 8_192
#: So many names of rights are shown, and none that is longer.
_MOST_SHOWN, _LONGEST_SHOWN = 50, 200
_SERVER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

_NOT_THE_PAGE = "Open this in the web interface of arbora."
_NOT_NOW = (
    "The provider or the secret store does not answer. Nothing was changed, try again."
)
_NO_ADDRESS = (
    "The provider needs an address to come back to. Open arbora on this computer, or "
    "name the address of the web interface in WEBUI_ORIGIN."
)
_UNKNOWN = "No server of this name takes an account."
_NO_SIGN_IN = "The answer does not belong to a sign-in of this browser. Start again."
type _Handler = Callable[[Request], Awaitable[Response]]


async def _sent(request: Request) -> Mapping[str, str]:
    """The short texts of the body; anything else is not there."""
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > _MOST_SENT:
            raise AccountRefused(413, "INVALID_ARGUMENT", "The request is too long.")
    try:
        sent = json.loads(body)
    except ValueError:
        sent = None
    rows = sent if isinstance(sent, dict) else {}
    return {k: v for k, v in rows.items() if isinstance(v, str) and len(v) <= _LONGEST}


def _server_of(sent: Mapping[str, str]) -> str:
    server = sent.get("server", "")
    if _SERVER.fullmatch(server) is None:
        raise AccountRefused(404, "NOT_FOUND", _UNKNOWN)
    return server


def _cookie_name(state: str, redirect: str) -> str:
    """One name for each sign-in, so two at once do not replace each other's cookie."""
    named = _COOKIE + hashlib.sha256(state.encode()).hexdigest()[:16]
    return f"__Host-{named}" if redirect.startswith("https:") else named


def _packed(cookie: str, server: str) -> str:
    return f"{cookie}.{urlsafe_b64encode(server.encode()).decode().rstrip('=')}"


def _unpacked(value: str) -> tuple[str, str]:
    """The secret and the server. A server that somebody else wrote there fits no sign-in."""
    cookie, _, packed = value.partition(".")
    try:
        server = urlsafe_b64decode(packed + "=" * (-len(packed) % 4)).decode()
    except ValueError:
        server = ""
    if not cookie or _SERVER.fullmatch(server) is None:
        raise AccountRefused(403, "STATE_MISMATCH", _NO_SIGN_IN)
    return cookie, server


def _shown(granted: tuple[str, ...]) -> dict[str, Any]:
    """What the provider allows, in its own words; how many more there are."""
    rows = [name[:_LONGEST_SHOWN] for name in granted[:_MOST_SHOWN]]
    return {"allows": rows, "allows_more": len(granted) - len(rows)}


def _answer(result: Mapping[str, Any]) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    return JSONResponse({"ok": True, "result": dict(result)}, headers=headers)


def _error(refused: AccountRefused) -> JSONResponse:
    error = {"code": refused.code, "message": refused.sentence, "source": "arbora"}
    body = {"ok": False, "error": {**error, "retryable": refused.status == 503}}
    headers = {"Cache-Control": "no-store"}
    return JSONResponse(body, status_code=refused.status, headers=headers)


def _guarded(handler: _Handler) -> _Handler:
    """``handler`` with each refusal as its answer; an unknown fault stays a fault."""

    async def answered(request: Request) -> Response:
        try:
            return await handler(request)
        except AccountRefused as refused:
            logger.info("an account was not connected: %s", refused.code)
            return _error(refused)
        except HTTPAuthenticationError as refusal:
            return _error(AccountRefused(401, refusal.code, _NOT_THE_PAGE))

    return answered


class ConnectPage:
    """Begin, finish, state and end of the caller's own account at one server."""

    def __init__(self, *, services: Any, auth: Any) -> None:
        self._services, self._auth = services, auth

    def _accounts(self) -> Any:
        found = (getattr(self._services.runtime, "bindings", None) or {}).get(
            CONNECTED_ACCOUNTS
        )
        if found is None:
            raise AccountRefused(503, "UNAVAILABLE", _NOT_NOW)
        return found

    async def _person(self, request: Request) -> Any:
        """The person themselves, from arbora's own page: no program and no agent."""
        try:
            caller = await self._auth.authenticate(request)
        except IdentityUnavailable:
            raise AccountRefused(503, "UNAVAILABLE", _NOT_NOW) from None
        if not self._auth.is_page_request(request, caller):
            raise AccountRefused(403, "POLICY_DENIED", _NOT_THE_PAGE)
        return caller

    async def _as(self, caller: Any, act: str, *given: Any) -> Any:
        """One act on the caller's own account; it blocks, so it runs in a thread."""
        act_of = getattr(self._accounts(), act)
        with caller_session_scope(caller):
            return await asyncio.to_thread(
                partial(act_of, caller.session.actor, *given)
            )

    def _way_back(self, request: Request) -> str:
        """Where the provider sends the browser: the page that this very browser shows."""
        from arbora.identity.ports import web_page_origin
        from arbora.security import anonymous

        if anonymous.enabled():
            host = request.headers.get("host", "")
            name = urlsplit(f"//{host}").hostname or ""
            local = name == "localhost" or anonymous.loopback(name)
            origin = f"http://{host}" if local else ""
        else:
            origin = web_page_origin(self._services.config)
        if not origin:
            raise AccountRefused(409, "PROVIDER_NOT_USABLE", _NO_ADDRESS)
        return origin + CONNECT_CALLBACK

    async def begin(self, request: Request) -> Response:
        caller = await self._person(request)
        server = _server_of(await _sent(request))
        redirect = self._way_back(request)
        begun = await self._as(caller, "begin", server, redirect)
        answer = _answer({"address": begun.address})
        answer.set_cookie(
            _cookie_name(begun.state, redirect),
            _packed(begun.cookie, server),
            max_age=_COOKIE_S,
            secure=redirect.startswith("https:"),
            httponly=True,
            # ``lax``: the provider sends the browser back from another site.
            samesite="lax",
        )
        return answer

    async def finish(self, request: Request) -> Response:
        caller = await self._person(request)
        sent = await _sent(request)
        redirect = self._way_back(request)
        state = sent.get("state", "")
        name = _cookie_name(state, redirect)
        cookie, server = _unpacked(request.cookies.get(name, ""))
        # An error of the provider ends the sign-in, also beside a code.
        code = "" if "error" in sent else sent.get("code", "")
        back = Answer(state, code, sent.get("iss"), sent.get("way", ""))
        granted = await self._as(caller, "finish", server, back, cookie)
        done = {"server": server, "state": "connected", **_shown(granted)}
        answer = _answer(done)
        secure = redirect.startswith("https:")
        answer.delete_cookie(name, secure=secure, httponly=True, samesite="lax")
        return answer

    async def standing(self, request: Request) -> Response:
        caller = await self._person(request)
        server = _server_of(await _sent(request))
        state = await self._as(caller, "standing", server)
        granted = await self._as(caller, "granted", server)
        return _answer({"server": server, "state": state.value, **_shown(granted)})

    async def end(self, request: Request) -> Response:
        caller = await self._person(request)
        server = _server_of(await _sent(request))
        ended = await self._as(caller, "take_back", server)
        return _answer({"server": server, **asdict(ended)})

    def mount(self, app: FastAPI) -> None:
        for name, handler in (
            ("begin", self.begin),
            ("finish", self.finish),
            ("state", self.standing),
            ("end", self.end),
        ):
            app.add_api_route(
                f"/console/connect/{name}",
                _guarded(handler),
                methods=["POST"],
                include_in_schema=False,
            )


def mount_connect_page(app: FastAPI, **parts: Any) -> None:
    """The page's requests below ``app``."""
    ConnectPage(**parts).mount(app)
