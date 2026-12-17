"""Refuse to start when the process identity is not the engine's System identity.

Arbora writes every governance record (approval receipts, order confirmations, spent
marks, approval rules, playbook runs) as its own process identity, and the engine accepts
those writes from a ``System`` identity only (MEDULLA-IDENTITY-R760.8). A deployment whose
process principal is registered with any other role would start, serve, and then refuse
the first approval. This check reads the registered identity once at process start and
refuses there, naming the principal, what the engine holds, and the one step that fixes it
(ARBORA-OPS-R918.10).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

__all__ = ["ProcessIdentityNotSystem", "process_identity_startup", "role_name"]


class ProcessIdentityNotSystem(RuntimeError):
    """The engine does not hold the process principal as a System identity."""


def role_name(identity: Any) -> str | None:
    """The engine role of a ``GetIdentity`` answer: ``System``, ``Agent``, ``Manager``, or None."""
    if not isinstance(identity, dict):
        return None
    role = identity.get("role")
    if isinstance(role, str):
        return role
    if isinstance(role, dict) and len(role) == 1:
        return str(next(iter(role)))
    return None


def process_identity_startup(
    client: Callable[[], Coroutine[Any, Any, Any]],
    principal: str,
    *,
    anonymous: bool,
) -> Callable[[], Coroutine[Any, Any, None]]:
    """The start-up step: raise unless the engine holds ``principal`` as System.

    A no-auth local sandbox writes as the anonymous local owner, which the engine admits
    to governance writes by itself, so nothing is checked there.
    """

    async def check() -> None:
        if anonymous:
            return
        engine = await client()
        identity = await engine.consensus.get_identity(principal)
        held = role_name(identity)
        if held == "System":
            return
        state = "is not registered" if identity is None else f"is registered as {held}"
        raise ProcessIdentityNotSystem(
            f"the engine process identity {principal!r} {state}, not System; "
            "governance records (approvals, rules, runs) are written by the System "
            "identity only. First start: register the process principal as the engine "
            "System identity, signing as itself with a signer that has "
            "may_grant_system (security:bootstrap)"
        )

    return check
