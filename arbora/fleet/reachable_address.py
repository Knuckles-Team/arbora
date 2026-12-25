"""Whether arbora may reach the address of a server at all (ARBORA-FLEET-R101.49).

A loopback or private address is reachable only when the configuration names its host, and
another host only over https. The outbound client keeps this rule for each request, but the
MCP library hides a refused request until a timeout. So the same rule is asked before: when
a server is registered, when arbora starts, and before a connection opens.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from typing import Any, Final
from urllib.parse import urlsplit

from scion_sdk.http.egress_policy import (
    EgressOptions,
    EgressPolicyError,
    check_egress_destination,
)
from scion_sdk.http.egress_validation import validate_base_url_resolved

__all__ = [
    "ADDRESS_NOT_ALLOWED",
    "ALLOW_HOST",
    "AddressRefused",
    "address_fault",
    "refused_address",
    "require_reachable",
    "require_resolved",
]

ADDRESS_NOT_ALLOWED: Final = "ADDRESS_NOT_ALLOWED"
#: What an operator does about it.
ALLOW_HOST: Final = (
    "name its host in MCP_HTTP_ALLOWED_PRIVATE_HOSTS or in allowed_private_hosts of its "
    "entry, or use https for a public host"
)
#: The words of the SDK for a name that leads to a private address.
_BLOCKED: Final = "resolves to blocked address"
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


class AddressRefused(RuntimeError):
    """arbora does not connect to this address. Its text holds no part of the address."""

    code = ADDRESS_NOT_ALLOWED
    #: No new try changes it.
    final = True

    def __init__(self) -> None:
        super().__init__(
            f"{ADDRESS_NOT_ALLOWED}: arbora may not reach this server; {ALLOW_HOST}"
        )


def _needs_https(scheme: str, host: str, named: frozenset[str]) -> bool:
    return scheme.lower() == "http" and host not in _LOOPBACK | named


def _refused(url: str, hosts: Collection[str]) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    named = frozenset(item.lower() for item in hosts)
    if _needs_https(parts.scheme, host, named):
        return True
    try:
        check_egress_destination(host, EgressOptions(allowed_private_hosts=named))
    except EgressPolicyError:
        return True
    return False


def address_fault(url: str, hosts: Collection[str]) -> str:
    """The code when arbora may not reach ``url``; empty when it may.

    A server without an address, and an address that is known only at the connection
    because a setting fills it, give no fault here.
    """
    if not url or "${" in url or "://" not in url:
        return ""
    return ADDRESS_NOT_ALLOWED if _refused(url, hosts) else ""


def refused_address(view: Any, registration: Any) -> str:
    """The same for a registered server; a view that names no configuration judges none."""
    if view is None or registration is None or view.private_hosts is None:
        return ""
    return address_fault(
        registration.url, (*view.private_hosts, *registration.allowed_private_hosts)
    )


def require_reachable(url: str, hosts: Collection[str]) -> None:
    """Refuse the address before anything is sent to it."""
    if address_fault(url, hosts):
        raise AddressRefused


async def require_resolved(url: str, hosts: Collection[str]) -> None:
    """The same for the address that the name of an unnamed host resolves to.

    ``127.1`` and a public name can lead to a private address. A name that does not resolve
    now is no refusal; the connection then says so itself.
    """
    host = (urlsplit(url).hostname or "").lower()
    if not host or "${" in url or host in {item.lower() for item in hosts}:
        return
    found = await asyncio.to_thread(
        validate_base_url_resolved, url, allow_loopback=False
    )
    if found.reason == _BLOCKED:
        raise AddressRefused
