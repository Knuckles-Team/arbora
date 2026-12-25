"""Clients of a configuration that arbora did not write, judged like its own (R101.49).

The harness hands over an ``mcpServers`` mapping or a client configuration file. fastmcp
opens those servers with an HTTP client of its own, which asks nobody whether arbora may
reach the address. Here each of their HTTP transports gets arbora's client.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from functools import partial
from typing import Any

from fastmcp.client.auth import BearerAuth
from fastmcp.client.transports import SSETransport, StreamableHttpTransport
from fastmcp.mcp_config import (
    MCPConfig,
    RemoteMCPServer,
    TransformingRemoteMCPServer,
)
from pydantic import PrivateAttr

from arbora.fleet.external_transport import checked_client_factory
from arbora.fleet.listener_key import ListenerKeyAuth
from arbora.fleet.reachable_address import require_resolved

__all__ = ["judge_transport", "judged_config"]

_NO_SIGN_IN = (
    "a client configuration can sign in with a fixed token only; register the server "
    'with fleet.server.register and auth kind "oauth", and each person signs in at it'
)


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
