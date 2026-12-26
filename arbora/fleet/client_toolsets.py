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
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

from arbora.core.settings import RuntimeConfig
from arbora.security.run_limits import refuse_unnamed_call

DEFAULT_MCP_TIMEOUT = 60.0


def _asked_calls(toolset: Any, unasked: Any) -> Any:
    """The hook of ``toolset`` that judges each of its calls before it leaves."""

    async def asked(_ctx: Any, call_tool: Any, name: str, arguments: Any) -> Any:
        await _require_unasked(toolset.client, unasked, name, arguments)
        return await call_tool(name, arguments)

    return asked


async def _require_unasked(
    client: Any, unasked: Any, name: str, arguments: Any
) -> None:
    """Whether the run may act (ARBORA-OPS-R021.4.5.1.2.1) and nobody has to be asked.

    The run is asked again after the server was read, directly before the call.
    """
    from arbora.agent_runs import begin_run_effect, require_run_effect

    refuse_unnamed_call(name)
    await begin_run_effect()
    unasked.require(await client.list_tools(), name, arguments)
    await require_run_effect()


def _unasked(server: str, config: RuntimeConfig | None, declarations: Any) -> Any:
    from arbora.fleet.unasked_call import UnaskedCalls

    return UnaskedCalls(server, config, declarations)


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
    from arbora.core.transport import create_async_http_client

    def factory(
        headers: dict[str, str] | None = None,
        timeout: Any | None = None,
        auth: Any | None = None,
        follow_redirects: bool = True,
        **_forward_compat: Any,
    ) -> Any:
        return create_async_http_client(
            headers=headers,
            auth=auth,
            timeout=_local_timeout(timeout, default_timeout),
            follow_redirects=follow_redirects,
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
    declarations: Any = None,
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
            MCPToolset(transport, id=toolset_id)
            if toolset_id
            else MCPToolset(transport)
        )
        unasked = _unasked(_registered_name(policy), config, declarations)
        toolset.process_tool_call = _asked_calls(toolset, unasked)
        return force_legacy_protocol_mode(toolset)
    finally:
        trust.cleanup()


def load_config_toolsets(
    config_path: Path, *, config: RuntimeConfig, declarations: Any = None
) -> list[Any]:
    """The toolsets a client configuration file (``mcpServers``) declares.

    Each call is judged first; the file can declare no such hook.
    """
    from pydantic_ai.mcp import load_mcp_toolsets

    from arbora.fleet.protocol_compat import force_legacy_protocol_mode

    def judge(toolset: Any) -> None:
        unasked = _unasked(str(toolset.id or ""), config, declarations)
        toolset.process_tool_call = _asked_calls(toolset, unasked)

    loaded = force_legacy_protocol_mode(load_mcp_toolsets(Path(config_path)))
    return _applied(judge, list(loaded))


def _applied(judge: Callable[[Any], None], toolsets: list[Any]) -> list[Any]:
    """``toolsets`` after ``judge`` saw the toolset of each server in them."""
    for toolset in toolsets:
        toolset.apply(judge)
    return toolsets


@contextlib.contextmanager
def _host_tool_errors() -> Iterator[None]:
    """A refusal or an error of a tool as the one error that the harness knows."""
    from fastmcp.exceptions import ToolError
    from meristem.host_ports import HostToolError

    from arbora.api.errors import FleetRefusal

    try:
        yield
    except FleetRefusal as exc:
        raise HostToolError(f"{exc.code}: {exc.tool}: {exc.detail}") from exc
    except ToolError as exc:
        raise HostToolError(str(exc)) from exc


class _HostToolClient:
    """A fastmcp client session that reports tool errors as ``HostToolError``."""

    def __init__(
        self,
        client: Any,
        server: str = "",
        config: RuntimeConfig | None = None,
        declarations: Any = None,
    ) -> None:
        self._client = client
        self._server = server
        self._unasked = _unasked(server, config, declarations)

    async def list_tools(self) -> list[Any]:
        return list(await self._client.list_tools())

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any
    ) -> Any:
        from meristem.host_ports import HostToolError

        self._require_unattended(name, HostToolError)
        with _host_tool_errors():
            await _require_unasked(self._client, self._unasked, name, arguments or {})
            return await self._client.call_tool(name, arguments or {}, **kwargs)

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
    judged = functools.partial(_judged_transport, hosts=_named_hosts(policy, config))
    own: Any = {True: judged, False: _plain_transport}[_is_url(target)]
    scope: Any = {True: external_transport, False: own}[registration is not None]
    async with scope(registration or target, config=config) as transport:
        auth = _service_credential(target, policy, config)
        async with Client(transport, timeout=timeout, auth=auth) as client:
            # release-gate: covered by arbora.fleet.client_toolsets._admit_launched
            await _admit_launched(target, client, policy)
            yield client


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
    target: Any,
    *,
    config: RuntimeConfig,
    timeout: float | None = None,
    declarations: Any = None,
) -> AsyncIterator[_HostToolClient]:
    """Open one tool-client session on ``target``.

    ``target`` is a URL, an ``mcpServers`` mapping, or an in-process server.
    A bare HTTP(S) URL carries arbora's outbound service credential only when
    the registry holds it as a connector or it is arbora's own door.
    """
    policy = _target_policy(target)
    async with _client_for(target, policy, config, timeout) as client:
        yield _HostToolClient(client, _registered_name(policy), config, declarations)


def remote_toolset_provider(config: RuntimeConfig, declarations: Any = None) -> Any:
    """The ``RemoteToolsetProvider`` arbora registers with the harness."""
    from meristem.host_ports import RemoteToolsetProvider

    return RemoteToolsetProvider(
        build_url_toolset=functools.partial(
            build_url_toolset, config=config, declarations=declarations
        ),
        load_config_toolsets=functools.partial(
            load_config_toolsets, config=config, declarations=declarations
        ),
    )


__all__ = [
    "build_url_toolset",
    "load_config_toolsets",
    "open_tool_client",
    "remote_toolset_provider",
]
