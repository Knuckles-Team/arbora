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
import contextvars
import json
from collections.abc import Callable, Collection, Coroutine, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Any

from arbora.core.answer_json import answer_default
from arbora.core.environment import read_env
from arbora.core.settings import RuntimeConfig
from arbora.fleet.listener_key import key_refusal
from arbora.fleet.reachable_address import (
    AddressRefused,
    require_reachable,
    require_resolved,
)
from arbora.fleet.server_class import ConnectionPolicy, ServerClass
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


def _target_entry(server: str, url: str) -> dict[str, Any]:
    """What to connect to: the given address, else the configured entry."""
    return {"url": url} if url else _server_entry(server)


def _arguments(action: str, params: dict[str, Any], params_style: str) -> dict:
    arguments: dict[str, Any] = {"action": action} if action else {}
    if params_style == "json":
        arguments["params_json"] = json.dumps(params, default=answer_default)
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
    read_only: bool,
) -> Any:
    """Call ``tool`` once on a fleet server and return the decoded result.

    ``client`` replaces the FastMCP client (tests); without one, the call needs ``config``,
    the host's own view. ``actor`` is the verified
    caller: a connector call carries a credential bound to this server's
    audience, and a call with no actor refuses ``FORWARD_ACTOR_MISSING`` before
    any network I/O (ARBORA-IDENTITY-R032.2). The class of the server is decided
    first (ARBORA-FLEET-R101.5): a pending server is refused, and an external
    server receives no arbora or caller credential. The call fails with
    :class:`FleetToolCallError` and never echoes the arguments. ``read_only`` refuses a
    tool that its server does not declare a read (ARBORA-OPS-R918.30).
    """
    policy = _class_of(server, url)
    arguments = _arguments(action, dict(params or {}), params_style)
    run = _runner_for(policy, client)
    gate = _GATES[read_only]
    _require_no_confirmation(read_only, arguments)
    with _reached():
        return await run(
            policy,
            tool,
            arguments,
            (server, url),
            timeout,
            client,
            (actor, exchange, config, gate),
        )


@contextmanager
def _reached() -> Iterator[None]:
    """An address that arbora may not reach is a typed failure of the call."""
    try:
        yield
    except AddressRefused as exc:
        raise FleetToolCallError(str(exc)) from exc


async def _no_further_check(_client: Any, _tool: str) -> None:
    """The unattended rule of the server is the whole check."""


async def _require_read(client: Any, tool: str) -> None:
    """This path carries no approval, so only a tool that declares itself a read runs."""
    from arbora.api.registry import Effect
    from arbora.fleet.gateway_ops import annotation_effect
    from arbora.fleet.own_approval import declares_confirm

    declared = next((t for t in await client.list_tools() if t.name == tool), None)
    effect = annotation_effect(
        getattr(declared, "annotations", None),
        confirming=declares_confirm(getattr(declared, "input_schema", None)),
    )[0]
    if effect is not Effect.READ:
        raise FleetToolCallError("APPROVAL_REQUIRED")


def _require_no_confirmation(read_only: bool, arguments: Mapping[str, Any]) -> None:
    """A read needs no ``confirm`` of the caller, which is no approval (R077.1)."""
    from arbora.fleet.own_approval import claims_approval

    if read_only and claims_approval(arguments):
        raise FleetToolCallError("APPROVAL_REQUIRED")


#: The further check of a call, by its ``read_only``.
_GATES = MappingProxyType({True: _require_read, False: _no_further_check})


def _require_unattended(server: str, tool: str) -> None:
    """This path carries no approval, so a tool that needs one is refused."""
    from arbora.fleet.server_class import call_needs_approval

    if call_needs_approval(server, tool):
        raise FleetToolCallError("APPROVAL_REQUIRED")


def _require_served(tool: str, policy: Any, entry: Mapping[str, Any]) -> None:
    """Refuse a tool that the deployment switched off, before anything opens.

    The configured entry and the registration of the server both have to allow it.
    """
    from arbora.fleet.child_send import SWITCHED_OFF
    from arbora.fleet.client_config import rule_of

    try:
        served = all(rule_of(said)(tool) for said in (entry, _config_of(policy)))
    except ValueError as fault:
        raise FleetToolCallError(str(fault)) from fault
    if not served:
        raise FleetToolCallError(SWITCHED_OFF)


def _config_of(policy: Any) -> Mapping[str, Any]:
    """What the fleet says of the server; nothing for one that it does not know."""
    known = policy.registration
    return {} if known is None else known.child_config()


def _registered(policy: Any, server: str) -> str:
    """The registered name of the target, also when the caller named its address."""
    return policy.registration.name if policy.registration is not None else server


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


def _connector_client(
    server: str,
    entry: Mapping[str, Any],
    timeout: float,
    hosts: Collection[str],
    config: RuntimeConfig,
) -> Any:
    """The client of a connector; its requests carry the listener key.

    A remote one is reached only at an address that was judged for that very request.
    """
    from fastmcp import Client

    from arbora.fleet.external_transport import checked_http_transport

    address = str(entry.get("url") or "")
    mounted: Any = {"mcpServers": {server: dict(entry)}}
    if address:
        mounted = checked_http_transport(
            address,
            sse=_speaks_sse(address, entry),
            headers=entry.get("headers"),
            hosts=hosts,
            config=config,
        )
    # release-gate: covered by arbora.fleet_tool_call._gated_call
    return Client(mounted, timeout=timeout)


def _speaks_sse(address: str, entry: Mapping[str, Any]) -> bool:
    return entry.get("transport") == "sse" or address.rstrip("/").endswith("/sse")


def _host_config(config: RuntimeConfig | None) -> RuntimeConfig:
    """The host's own view: it holds the listener key and names the private hosts."""
    if config is None:
        raise FleetToolCallError("HOST_CONFIG_MISSING")
    return config


def _named_hosts(
    policy: Any, entry: Mapping[str, Any], config: RuntimeConfig
) -> tuple[str, ...]:
    """The private hosts that the operator named: for all connectors, and for this one."""
    held = getattr(policy.registration, "allowed_private_hosts", ())
    own = entry.get("allowed_private_hosts") or ()
    return (*config.mcp_http_allowed_private_hosts, *held, *own)


async def _require_address(entry: Mapping[str, Any], hosts: Collection[str]) -> None:
    """Refuse an address that arbora may not reach, before the client opens."""
    address = str(entry.get("url") or "")
    require_reachable(address, hosts)
    await require_resolved(address, hosts)


async def _call_connector(
    policy: Any,
    tool: str,
    arguments: dict[str, Any],
    target: tuple[str, str],
    timeout: float,
    client: Any,
    caller: tuple[Any, Any, Any, Any],
) -> Any:
    """A connector call: audience-bound forward credential, then the release gate."""
    server, url = target
    actor, exchange, config, gate = caller
    credential = _credential(actor, server, url, exchange, config)
    _require_served(tool, policy, {})
    if client is None:
        _require_unattended(_registered(policy, server), tool)
        host = _host_config(config)
        entry = _target_entry(server, url)
        _require_served(tool, policy, entry)
        named = _named_hosts(policy, entry, host)
        await _require_address(entry, named)
        client = _connector_client(server, entry, timeout, named, host)
    return await _gated_call(
        client, tool, arguments, server or "fleet", timeout, credential, policy, gate
    )


async def _call_external(
    policy: Any,
    tool: str,
    arguments: dict[str, Any],
    target: tuple[str, str],
    timeout: float,
    _client: Any,
    caller: tuple[Any, Any, Any, Any],
) -> Any:
    """An external call: only the declared credential, then the claim check."""
    from fastmcp import Client

    from arbora.fleet.external_transport import external_transport

    server, _url = target
    registration = policy.registration
    _require_unattended(server, tool)
    _require_served(tool, policy, {})
    async with external_transport(registration, config=caller[2]) as transport:
        # release-gate: covered by arbora.fleet_tool_call._gated_call
        client = Client(transport, timeout=timeout)
        return await _gated_call(
            client, tool, arguments, server or "fleet", timeout, None, policy, caller[3]
        )


def _failed(server: str, exc: Exception) -> FleetToolCallError:
    """The failure of a call, with the refusal of the listener key as its cause."""
    cause = key_refusal(server) or type(exc).__name__
    return FleetToolCallError(f"fleet tool call failed ({cause})")


async def _gated_call(
    client: Any,
    tool: str,
    arguments: dict[str, Any],
    label: str,
    timeout: float,
    credential: ForwardCredential | None = None,
    policy: Any = _CONNECTOR,
    gate: Callable[[Any, str], Coroutine[Any, Any, None]] = _no_further_check,
) -> Any:
    """Attach the credential, open ``client``, pass the one gate, call ``tool``.

    A connector passes the release gate. An external server passes the class
    check: it must serve no connector resource.
    """
    from scion_sdk.runner.errors import ReleaseVerificationError
    from scion_sdk.transports.mcp_session import decode_tool_result

    from arbora.fleet.admitted_lists import serves_tool
    from arbora.fleet.child_send import send_to_child
    from arbora.fleet.release_gate import admit_connection

    attach_forward_credential(client, credential)
    try:
        async with asyncio.timeout(timeout), client as open_client:
            # The one gate, by class, before the tool call (ARBORA-HOST-R037.3).
            await admit_connection(open_client, label, policy)
            await gate(open_client, tool)
            served = partial(serves_tool, _config_of(policy))
            answer = await send_to_child(open_client, tool, arguments, served)
            return decode_tool_result(answer)
    except (ReleaseVerificationError, FleetToolCallError):
        raise  # a typed refusal keeps its code
    except Exception as exc:
        raise _failed(label, exc) from exc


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
        # The caller's session goes along; without it the engine would be asked as arbora.
        root = contextvars.copy_context().run
        return pool.submit(root, asyncio.run, coro).result(timeout=timeout)
    finally:
        pool.shutdown(wait=False)
