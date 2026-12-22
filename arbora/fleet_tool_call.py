"""Call one fleet MCP tool once and decode its result.

A caller names the server by ``url``, or by ``server`` as an entry of the
configured ``mcp_config.json`` (``MCP_CONFIG``, else the connector config
directory). ``action`` and ``params`` follow the fleet convention: the action
goes in ``action`` and the parameters go JSON-encoded in ``params_json``, or
inline with ``params_style="args"``.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from arbora.core.environment import read_env
from arbora.fleet.server_class import ConnectionPolicy, ServerClass
from arbora.security.error_surface import carry_errors
from arbora.security.forward_credential import (
    ForwardCredential,
    attach_forward_credential,
    mint_forward_credential,
)

__all__ = ["FleetToolCallError", "call_fleet_tool", "run_coroutine"]


class FleetToolCallError(RuntimeError):
    """The fleet server is not configured or the tool call failed."""


def _server_entry(server: str) -> dict[str, Any]:
    from scion_sdk.paths import get_mcp_config_path

    path = str(read_env("MCP_CONFIG", "") or "").strip() or get_mcp_config_path()
    if not path:
        raise FleetToolCallError("no MCP configuration is available")
    servers = json.loads(Path(path).read_text("utf-8")).get("mcpServers", {})
    entry = servers.get(server)
    if not isinstance(entry, dict):
        raise FleetToolCallError("the fleet server is not configured")
    return entry


def _connector_target(server: str, url: str, policy: Any) -> Any:
    """The transport of a connector call: no redirect, and pinned for a taken-over one."""
    from arbora.fleet.client_toolsets import connector_transport

    if policy.taken_over:
        return connector_transport(policy.registration.url, pinned=True)
    if url:
        return connector_transport(url)
    entry = _server_entry(server)
    named = str(entry.get("url") or "")
    if named and set(entry) <= {"url", "transport", "type", "package", "disabled"}:
        return connector_transport(named)
    return {"mcpServers": {server: entry}}


def _arguments(action: str, params: dict[str, Any], params_style: str) -> dict:
    arguments: dict[str, Any] = {"action": action} if action else {}
    if params_style == "json":
        arguments["params_json"] = json.dumps(params, default=str)
    else:
        arguments.update(params)
    return arguments


def _credential(
    actor: Any,
    server: str,
    url: str,
    exchange: Callable[[str], str] | None,
    config: Any,
) -> ForwardCredential:
    """The credential bound to this call's target, or the refusal (no I/O yet)."""
    return mint_forward_credential(
        actor, server or url, exchange=exchange, config=config
    )


_CONNECTOR = ConnectionPolicy(ServerClass.CONNECTOR)


async def call_fleet_tool(
    *,
    tool: str,
    url: str = "",
    server: str = "",
    action: str = "",
    params: dict[str, Any] | None = None,
    params_style: str = "json",
    timeout: float = 60.0,
    client: Any = None,
    actor: Any = None,
    exchange: Callable[[str], str] | None = None,
    config: Any = None,
) -> Any:
    """Call ``tool`` once on a fleet server and return the decoded result.

    ``client`` replaces the FastMCP client (tests). ``actor`` is the verified
    caller: a connector call carries a credential bound to this server's
    audience, and a call with no actor refuses ``FORWARD_ACTOR_MISSING`` before
    any network I/O (ARBORA-IDENTITY-R032.2). The class of the server is decided
    first (ARBORA-FLEET-R101.5): a pending server is refused, and an external
    server receives no arbora or caller credential. The call fails with
    :class:`FleetToolCallError` and never echoes the arguments.
    """
    policy = _class_of(server, url)
    arguments = _arguments(action, dict(params or {}), params_style)
    run = _runner_for(policy, client)
    return await run(
        policy,
        tool,
        arguments,
        (server, url),
        timeout,
        client,
        (actor, exchange, config),
    )


def _require_unattended(server: str, tool: str) -> None:
    """This path carries no approval, so an attended-only external tool is refused."""
    from arbora.fleet.server_class import call_needs_approval

    if call_needs_approval(server, tool):
        raise FleetToolCallError("APPROVAL_REQUIRED")


def _class_of(server: str, url: str) -> Any:
    """The class of the target, refusing a pending server before any I/O."""
    from arbora.fleet.server_class import policy_for, policy_for_url

    policy = policy_for(server) if server else policy_for_url(url)
    if not policy.callable:
        raise FleetToolCallError("SERVER_PENDING")
    return policy


def _runner_for(policy: Any, client: Any) -> Callable[..., Any]:
    """The call path of the class: a test client and a connector take the connector path."""
    external = policy.server_class.value == "external" and client is None
    return {True: _call_external, False: _call_connector}[external]


async def _call_connector(
    policy: Any,
    tool: str,
    arguments: dict[str, Any],
    target: tuple[str, str],
    timeout: float,
    client: Any,
    caller: tuple[Any, Any, Any],
) -> Any:
    """A connector call: audience-bound forward credential, then the release gate."""
    server, url = target
    actor, exchange, config = caller
    _require_unattended(getattr(policy.registration, "name", ""), tool)
    credential = _credential(actor, server, url, exchange, config)
    if client is None:
        from fastmcp import Client

        mounted = _connector_target(server, url, policy)
        # release-gate: covered by arbora.fleet_tool_call._gated_call
        client = Client(mounted, timeout=timeout)
    return await _gated_call(
        client, tool, arguments, server or "fleet", timeout, credential, policy
    )


async def _call_external(
    policy: Any,
    tool: str,
    arguments: dict[str, Any],
    target: tuple[str, str],
    timeout: float,
    _client: Any,
    caller: tuple[Any, Any, Any],
) -> Any:
    """An external call: only the declared credential, then the claim check."""
    from fastmcp import Client

    from arbora.fleet.external_transport import external_transport

    server, _url = target
    registration = policy.registration
    _require_unattended(server, tool)
    async with external_transport(registration, config=caller[2]) as transport:
        # release-gate: covered by arbora.fleet_tool_call._gated_call
        client = Client(transport, timeout=timeout)
        return await _gated_call(
            client, tool, arguments, server or "fleet", timeout, None, policy
        )


async def _gated_call(
    client: Any,
    tool: str,
    arguments: dict[str, Any],
    label: str,
    timeout: float,
    credential: ForwardCredential | None = None,
    policy: Any = _CONNECTOR,
) -> Any:
    """Attach the credential, open ``client``, pass the one gate, call ``tool``.

    A connector passes the release gate. An external server passes the class
    check: it must serve no connector resource.
    """
    from scion_sdk.runner.errors import ReleaseVerificationError
    from scion_sdk.transports.mcp_session import decode_tool_result

    from arbora.fleet.release_gate import admit_connection

    attach_forward_credential(client, credential)
    try:
        async with asyncio.timeout(timeout), client as open_client:
            # The one gate, by class, before the tool call (ARBORA-HOST-R037.3).
            await admit_connection(open_client, label, policy)
            return decode_tool_result(await open_client.call_tool(tool, arguments))
    except ReleaseVerificationError:
        raise  # the typed release refusal keeps its code
    except Exception as exc:
        raise FleetToolCallError(
            f"fleet tool call failed ({type(exc).__name__})"
        ) from exc


def run_coroutine[T](
    coro: Coroutine[Any, Any, T], *, timeout: float | None = None
) -> T:
    """Run ``coro`` to completion from sync code, inside or outside a loop.

    Inside a running loop the coroutine runs on a fresh loop in a worker
    thread. ``timeout`` bounds the caller's wait; the worker is not joined.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        if timeout is None:
            return asyncio.run(coro)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(carry_errors(asyncio.run), coro).result(timeout=timeout)
    finally:
        pool.shutdown(wait=False)
