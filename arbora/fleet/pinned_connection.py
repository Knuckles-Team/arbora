"""A connection to exactly the address that was checked (ARBORA-FLEET-R101.19).

A taken-over connector gets arbora's service credential without a release record. So
its name is looked up once for each request, every address it has must be in an allowed
network, and the request goes to one of these addresses. A second lookup, which could
answer with another address, does not take place.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Mapping
from typing import Any

from arbora.core.environment import read_env

__all__ = ["AddressRefused", "checked_address", "pinned_client", "pinned_transport"]

logger = logging.getLogger("arbora.fleet.pinned_connection")

#: The private networks a deployment uses. Loopback, link-local and public addresses
#: are in none of them.
_PRIVATE = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)
#: The metadata service of a cloud host that is inside a private network.
_METADATA = frozenset({ipaddress.ip_address("fd00:ec2::254")})
#: The setting that narrows the allowed networks, as comma-separated CIDR ranges.
NETWORKS_SETTING = "ARBORA_FLEET_TAKEOVER_NETWORKS"


class AddressRefused(OSError):
    """A host has an address outside the allowed networks, or none."""


def _narrowed() -> tuple[Any, ...] | None:
    """The networks the operator allows, or ``None`` without the setting.

    An unreadable setting allows nothing.
    """
    text = str(read_env(NETWORKS_SETTING, "") or "").strip()
    if not text:
        return None
    try:
        return tuple(ipaddress.ip_network(part.strip()) for part in text.split(","))
    except ValueError:
        logger.error("%s is no list of networks; none is allowed", NETWORKS_SETTING)
        return ()


def _allowed(address: Any, narrowed: tuple[Any, ...] | None) -> bool:
    private = any(address in network for network in _PRIVATE)
    chosen = narrowed is None or any(address in network for network in narrowed)
    return private and chosen and address not in _METADATA


def checked_address(host: str) -> str:
    """The one address to connect to, when every address of ``host`` is allowed."""
    try:
        answers = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        found = [ipaddress.ip_address(str(answer[4][0])) for answer in answers]
    except (OSError, ValueError) as exc:
        raise AddressRefused(f"{host} has no usable address") from exc
    narrowed = _narrowed()
    plain = [getattr(item, "ipv4_mapped", None) or item for item in found]
    if not plain or not all(_allowed(item, narrowed) for item in plain):
        raise AddressRefused(f"{host} is outside the allowed networks")
    return str(plain[0])


def pinned_transport(library: Any, inner: Any) -> Any:
    """``inner`` behind the check, for ``library``: ``httpx`` or the MCP client's own copy."""

    class Pinned(library.AsyncBaseTransport):  # type: ignore[misc]
        async def handle_async_request(self, request: Any) -> Any:
            host = request.url.host
            address = await asyncio.to_thread(checked_address, host)
            sent = library.Request(
                method=request.method,
                url=request.url.copy_with(host=address),
                headers=request.headers,  # ``Host`` keeps the name
                stream=request.stream,
                # TLS still verifies the certificate for the name.
                extensions={**request.extensions, "sni_hostname": host},
            )
            return await inner.handle_async_request(sent)

        async def aclose(self) -> None:
            await inner.aclose()

    return Pinned()


def pinned_client(
    headers: Mapping[str, str] | None = None,
    timeout: Any = None,
    auth: Any = None,
    **_ignored: Any,
) -> Any:
    """The MCP client's HTTP client for a taken-over connector; it follows no redirect."""
    import httpx2

    limit: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
    return httpx2.AsyncClient(
        headers=dict(headers or {}),
        auth=auth,
        follow_redirects=False,
        trust_env=False,
        transport=pinned_transport(httpx2, httpx2.AsyncHTTPTransport()),
        **limit,
    )
