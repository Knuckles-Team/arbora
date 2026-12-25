"""Clients of a configuration that arbora did not write, judged like its own (R101.49).

The harness hands over an ``mcpServers`` mapping or a client configuration file. fastmcp
opens those servers with an HTTP client of its own, which asks nobody whether arbora may
reach the address. Here each of their HTTP transports gets arbora's client.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Collection, Iterator
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from typing import Any

from fastmcp.client.auth import BearerAuth
from fastmcp.client.transports import SSETransport, StreamableHttpTransport
from fastmcp.mcp_config import (
    MCPConfig,
    RemoteMCPServer,
    TransformingRemoteMCPServer,
)
from pydantic import PrivateAttr, ValidationError

from arbora.fleet.external_transport import checked_client_factory
from arbora.fleet.listener_key import ListenerKeyAuth
from arbora.fleet.reachable_address import (
    AddressRefused,
    address_fault,
    require_resolved,
)

__all__ = ["judge_session", "judge_transport", "judged_config", "unquoted"]

_NO_SIGN_IN = "a client configuration can sign in with a fixed token only"


#: Fields of ``mcpServers`` whose names arbora can repeat; any other name may be a secret.
_FIELDS = frozenset(
    "mcpServers url transport headers auth command args env cwd timeout tools "
    "include_tags exclude_tags sse_read_timeout verify".split()
)


def _where(fault: ValidationError) -> str:
    """The place that a fault names best, without a name that the caller chose.

    A server is tried as each of its kinds, so a field that one kind misses says little.
    """
    places = fault.errors(include_input=False, include_url=False, include_context=False)
    known: list[list[str]] = [
        [str(step) for step in place["loc"] if step in _FIELDS]
        for place in places
        if place["type"] != "missing"
    ]
    known.sort(key=len)
    return ".".join(known[-1]) if known else "mcpServers"


@contextmanager
def unquoted() -> Iterator[None]:
    """A configuration that can not be read is refused without a word of its content."""
    try:
        yield
    except ValidationError as fault:
        text = f"the client configuration is not valid at {_where(fault)}"
        raise ValueError(text) from None
    except ValueError:
        text = (
            "the client configuration can not be read: check that it is JSON and that "
            "each environment variable in it is set"
        )
        raise ValueError(text) from None


def _headers_of(auth: Any) -> dict[str, str]:
    """What a declared sign-in sends; the client of arbora's transport takes no other kind."""
    if auth is None:
        return {}
    if isinstance(auth, BearerAuth):
        return {"Authorization": f"Bearer {auth.token.get_secret_value()}"}
    raise ValueError(_NO_SIGN_IN)


def judge_transport(transport: Any, *, factory: Any, config: Any) -> Any:
    """``transport`` over arbora's own HTTP client; one without HTTP stays as it is."""
    if isinstance(transport, SSETransport | StreamableHttpTransport):
        transport.headers = {**transport.headers, **_headers_of(transport.auth)}
        # The client of the factory is of the local HTTP library, and so is its auth.
        own: Any = ListenerKeyAuth(None, config)
        transport.auth = own
        transport.httpx_client_factory = factory
    return transport


def judge_session(transport: Any, url: str, hosts: Collection[str]) -> None:
    """Refuse an address that arbora may not reach, now and before each connection.

    Raises:
        AddressRefused: the address itself says that arbora may not reach it.
    """
    if address_fault(url, hosts):
        raise AddressRefused
    transport.connect_session = partial(
        _resolved_session, transport.connect_session, url, hosts
    )


@asynccontextmanager
async def _resolved_session(
    connect: Any, url: str, hosts: Collection[str], **options: Any
) -> AsyncIterator[Any]:
    await require_resolved(url, hosts)
    async with connect(**options) as session:
        yield session


class _Judged(RemoteMCPServer):
    _judge: Callable[[Any], Any] = PrivateAttr()

    def to_transport(self) -> Any:
        return self._judge(super().to_transport())


class _JudgedTransforming(TransformingRemoteMCPServer, _Judged):
    """One with tool transforms; the transport beneath them is the judged one."""


async def judged_config(
    target: dict[str, Any], *, hosts_of: Callable[[str], Collection[str]], config: Any
) -> MCPConfig:
    """``target`` whose every HTTP server is judged now and again at each request."""
    with unquoted():
        declared = MCPConfig.from_dict(target)
    for name, server in declared.mcpServers.items():
        if isinstance(server, RemoteMCPServer):
            hosts = hosts_of(server.url)
            await require_resolved(server.url, hosts)
            declared.mcpServers[name] = _judged(server, hosts, config)
    return declared


def _judged(server: RemoteMCPServer, hosts: Collection[str], config: Any) -> _Judged:
    kind = {True: _JudgedTransforming, False: _Judged}[
        isinstance(server, TransformingRemoteMCPServer)
    ]
    judged = kind.model_construct(**dict(server))
    judged._judge = partial(
        judge_transport, factory=checked_client_factory(hosts), config=config
    )
    return judged
