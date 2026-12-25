"""The transport arbora opens to a registered external server (ARBORA-FLEET-R101.5, R101.8).

An external server receives only the credential its registration declares.
It never gets an arbora service credential or a caller token, only the listener key that
its own entry names (ARBORA-FLEET-R101.48), and a redirect is
never followed, so a declared header cannot reach another host. The private
hosts it may reach are the ones its own registration approved, never a
process-wide setting.
"""

from __future__ import annotations

import contextlib
import functools
import os
import ssl
from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from typing import Any

from arbora.fleet.listener_key import ListenerKeyAuth
from arbora.fleet.reachable_address import require_reachable, require_resolved
from arbora.fleet.server_class import closed_environment
from arbora.fleet.server_registry import ServerRegistration

__all__ = [
    "checked_http_transport",
    "declared_headers",
    "external_transport",
    "judged_transport",
]


def declared_headers(registration: ServerRegistration, config: Any) -> dict[str, str]:
    """The header the registration declares, its secret reference resolved now."""
    from arbora.fleet.child_transport import resolve_runtime_value

    cfg = _admitted(registration)
    return {
        name: resolve_runtime_value(value, sensitive=True, config=config)
        for name, value in (cfg.get("headers") or {}).items()
    }


def _admitted(registration: ServerRegistration) -> dict[str, Any]:
    """The declaration as it may be opened now (ARBORA-FLEET-R101.25)."""
    from arbora.fleet.child_transport import admitted_inputs
    from arbora.fleet.server_class import ServerClass

    return admitted_inputs(registration.child_config(), ServerClass(registration.kind))


def _timeout(value: Any) -> Any:
    """The SDK hands over its own timeout type; this client takes the HTTP library's."""
    import httpx

    if value is None:
        return 30.0
    if isinstance(value, (int, float)):
        return float(value)
    return httpx.Timeout(
        connect=getattr(value, "connect", 30.0),
        read=getattr(value, "read", 300.0),
        write=getattr(value, "write", 30.0),
        pool=getattr(value, "pool", 30.0),
    )


def _changed_at(path: str | None) -> tuple[str, int]:
    try:
        return str(path), os.stat(str(path)).st_mtime_ns
    except OSError:
        return "", 0


def _trust() -> ssl.SSLContext:
    """The trusted certificates; reading them costs more than a request."""
    paths = ssl.get_default_verify_paths()
    return _trust_of(_changed_at(paths.cafile), _changed_at(paths.capath))


@functools.lru_cache(maxsize=1)
def _trust_of(*_store: tuple[str, int]) -> ssl.SSLContext:
    """One for all connections, until the store of the certificates changes."""
    import httpx2

    return httpx2.create_ssl_context()


def _reading_client(hosts: Collection[str]) -> Any:
    """The client of a session that bounds each request itself, so a read has no limit."""
    import httpx

    from arbora.core.transport import create_async_http_client

    def factory(
        headers: dict[str, str] | None = None, auth: Any = None, **_ignored: Any
    ) -> Any:
        return create_async_http_client(
            timeout=httpx.Timeout(30.0, read=None),
            verify=_trust(),
            headers=headers,
            auth=auth,
            trust_env=False,
            follow_redirects=False,
            pin_egress=True,
            allowed_private_hosts=hosts,
        )

    return factory


def judged_transport(url: str, *, hosts: Collection[str], auth: Any) -> Any:
    """The transport of an onboarding read; it reaches only judged addresses (R101.57)."""
    from fastmcp.client.transports import StreamableHttpTransport

    return StreamableHttpTransport(
        url, auth=auth, httpx_client_factory=_reading_client(hosts)
    )


def _client_factory(hosts: Collection[str]) -> Any:
    from arbora.core.transport import create_async_http_client

    def factory(
        headers: dict[str, str] | None = None,
        timeout: Any = None,
        auth: Any = None,
        **_ignored: Any,
    ) -> Any:
        return create_async_http_client(
            timeout=_timeout(timeout),
            headers=headers,
            auth=auth,
            trust_env=False,
            follow_redirects=False,
            pin_egress=True,
            allowed_private_hosts=hosts,
        )

    return factory


@asynccontextmanager
async def external_transport(
    registration: ServerRegistration, *, config: Any
) -> AsyncIterator[Any]:
    """A fastmcp transport for one external server; closes its private home on exit."""
    from fastmcp.client.transports import StdioTransport

    if registration.transport == "stdio":
        from arbora.core.environment import inherited_environment
        from arbora.fleet.child_transport import (
            ChildTransport,
            _provider_child_sandbox_environment,
        )

        async with contextlib.AsyncExitStack() as stack:
            declared: dict[str, str] = {}
            for key, value in _admitted(registration).get("env", {}).items():
                ChildTransport._apply_one_configured_env_var(
                    declared, key, value, set(), set(), config
                )
            env = closed_environment(
                declared,
                _provider_child_sandbox_environment(stack),
                str(inherited_environment().get("PATH") or "/usr/bin:/bin"),
            )
            yield StdioTransport(
                registration.command,
                list(registration.args),
                env=env,
                keep_alive=False,
            )
        return
    hosts = registration.allowed_private_hosts
    require_reachable(registration.url, hosts)
    await require_resolved(registration.url, hosts)
    headers = declared_headers(registration, config)
    yield checked_http_transport(
        registration.url,
        sse=registration.transport == "sse",
        headers=headers,
        hosts=hosts,
        config=config,
    )


def checked_http_transport(
    url: str,
    *,
    sse: bool,
    headers: Mapping[str, str] | None,
    hosts: Collection[str],
    config: Any,
) -> Any:
    """A fastmcp transport whose every request goes only to an address that was judged.

    ``hosts`` are the private hosts that the operator named (ARBORA-FLEET-R101.49).
    """
    from fastmcp.client.transports import SSETransport, StreamableHttpTransport

    # The client of the factory is of the local HTTP library, and so is its auth.
    auth: Any = ListenerKeyAuth(None, config)
    cls = SSETransport if sse else StreamableHttpTransport
    return cls(
        url,
        headers=dict(headers or {}),
        auth=auth,
        httpx_client_factory=_client_factory(hosts),
    )
