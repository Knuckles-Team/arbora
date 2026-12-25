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
    "address_refusal",
    "refused_address",
    "server_refusal",
    "require_reachable",
    "require_resolved",
    "resolved_fault",
]

ADDRESS_NOT_ALLOWED: Final = "ADDRESS_NOT_ALLOWED"
#: What an operator does about it.
ALLOW_HOST: Final = (
    "name its host in MCP_HTTP_ALLOWED_PRIVATE_HOSTS or in allowed_private_hosts of its "
    "entry, or use https for a public host"
)
#: The words of the SDK for a name that leads to a private address, and for an address
#: that only its second check knows as one, such as those a provider shares.
_BLOCKED: Final = frozenset({"resolves to blocked address", "blocked IP literal"})
_CODE: Final = ("", ADDRESS_NOT_ALLOWED)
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
    hosts = _hosts_of(view, registration)
    if hosts is None:
        return ""
    led_inside = view.leads_inside.get(registration.name) == (registration.url, hosts)
    return address_fault(registration.url, hosts) or _CODE[led_inside]


def _hosts_of(view: Any, registration: Any) -> tuple[str, ...] | None:
    if view is None or registration is None or view.private_hosts is None:
        return None
    return (*view.private_hosts, *registration.allowed_private_hosts)


async def address_refusal(view: Any, registration: Any) -> str:
    """What to tell the caller of a server whose address arbora may not reach, else nothing.

    The address that its name resolves to is judged too, and what was found is kept for the
    status of the server until the name leads elsewhere.
    """
    hosts = _hosts_of(view, registration)
    if hosts is None:
        return ""
    found = await asyncio.to_thread(resolved_fault, registration.url, hosts)
    if found:
        view.leads_inside[registration.name] = (registration.url, hosts)
        return str(AddressRefused())
    view.leads_inside.pop(registration.name, None)
    return ""


async def server_refusal(name: str) -> str:
    """The same for the server that is registered under ``name``."""
    from arbora.fleet.server_registry import registry_view

    view = registry_view()
    held = view.get(name) if view is not None else None
    return await address_refusal(view, held)


def require_reachable(url: str, hosts: Collection[str]) -> None:
    """Refuse the address before anything is sent to it."""
    if address_fault(url, hosts):
        raise AddressRefused


def resolved_fault(url: str, hosts: Collection[str]) -> str:
    """The code also for the address that the name of an unnamed host resolves to.

    ``127.1`` and a public name can lead to a private address. A name that does not resolve
    now is no fault; the connection then says so itself. It asks the name service, so it
    runs on a thread that may wait.
    """
    host = (urlsplit(url).hostname or "").lower()
    if not host or "${" in url or host in {item.lower() for item in hosts}:
        return address_fault(url, hosts)
    found = validate_base_url_resolved(url, allow_loopback=False)
    return address_fault(url, hosts) or _CODE[found.reason in _BLOCKED]


async def require_resolved(url: str, hosts: Collection[str]) -> None:
    """Refuse the address by what its name resolves to, before anything is sent."""
    if await asyncio.to_thread(resolved_fault, url, hosts):
        raise AddressRefused
