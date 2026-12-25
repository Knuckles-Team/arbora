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


async def _asked_call(_ctx: Any, call_tool: Any, name: str, arguments: Any) -> Any:
    """One remote tool call of a run, asked for first (ARBORA-OPS-R021.4.5.1.2.1)."""
    from arbora.agent_runs import require_run_effect

    await require_run_effect()
    return await call_tool(name, arguments)


def _service_auth(config: RuntimeConfig) -> Any:
    from arbora.fleet.listener_key import ListenerKeyAuth
    from arbora.security.client_credentials import child_auth

    return ListenerKeyAuth(child_auth(None, config), config)


def _named_hosts(policy: Any, config: RuntimeConfig) -> tuple[str, ...]:
    """The private hosts that the operator named for this server (ARBORA-FLEET-R101.49)."""
    own = getattr(policy.registration, "allowed_private_hosts", ())
    return (*config.mcp_http_allowed_private_hosts, *own)


def _http_client_factory(
    trust: Any, default_timeout: float, hosts: tuple[str, ...]
) -> Any:
    """An httpx client factory closing over the resolved TLS policy and timeout.

    Each request goes only to an address that was judged for it; ``hosts`` are the named
    private ones.
    """
    from arbora.core.transport import create_async_http_client, refuse_proxy

    refuse_proxy(trust.httpx_kwargs())

    def factory(
        headers: dict[str, str] | None = None,
        timeout: Any | None = None,
        auth: Any | None = None,
        **_ignored: Any,
    ) -> Any:
        return create_async_http_client(
            headers=headers,
            auth=auth,
            timeout=_local_timeout(timeout, default_timeout),
            # Never: another port of the host would get the headers and the key.
            follow_redirects=False,
            pin_egress=True,
            allowed_private_hosts=hosts,
            **trust.httpx_kwargs(),
        )

    return factory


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

    from arbora.core.transport import resolve_configured_tls_profile
    from arbora.fleet.protocol_compat import force_legacy_protocol_mode
    from arbora.fleet.server_class import policy_for_url

    trust = resolve_configured_tls_profile("mcp")
    try:
        policy = policy_for_url(url)
        auth = _toolset_auth(policy, config)
        client = _http_client_factory(trust, timeout, _named_hosts(policy, config))
        if str(url).rstrip("/").lower().endswith("/sse"):
            transport: Any = SSETransport(
                url,
                auth=auth,
                httpx_client_factory=client,
            )
        else:
            transport = StreamableHttpTransport(
                url,
                auth=auth,
                httpx_client_factory=client,
            )
        toolset = (
            MCPToolset(transport, id=toolset_id, process_tool_call=_asked_call)
            if toolset_id
            else MCPToolset(transport, process_tool_call=_asked_call)
        )
        return _served_by_the_fleet(force_legacy_protocol_mode(toolset), policy)
    finally:
        trust.cleanup()


def _served_by_the_fleet(toolset: Any, policy: Any) -> Any:
    """``toolset`` without the tools that the fleet file switches off for this server."""
    from arbora.fleet.client_config import only_served

    if policy.registration is None:
        return toolset
    return only_served(toolset, _fleet_rule(policy))


def _fleet_rule(policy: Any) -> Any:
    """What the fleet file says of the tools behind a URL; all of an unregistered one."""
    from arbora.fleet.client_config import served_in

    known = policy.registration
    return served_in({} if known is None else {known.name: known.child_config()})


def _session_rule(target: Any, policy: Any) -> Any:
    """What the configuration that names the session's servers says of their tools."""
    from arbora.fleet.client_config import served_in

    return served_in(target) if isinstance(target, dict) else _fleet_rule(policy)


def _asking(toolsets: list[Any]) -> list[Any]:
    """``toolsets`` whose every call first asks whether the run may still act."""
    for toolset in toolsets:
        toolset.apply(_ask_first)
    return toolsets


def load_config_toolsets(config_path: Path, *, config: RuntimeConfig) -> list[Any]:
    """The toolsets a client configuration file (``mcpServers``) declares."""
    from pydantic_ai.mcp import load_mcp_toolsets

    from arbora.fleet.client_config import served_of_file, unquoted, without_the_off
    from arbora.fleet.protocol_compat import force_legacy_protocol_mode

    with unquoted():
        declared = load_mcp_toolsets(Path(config_path))
    loaded = list(force_legacy_protocol_mode(declared))
    rules = served_of_file(Path(config_path).read_bytes())
    return without_the_off(_asking(_judged_toolsets(loaded, config)), rules)


def _judged_toolsets(toolsets: list[Any], config: RuntimeConfig) -> list[Any]:
    """Every server of the file goes through the same HTTP client as a toolset of a URL."""
    from arbora.core.transport import resolve_configured_tls_profile

    trust = resolve_configured_tls_profile("mcp")
    try:
        for toolset in toolsets:
            toolset.apply(functools.partial(_judge_toolset, trust=trust, config=config))
    finally:
        trust.cleanup()
    return toolsets


def _judge_toolset(toolset: Any, *, trust: Any, config: RuntimeConfig) -> None:
    from arbora.fleet.client_config import judge_session, judge_transport

    transport = toolset.client.transport
    url = getattr(transport, "url", "")
    if url:
        hosts = _hosts_of(url, config)
        factory = _http_client_factory(trust, DEFAULT_MCP_TIMEOUT, hosts)
        judge_transport(transport, factory=factory, config=config)
        judge_session(transport, url, hosts)


def _hosts_of(url: str, config: RuntimeConfig) -> tuple[str, ...]:
    from arbora.fleet.server_class import policy_for_url

    return _named_hosts(policy_for_url(url), config)


def _ask_first(toolset: Any) -> None:
    """Set the hook on one server's toolset; a configuration file can declare none."""
    toolset.process_tool_call = _asked_call


class _HostToolClient:
    """A fastmcp client session that reports tool errors as ``HostToolError``."""

    def __init__(self, client: Any, server: str = "", serves: Any = bool) -> None:
        self._client = client
        self._server = server
        self._serves = serves

    async def list_tools(self) -> list[Any]:
        listed = await self._client.list_tools()
        return list(filter(lambda tool: self._serves(tool.name), listed))

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any
    ) -> Any:
        from fastmcp.exceptions import ToolError
        from meristem.host_ports import HostToolError

        self._require_served(name, HostToolError)
        self._require_unattended(name, HostToolError)
        from arbora.agent_runs import require_run_effect
        from arbora.fleet.child_send import send_to_child

        await require_run_effect()
        try:
            return await send_to_child(
                self._client, name, arguments or {}, self._serves, **kwargs
            )
        except ToolError as exc:
            raise HostToolError(str(exc)) from exc

    def _require_served(self, name: str, refusal: type[Exception]) -> None:
        """Refuse a tool that the deployment switched off."""
        from arbora.fleet.child_send import SWITCHED_OFF

        if not self._serves(name):
            raise refusal(SWITCHED_OFF)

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
    from arbora.fleet.server_class import ServerClass, ServerClassConflict

    if policy.server_class is ServerClass.EXTERNAL:
        raise ServerClassConflict(
            "toolset", "an external server is reached through fleet.call"
        )


def _toolset_auth(policy: Any, config: RuntimeConfig) -> Any:
    """The service credential of a toolset URL.

    It goes only to arbora's own door or a registered connector; any other URL
    gets none (ARBORA-FLEET-R101.5).
    """
    _refuse_external_toolset(policy)
    return {True: _service_auth, False: _no_auth}[policy.sends_arbora_credentials](
        config
    )


def _target_policy(target: Any) -> Any:
    """The class of a URL target, decided before any connection opens.

    A pending server is refused here, before any connection or credential.
    """
    from arbora.fleet.server_class import ServerClassConflict, policy_for_url

    policy = {True: policy_for_url, False: _launched_policy}[_is_url(target)](target)
    if not policy.callable:
        raise ServerClassConflict("toolset", "a pending server is not callable")
    return policy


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
    # The client of a URL is of the local HTTP library, and so is its auth.
    return _service_auth(config) if _is_url(target) else None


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
    own = _own_transport(target, _named_hosts(policy, config))
    scope: Any = {True: external_transport, False: own}[registration is not None]
    async with scope(registration or target, config=config) as transport:
        auth = _service_credential(target, policy, config)
        async with Client(transport, timeout=timeout, auth=auth) as client:
            # release-gate: covered by arbora.fleet.client_toolsets._admit_launched
            await _admit_launched(target, client, policy)
            yield client


def _own_transport(target: Any, hosts: tuple[str, ...]) -> Any:
    """How a target that is no registered external server is opened."""
    if _is_url(target):
        return functools.partial(_judged_transport, hosts=hosts)
    return {True: _judged_mapping, False: _plain_transport}[isinstance(target, dict)]


@contextlib.asynccontextmanager
async def _judged_mapping(
    target: dict[str, Any], *, config: RuntimeConfig
) -> AsyncIterator[Any]:
    from arbora.fleet.client_config import judged_config

    hosts_of = functools.partial(_hosts_of, config=config)
    yield await judged_config(target, hosts_of=hosts_of, config=config)


@contextlib.asynccontextmanager
async def _plain_transport(target: Any, *, config: RuntimeConfig) -> AsyncIterator[Any]:
    yield target


@contextlib.asynccontextmanager
async def _judged_transport(
    target: str, *, config: RuntimeConfig, hosts: tuple[str, ...]
) -> AsyncIterator[Any]:
    """A URL over the client that judges the address of each request."""
    from arbora.fleet.external_transport import checked_http_transport
    from arbora.fleet.reachable_address import require_resolved

    await require_resolved(target, hosts)
    sse = target.rstrip("/").lower().endswith("/sse")
    yield checked_http_transport(
        target, sse=sse, headers=None, hosts=hosts, config=config
    )


def _is_url(target: Any) -> bool:
    return isinstance(target, str) and target.startswith(("http://", "https://"))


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
    serves = _session_rule(target, policy)
    async with _client_for(target, policy, config, timeout) as client:
        yield _HostToolClient(client, _registered_name(policy), serves)


def remote_toolset_provider(config: RuntimeConfig) -> Any:
    """The ``RemoteToolsetProvider`` arbora registers with the harness."""
    from meristem.host_ports import RemoteToolsetProvider

    return RemoteToolsetProvider(
        build_url_toolset=functools.partial(build_url_toolset, config=config),
        load_config_toolsets=functools.partial(load_config_toolsets, config=config),
    )


__all__ = [
    "build_url_toolset",
    "load_config_toolsets",
    "open_tool_client",
    "remote_toolset_provider",
]
