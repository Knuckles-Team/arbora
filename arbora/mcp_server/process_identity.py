"""Refuse to start when the process identity cannot write or judge an approval.

Arbora writes every governance record (approval receipts, order confirmations, spent
marks, approval rules, playbook runs) as its own process identity, and the engine accepts
those writes from a ``System`` identity only (MEDULLA-IDENTITY-R760.8). A deployment whose
process principal is registered with any other role would start, serve, and then refuse
the first approval. This check reads the registered identity once at process start and
refuses there, naming the principal, what the engine holds, and the one step that fixes it
(ARBORA-OPS-R918.10). It also names every scope that the approval check needs and the
process token does not carry, because without one of them no approval could be recorded or
read later.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Coroutine
from contextlib import AbstractAsyncContextManager
from typing import Any

from arbora.api.ops.approval_ports import APPROVAL_SCOPES

__all__ = [
    "ProcessIdentityNotSystem",
    "ProcessScopesMissing",
    "process_identity_startup",
    "role_name",
]


class ProcessIdentityNotSystem(RuntimeError):
    """The engine does not hold the process principal as a System identity."""


class ProcessScopesMissing(RuntimeError):
    """The process token lacks a scope that recording or judging an approval needs."""


def _require_scopes(principal: str, held: Collection[str]) -> None:
    missing = sorted(APPROVAL_SCOPES - frozenset(held))
    if missing:
        raise ProcessScopesMissing(
            f"the token of the process identity {principal!r} lacks "
            f"{', '.join(missing)}. Arbora needs them to record and to check approvals. "
            "Grant them to this client at the identity provider and start again; a wider "
            "scope such as kg:admin does not stand for them"
        )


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
    as_process: Callable[[], AbstractAsyncContextManager[Any]],
    principal: str,
    *,
    anonymous: bool,
    scopes: Collection[str],
) -> Callable[[], Coroutine[Any, Any, None]]:
    """The start-up step: raise unless ``principal`` is System and holds the scopes.

    A no-auth local arbora-city writes as the anonymous local owner, which the engine admits
    to governance writes by itself, so nothing is checked there.
    """

    async def check() -> None:
        if anonymous:
            return
        _require_scopes(principal, scopes)
        async with as_process() as engine:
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
