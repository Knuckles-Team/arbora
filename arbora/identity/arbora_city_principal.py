"""Arbora-city principals for the local no-auth profile (ARBORA-IDENTITY-R004.10).

arbora-city may mint one principal, or two for cross-tenant tests, each with
one declared role and its own tenant. A principal holds no credential: the engine
admits it from the ``sandbox`` field of the no-auth envelope its client sends, as an ordinary agent of its tenant with user-class
scopes only. The listener must be loopback and the profile must be arbora-city.
"""

from __future__ import annotations

import inspect
import ipaddress
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

ARBORA_CITY_TENANTS: tuple[str, str] = ("arbora-city-a", "arbora-city-b")
ROLES: tuple[str, ...] = ("operator", "viewer")


class ArboraCityPrincipalRefusal(Exception):
    """A typed refusal: one code, and a message that names no credential."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True, slots=True)
class ArboraCityPrincipal:
    """One arbora-city principal; its admission names the principal and tenant only."""

    principal: str
    tenant: str
    role: str

    @property
    def admission(self) -> dict[str, str]:
        """The ``sandbox`` object of the engine's no-auth envelope."""
        return {"principal": self.principal, "tenant": self.tenant}

    def __repr__(self) -> str:
        return (
            f"ArboraCityPrincipal(principal={self.principal!r}, "
            f"tenant={self.tenant!r}, role={self.role!r})"
        )


def is_loopback_host(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def mint_arbora_city_principals(
    roles: Sequence[tuple[str, str]],
    *,
    profile: str,
    bind_host: str,
) -> tuple[ArboraCityPrincipal, ...]:
    """Mint at most two principals from ``(role, tenant)`` pairs.

    Refuses outside the arbora-city profile, on a non-loopback bind, and on a
    repeated role-tenant pair, tenant, or a count other than one or two.
    """
    if profile != "arbora-city":
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PRINCIPAL_OUTSIDE_PROFILE",
            "an arbora-city principal exists only in the arbora-city profile",
        )
    if not is_loopback_host(bind_host):
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PRINCIPAL_NOT_LOOPBACK",
            "the arbora-city listener must be a literal loopback address",
        )
    if not 1 <= len(roles) <= 2:
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PRINCIPAL_DUPLICATE", "arbora-city mints one or two principals"
        )
    tenants = [tenant for _, tenant in roles]
    if len(set(tenants)) != len(tenants) or any(
        t not in ARBORA_CITY_TENANTS for t in tenants
    ):
        raise ArboraCityPrincipalRefusal(
            "ARBORA_CITY_PRINCIPAL_DUPLICATE",
            "each principal needs its own arbora-city tenant",
        )
    minted: list[ArboraCityPrincipal] = []
    for role, tenant in roles:
        if role not in ROLES:
            raise ArboraCityPrincipalRefusal(
                "ARBORA_CITY_PRINCIPAL_OUTSIDE_PROFILE",
                "the role is not a declared arbora-city role",
            )
        minted.append(
            ArboraCityPrincipal(
                principal=f"arbora-city-{role}-{tenant}",
                tenant=tenant,
                role=role,
            )
        )
    return tuple(minted)


def connect_kwargs(
    principal: ArboraCityPrincipal, connect: Callable[..., Any]
) -> dict[str, Any]:
    """The no-auth connect arguments that send this principal's ``sandbox`` envelope.

    A client without the ``sandbox`` parameter cannot send the envelope, so
    this refuses rather than connecting as the shared anonymous principal.
    """
    parameters = inspect.signature(connect).parameters
    if "sandbox" not in parameters:
        raise ArboraCityPrincipalRefusal(
            "UNAVAILABLE", "the installed engine client does not admit a sandbox tenant"
        )
    return {"auth_mode": "none", "sandbox": principal.admission}


__all__ = [
    "ROLES",
    "ARBORA_CITY_TENANTS",
    "ArboraCityPrincipal",
    "ArboraCityPrincipalRefusal",
    "connect_kwargs",
    "mint_arbora_city_principals",
]
