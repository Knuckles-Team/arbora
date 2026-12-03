"""Which tenant owns a registered connector (ARBORA-OPS-R960.6).

Onboarding records the tenant a connector's pack was imported under. A reader
outside the served request path (alert intake) resolves an alert's source
connector to that tenant here; an unregistered connector has no owner and its
alerts are not observed.
"""

from __future__ import annotations

import threading

_LOCK = threading.Lock()
_OWNERS: dict[str, str] = {}


def register_owner(connector: str, tenant: str) -> None:
    """Record ``tenant`` as the owner of ``connector``."""
    with _LOCK:
        _OWNERS[connector] = tenant


def owner_of(connector: str) -> str | None:
    """The owning tenant of a registered connector, or ``None``."""
    with _LOCK:
        return _OWNERS.get(connector)


def clear_owners() -> None:
    """Forget every owner (process restart and tests)."""
    with _LOCK:
        _OWNERS.clear()


__all__ = ["clear_owners", "owner_of", "register_owner"]
