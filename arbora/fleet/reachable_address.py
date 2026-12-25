"""Whether arbora may reach the address of a server at all (ARBORA-FLEET-R101.49).

A loopback or private address is reachable only when the configuration names its host, and
another host only over https. The outbound client keeps this rule for each request, but the
MCP library hides a refused request until a timeout. So the same rule is asked before: when
a server is registered, when arbora starts, and before a connection opens.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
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
    "note_refused",
    "refused_address",
    "server_refusal",
    "require_reachable",
    "require_resolved",
    "resolved_fault",
]

ADDRESS_NOT_ALLOWED: Final = "ADDRESS_NOT_ALLOWED"
#: What an operator does about it.
ALLOW_HOST: Final = (
    "correct its address, or name its host in MCP_HTTP_ALLOWED_PRIVATE_HOSTS or in allowed_private_hosts of its "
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


def _or_unusable(
    judge: Callable[[str, Collection[str]], str], url: str, hosts: Collection[str]
) -> str:
    """What ``judge`` says; an address that can not be used at all is refused too.

    ``https://[bad`` can not be read, and a host such as ``notes..example`` can not be
    looked up. Both raise a ``ValueError``.
    """
    try:
        return judge(url, hosts)
    except ValueError:
        return ADDRESS_NOT_ALLOWED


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
    return _or_unusable(_judged_text, url, hosts)


def _judged_text(url: str, hosts: Collection[str]) -> str:
    return _CODE[_refused(url, hosts)]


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

    The address that its name resolves to is judged too. What was found is kept: whoever
    asks here only reads that the name leads elsewhere, and the watcher of the start takes
    the entry away once the server is up again.
    """
    hosts = _hosts_of(view, registration)
    if hosts is None:
        return ""
    found = await asyncio.to_thread(resolved_fault, registration.url, hosts)
    if found:
        view.leads_inside[registration.name] = (registration.url, hosts)
        return str(AddressRefused())
    return ""


def note_refused(name: str, failure: BaseException) -> None:
    """Keep that the name of a served server led inside, so that it is tried again."""
    from arbora.fleet.server_registry import registry_view

    if not isinstance(failure, AddressRefused):
        return
    view: Any = registry_view()
    held: Any = view.get(name) if view is not None else None
    hosts = _hosts_of(view, held)
    if hosts is not None:
        view.leads_inside[name] = (held.url, hosts)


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
    return _or_unusable(_judged_name, url, hosts)


def _judged_name(url: str, hosts: Collection[str]) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if not host or "${" in url or host in {item.lower() for item in hosts}:
        return address_fault(url, hosts)
    found = validate_base_url_resolved(url, allow_loopback=False)
    return address_fault(url, hosts) or _CODE[found.reason in _BLOCKED]


async def require_resolved(url: str, hosts: Collection[str]) -> None:
    """Refuse the address by what its name resolves to, before anything is sent."""
    if await asyncio.to_thread(resolved_fault, url, hosts):
        raise AddressRefused
