"""The key that a connector asks of everybody who calls it (ARBORA-FLEET-R101.48).

Whoever starts a connector on a network port can give it a key in its environment. The
connector then answers 401 to every request without that key. The entry of the fleet file
names the setting that holds the key, ``listener_key_ref``. arbora reads the value when it
opens a connection and puts it into the header of the requests to that address, and to no
other. The key is no identity: sign-in, scopes, confirmation and approval stay as they are.

The value stays in the object of the one connection. A refused key is noted for the server
and nothing more is sent to it, until the setting holds another key or an administrator
enables the server again.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any, Final

import httpx
from scion_sdk.mcp.listener_key import LISTENER_KEY_HEADER, LISTENER_KEY_REFUSED

from arbora.core.settings import RuntimeConfig
from arbora.fleet.declared_addresses import same_server, undeclared_inputs
from arbora.fleet.server_registry import ServerRegistration, registry_view

__all__ = [
    "KEY_UNAVAILABLE",
    "ListenerKeyAuth",
    "ListenerKeyRefused",
    "key_refused",
    "key_refusal",
    "names_key_refusal",
    "read_named_key",
    "require_key_accepted",
    "take_replaced_key",
]

logger = logging.getLogger(__name__)

#: The named setting gives no value; nothing was sent to the server.
KEY_UNAVAILABLE: Final = "LISTENER_KEY_UNAVAILABLE"
#: The refusal of the connector is a short text; a longer 401 is another one.
_LONGEST_REFUSAL = 1024


class ListenerKeyRefused(RuntimeError):
    """The connector refuses the key, or there is none to send. It never holds the key."""

    def __init__(self, server: str, code: str) -> None:
        super().__init__(f"{code}: the listener key of {server} is missing or wrong")
        self.server = server
        self.code = code
        #: No new try changes it. A setting without a value may get one.
        self.final = code == LISTENER_KEY_REFUSED


def _noted(server: str) -> str:
    view = registry_view()
    return view.listener_keys.get(server, "") if view is not None else ""


def _note(server: str, code: str) -> ListenerKeyRefused:
    """Keep the code for the status and for every later use; the log gets it once."""
    view = registry_view()
    if view is not None and view.listener_keys.get(server) != code:
        view.listener_keys[server] = code
        logger.error("%s: the listener key is missing or wrong (%s)", server, code)
    return ListenerKeyRefused(server, code)


def _digest(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()


def _note_refused(server: str, key: str) -> None:
    """Note the refusal with the digest of the key that was sent, never the key."""
    _note(server, LISTENER_KEY_REFUSED)
    view = registry_view()
    if view is not None:
        view.refused_keys[server] = _digest(key)


def take_replaced_key(server: str, config: RuntimeConfig) -> bool:
    """Whether the setting holds another key than the refused one; the server may be
    asked once more then. It reads the setting, which may be a remote store."""
    view = registry_view()
    found = view.get(server) if view is not None else None
    if view is None or found is None or not found.listener_key_ref:
        return False
    try:
        now = _digest(_read_key(found, config))
    except Exception:  # still no new key
        logger.debug("%s: the listener key is not readable", server, exc_info=True)
        return False
    if now == view.refused_keys.get(server):
        return False
    view.listener_keys.pop(server, None)
    return True


def key_refusal(server: str) -> str:
    """Why the listener key does not open this server, in words; else empty."""
    code = _noted(server)
    return str(ListenerKeyRefused(server, code)) if code else ""


def key_refused(server: str) -> bool:
    """Whether the server refused the key; a new try needs a person."""
    return _noted(server) == LISTENER_KEY_REFUSED


def require_key_accepted(server: str) -> None:
    """Refuse a server that has refused the key, before anything is sent to it."""
    if key_refused(server):
        raise ListenerKeyRefused(server, LISTENER_KEY_REFUSED)


def names_key_refusal[**P, T](
    connect: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]:
    """``connect(self, server, ...)`` that names a refused key as the cause of a failure.

    The MCP library reports the 401 as a failed request without its reason.
    """

    @functools.wraps(connect)
    async def named(*args: P.args, **kwargs: P.kwargs) -> T:
        server = str(kwargs.get("server_name") or args[1])
        require_key_accepted(server)
        try:
            return await connect(*args, **kwargs)
        except Exception as exc:
            code = _noted(server)
            if code:
                raise ListenerKeyRefused(server, code) from exc
            raise

    return named


def _registered_at(url: str) -> ServerRegistration | None:
    """The server that the registry holds at this address, first one that names a key."""
    view = registry_view()
    held = view.snapshot() if view is not None else ()
    found = [item for item in held if item.url and same_server(url, item.url)]
    found.sort(key=lambda item: not item.listener_key_ref)
    return found[0] if found else None


def _read_key(registration: ServerRegistration, config: RuntimeConfig) -> str:
    return read_named_key(registration, registration.listener_key_ref, config)


def read_named_key(
    registration: ServerRegistration, reference: str, config: RuntimeConfig
) -> str:
    """The value of the setting; only the deployment's fleet file can name one."""
    from arbora.fleet.child_transport import resolve_runtime_value

    if undeclared_inputs(registration.child_config()):
        raise RuntimeError("the fleet file does not give this setting to the server")
    key = resolve_runtime_value(reference, sensitive=True, config=config)
    if not (key and key.isascii()):
        raise RuntimeError("the setting holds no usable key")
    return key


async def _is_key_refusal(response: Any) -> bool:
    """Whether this is the typed 401 of the listener, not one of the sign-in."""
    size = str(response.headers.get("content-length") or "")
    if response.status_code != 401 or not size.isdigit():
        return False
    if int(size) > _LONGEST_REFUSAL:
        return False
    return LISTENER_KEY_REFUSED.encode() in await response.aread()


def _note_sign_in(found: ServerRegistration | None, response: Any) -> None:
    """Keep that a pending server, which gets no login, wants one (ARBORA-FLEET-R101.61)."""
    view = registry_view()
    if found is None or found.kind != "pending" or view is None:
        return
    if response.status_code == 401:
        view.asks_for_a_sign_in.add(found.name)


class ListenerKeyAuth(httpx.Auth):
    """Adds the key of the addressed server, then the login that arbora sends there."""

    def __init__(self, login: httpx.Auth | None, config: RuntimeConfig) -> None:
        #: What arbora signs in with there, or ``None``.
        self.login = login
        self._config = config
        self._keys: dict[str, str] = {}

    @property
    def private_hosts(self) -> tuple[str, ...]:
        """The private hosts that the operator named for all connectors."""
        return tuple(self._config.mcp_http_allowed_private_hosts)

    async def _add_key(self, request: Any, found: ServerRegistration | None) -> None:
        request.headers.pop(LISTENER_KEY_HEADER, None)
        if found is None:
            return
        require_key_accepted(found.name)
        if found.listener_key_ref:
            request.headers[LISTENER_KEY_HEADER] = await self._key(found)

    async def _key(self, found: ServerRegistration) -> str:
        """The key for this connection; read once, because the store may be remote."""
        if found.name not in self._keys:
            try:
                key = await asyncio.to_thread(_read_key, found, self._config)
            except Exception:
                logger.warning("%s: no listener key", found.name, exc_info=True)
                raise _note(found.name, KEY_UNAVAILABLE) from None
            self._keys[found.name] = key
            self._accept(found.name)
        return self._keys[found.name]

    @staticmethod
    def _accept(server: str) -> None:
        """The setting has a value again."""
        view = registry_view()
        if view is not None and _noted(server) == KEY_UNAVAILABLE:
            view.listener_keys.pop(server, None)

    async def async_auth_flow(self, request: Any) -> AsyncGenerator[Any, Any]:
        found = _registered_at(str(request.url))
        await self._add_key(request, found)
        flow = (self.login or httpx.Auth()).async_auth_flow(request)
        try:
            outgoing = await anext(flow)
            while True:
                response = yield outgoing
                if found is not None and await _is_key_refusal(response):
                    _note_refused(found.name, self._keys.get(found.name, ""))
                    return  # a new login changes nothing
                _note_sign_in(found, response)
                outgoing = await flow.asend(response)
        except StopAsyncIteration:  # the login has nothing more to send
            return
        finally:
            await flow.aclose()

    def auth_flow(self, request: Any) -> Any:
        # The flow drives only asynchronously, so the sync path refuses: the
        # raise lands on the first drive of httpx's sync_auth_flow, exactly
        # where a refusing generator would raise, without a dead yield.
        raise RuntimeError("the connection to a connector is asynchronous")
