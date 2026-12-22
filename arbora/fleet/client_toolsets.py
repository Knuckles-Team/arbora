"""arbora's MCP client surface for the harness: client toolsets and sessions.

CONCEPT:ARBORA-HOST.harness.host-bindings

meristem carries no MCP client. When it needs a toolset bound to one
fleet endpoint, the toolsets a client configuration file declares, or one
``list_tools``/``call_tool`` session, it asks the host port
(``meristem.host_ports``); arbora answers through these builders,
attaching its own outbound service credential and TLS policy.
"""

from __future__ import annotations

import contextlib
import functools
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from arbora.core.settings import RuntimeConfig

DEFAULT_MCP_TIMEOUT = 60.0


def _service_auth(config: RuntimeConfig) -> Any:
    from arbora.security.client_credentials import child_auth

    return child_auth(None, config)


def _http_client_factory(trust: Any, default_timeout: float) -> Any:
    """An httpx client factory closing over the resolved TLS policy and timeout."""
    from arbora.core.transport import create_async_http_client

    def factory(
        headers: dict[str, str] | None = None,
        timeout: Any | None = None,
        auth: Any | None = None,
        **_forward_compat: Any,
    ) -> Any:
        # The credential goes to the named address only, whatever the client asks for.
        return create_async_http_client(
            headers=headers,
            auth=auth,
            timeout=_local_timeout(timeout, default_timeout),
            follow_redirects=False,
            **trust.httpx_kwargs(),
        )

    return factory


def connector_transport(target: Any, *, pinned: bool = False) -> Any:
    """``target`` as a transport that follows no redirect, when it is a remote URL.

    A connector call carries an arbora credential, which is for the registered address
    alone. ``pinned`` also binds the connection to the checked address of a taken-over
    connector (ARBORA-FLEET-R101.19).
    """
    if not isinstance(target, str) or not target.startswith(("http://", "https://")):
        return target
    from fastmcp.client.transports import SSETransport, StreamableHttpTransport

    from arbora.fleet.pinned_connection import pinned_client

    sse = target.rstrip("/").lower().endswith("/sse")
    kind = SSETransport if sse else StreamableHttpTransport
    factory = pinned_client if pinned else _direct_client
    return kind(target, httpx_client_factory=factory)


def _direct_client(
    headers: Any = None, timeout: Any = None, auth: Any = None, **_ignored: Any
) -> Any:
    """The MCP client's own HTTP client without redirects."""
    from mcp.shared._httpx_utils import create_mcp_http_client

    client = create_mcp_http_client(headers=headers, timeout=timeout, auth=auth)
    client.follow_redirects = False
    return client


def _local_timeout(value: Any, default_timeout: float) -> Any:
    """Rebuild any timeout-shaped value as this process's ``httpx.Timeout``.

    fastmcp's transport hands its own (vendored ``httpx2``) ``Timeout``; httpx
    only special-cases its own class, so a foreign instance is rebuilt from its
    ``connect``/``read``/``write``/``pool`` fields.
    """
    import httpx

    if value is None:
        return httpx.Timeout(default_timeout)
    if isinstance(value, httpx.Timeout | int | float | tuple):
        return httpx.Timeout(value)
    fields = ("connect", "read", "write", "pool")
    if all(hasattr(value, name) for name in fields):
        return httpx.Timeout(**{name: getattr(value, name) for name in fields})
    raise TypeError(f"unsupported MCP client timeout type: {type(value)!r}")


def build_url_toolset(
    url: str,
    toolset_id: str | None = None,
    timeout: float = DEFAULT_MCP_TIMEOUT,
    *,
    config: RuntimeConfig,
) -> Any:
    """One ``MCPToolset`` bound to ``url`` with arbora's outbound credential.

    A ``/sse`` URL selects the SSE transport; any other URL streamable HTTP.
    """
    from pydantic_ai.mcp import MCPToolset, SSETransport, StreamableHttpTransport

    from arbora.core.httpx_boundary import coerce_httpx2_auth
    from arbora.core.transport import resolve_configured_tls_profile
    from arbora.fleet.protocol_compat import force_legacy_protocol_mode

    trust = resolve_configured_tls_profile("mcp")
    try:
        auth = _toolset_auth(url, config)
        if str(url).rstrip("/").lower().endswith("/sse"):
            transport: Any = SSETransport(
                url,
                auth=coerce_httpx2_auth(auth),
                httpx_client_factory=_http_client_factory(trust, timeout),
            )
        else:
            transport = StreamableHttpTransport(
                url,
                auth=auth,
                httpx_client_factory=_http_client_factory(trust, timeout),
            )
        toolset = (
            MCPToolset(transport, id=toolset_id)
            if toolset_id
            else MCPToolset(transport)
        )
        return force_legacy_protocol_mode(toolset)
    finally:
        trust.cleanup()


def load_config_toolsets(config_path: Path) -> list[Any]:
    """The toolsets a client configuration file (``mcpServers``) declares."""
    from pydantic_ai.mcp import load_mcp_toolsets

    from arbora.fleet.protocol_compat import force_legacy_protocol_mode

    return list(force_legacy_protocol_mode(load_mcp_toolsets(Path(config_path))))


class _HostToolClient:
    """A fastmcp client session that reports tool errors as ``HostToolError``."""

    def __init__(self, client: Any, server: str = "") -> None:
        self._client = client
        self._server = server

    async def list_tools(self) -> list[Any]:
        return list(await self._client.list_tools())

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any
    ) -> Any:
        from fastmcp.exceptions import ToolError
        from meristem.host_ports import HostToolError

        self._require_unattended(name, HostToolError)
        try:
            return await self._client.call_tool(name, arguments or {}, **kwargs)
        except ToolError as exc:
            raise HostToolError(str(exc)) from exc

    def _require_unattended(self, name: str, refusal: type[Exception]) -> None:
        """A direct toolset call carries no approval, so an attended-only tool refuses."""
        from arbora.fleet.server_class import call_needs_approval

        if self._server and call_needs_approval(self._server, name):
            raise refusal("this tool needs approval for each call")

    async def read_resource(self, uri: str) -> list[Any]:
        return list(await self._client.read_resource(uri))


def _registered_name(policy: Any) -> str:
    """The registered name of an external target, or empty for any other."""
    return policy.registration.name if policy.registration is not None else ""


def _refuse_external_toolset(policy: Any) -> None:
    """A toolset hands every tool to a model with no per-call approval.

    An external server is reached through ``fleet.call`` and its approved plan.
    """
    from arbora.fleet.server_class import ServerClassConflict

    if policy.untrusted:
        raise ServerClassConflict(
            "toolset", "an unproven server is reached through fleet.call"
        )


def _toolset_auth(url: str, config: RuntimeConfig) -> Any:
    """The service credential of a toolset URL.

    It goes only to arbora's own door or a registered connector; any other URL
    gets none (ARBORA-FLEET-R101.5).
    """
    from arbora.fleet.server_class import policy_for_url

    policy = policy_for_url(url)
    _refuse_external_toolset(policy)
    return {True: _service_auth, False: _no_auth}[policy.sends_arbora_credentials](
        config
    )


def _target_policy(target: Any) -> Any:
    """The class of a URL target, decided before any connection opens.

    A pending server is refused here, before any connection or credential.
    """
    from arbora.fleet.server_class import policy_for_url

    url = isinstance(target, str) and target.startswith(("http://", "https://"))
    policy = {True: policy_for_url, False: _launched_policy}[url](target)
    _require_toolset_policy(policy)
    return policy


def _require_toolset_policy(policy: Any) -> None:
    from arbora.fleet.server_class import ServerClassConflict

    if not policy.callable:
        raise ServerClassConflict("toolset", "a pending server is not callable")
    if policy.taken_over:
        _refuse_external_toolset(policy)


def _launched_policy(_target: Any) -> Any:
    from arbora.fleet.server_class import ConnectionPolicy, ServerClass

    return ConnectionPolicy(ServerClass.CONNECTOR)


async def _admit_launched(target: Any, client: Any, policy: Any) -> None:
    """Pass the one gate, unless ``target`` is an in-process server (not a launched connector).

    An external server passes the class check instead of the release gate.
    """
    if isinstance(target, str | dict):
        from arbora.fleet.release_gate import admit_connection

        # Before any tool call (ARBORA-HOST-R037.3).
        await admit_connection(client, "toolset", policy)


def _service_credential(target: Any, policy: Any, config: RuntimeConfig) -> Any:
    """The service credential of a URL target; only a connector or arbora's own door gets one."""
    sends = policy.sends_arbora_credentials and isinstance(target, str)
    return {True: _http_service_auth, False: _no_auth}[sends](target, config)


def _no_auth(*_ignored: Any) -> Any:
    return None


def _http_service_auth(target: str, config: RuntimeConfig) -> Any:
    from arbora.core.httpx_boundary import coerce_httpx2_auth

    http = target.startswith(("http://", "https://"))
    return coerce_httpx2_auth(_service_auth(config)) if http else None


@contextlib.asynccontextmanager
async def _client_for(
    target: Any, policy: Any, config: RuntimeConfig, timeout: float | None
) -> AsyncIterator[Any]:
    """The client of the target's class: a registered external server opens through its own transport."""
    from fastmcp import Client

    from arbora.fleet.external_transport import external_transport

    registration = (
        policy.registration if policy.server_class.value == "external" else None
    )
    scope = {True: external_transport, False: _plain_transport}[
        registration is not None
    ]
    async with scope(registration or target, config=config) as transport:
        auth = _service_credential(target, policy, config)
        async with Client(transport, timeout=timeout, auth=auth) as client:
            # release-gate: covered by arbora.fleet.client_toolsets._admit_launched
            await _admit_launched(target, client, policy)
            yield client


@contextlib.asynccontextmanager
async def _plain_transport(target: Any, *, config: RuntimeConfig) -> AsyncIterator[Any]:
    yield connector_transport(target, pinned=_is_taken_over(target))


def _is_taken_over(target: Any) -> bool:
    from arbora.fleet.server_class import policy_for_url

    return isinstance(target, str) and policy_for_url(target).taken_over


@contextlib.asynccontextmanager
async def open_tool_client(
    target: Any, *, config: RuntimeConfig, timeout: float | None = None
) -> AsyncIterator[_HostToolClient]:
    """Open one tool-client session on ``target``.

    ``target`` is a URL, an ``mcpServers`` mapping, or an in-process server.
    A bare HTTP(S) URL carries arbora's outbound service credential only when
    the registry holds it as a connector or it is arbora's own door.
    """
    policy = _target_policy(target)
    async with _client_for(target, policy, config, timeout) as client:
        yield _HostToolClient(client, _registered_name(policy))


def remote_toolset_provider(config: RuntimeConfig) -> Any:
    """The ``RemoteToolsetProvider`` arbora registers with the harness."""
    from meristem.host_ports import RemoteToolsetProvider

    return RemoteToolsetProvider(
        build_url_toolset=functools.partial(build_url_toolset, config=config),
        load_config_toolsets=load_config_toolsets,
    )


__all__ = [
    "build_url_toolset",
    "load_config_toolsets",
    "open_tool_client",
    "remote_toolset_provider",
]
