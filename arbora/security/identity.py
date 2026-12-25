#!/usr/bin/python
from __future__ import annotations

"""IdP-agnostic identity normalization (CONCEPT:MERISTEM-OS.identity.idp-agnostic-role-inheritance).

The platform authenticates callers against ANY OIDC issuer (Okta, Keycloak,
Auth0, Entra ID). Each provider spells "the caller's roles/groups" differently:
Keycloak puts realm roles under ``realm_access.roles`` and client roles under
``resource_access.<client>.roles``; Okta emits a first-class ``groups`` claim.
Left un-normalized, "inherit the caller's role as the agent's base authorization"
would work for one provider and silently not the other.

This module is the ONE place that reads a validated JWT's claims and produces a
provider-neutral :class:`NormalizedIdentity` — **Okta groups and Keycloak roles
are first-class and interchangeable**: both land in the same normalized
``roles``/``groups`` sets and derive the same base *capability* set. Every
consumer (the KG gateway's :func:`~arbora.security.request_identity.actor_from_claims`,
arbora delegation scope inheritance, and container-manager's k8s
impersonation) builds on this single normalizer rather than re-parsing claims.

Design rules:

* **Interchangeable, not branched.** We do not switch behavior on "which
  provider" — we read every standard claim location and union them. ``provider``
  is informational (audit/logging) only, never an access decision.
* **Order-preserving, de-duplicated.** Roles/groups keep first-seen order so
  downstream tuples are deterministic.
* **Dependency-light.** Pure stdlib so ``agents/*`` packages (container-manager)
  can import it without pulling the KG serving plane.
* **The base is a CEILING.** :func:`base_capabilities` yields the *maximum* an
  inheriting agent may hold; downstream policy (per-agent allow-lists, Eunomia,
  k8s RBAC on the impersonated identity) can only INTERSECT it, never escalate.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .provider_claims import as_text_list, provider_groups, provider_roles
from .tenant_rules import tenant_for

# Claim keys, grouped by the concept they carry. Read ALL of them (union) so a
# token from any provider resolves — never branch on provider.
_SUBJECT_KEYS = ("sub", "client_id", "azp")
_SCOPE_KEYS = ("scope", "scp")  # OAuth2 scopes → capabilities


def _dedup(items: Iterable[str]) -> tuple[str, ...]:
    """Order-preserving de-duplication (first occurrence wins)."""
    return tuple(dict.fromkeys(i for i in items if i))


def detect_provider(claims: Mapping[str, Any]) -> str:
    """Best-effort provider label (informational only — never an access gate)."""
    iss = str(claims.get("iss") or "").lower()
    if "okta" in iss:
        return "okta"
    if "/realms/" in iss or "realm_access" in claims:
        return "keycloak"
    if "login.microsoftonline" in iss or "sts.windows.net" in iss:
        return "entra"
    if "auth0" in iss:
        return "auth0"
    return "oidc"


@dataclass(frozen=True)
class NormalizedIdentity:
    """Provider-neutral view of a validated caller identity.

    ``roles`` and ``groups`` are kept distinct because they serve two consumers:
    arbora capability scoping unions both into the base capability set, while
    k8s impersonation needs the raw ``groups`` (and ``subject``) to set
    ``Impersonate-User``/``Impersonate-Group``. ``provider`` is audit metadata.
    """

    subject: str = ""
    roles: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    tenant: str = ""
    email: str | None = None
    provider: str = "oidc"
    scopes: tuple[str, ...] = field(default_factory=tuple)


def token_scopes(claims: Mapping[str, Any]) -> tuple[str, ...]:
    """The scopes that a token states, in the claims every provider uses."""
    return _dedup(name for key in _SCOPE_KEYS for name in as_text_list(claims.get(key)))


def normalize_identity(claims: Mapping[str, Any]) -> NormalizedIdentity:
    """Map a validated JWT's ``claims`` to a :class:`NormalizedIdentity`.

    Reads every standard role/group/scope/tenant location across Okta,
    Keycloak, and generic OIDC and unions them (interchangeable, not branched):

    ``ARBORA_ROLES_CLAIMS`` and ``ARBORA_GROUPS_CLAIMS`` replace the lists of roles and
    groups below (:mod:`arbora.security.provider_claims`).

    * **roles** ← ``roles``/``role`` (generic/Okta) ∪ ``realm_access.roles``
      (Keycloak realm) ∪ every ``resource_access.<client>.roles`` (Keycloak
      client roles).
    * **scopes** ← ``scope``/``scp``.
    * **groups** ← ``groups``/``group`` (Okta default groups claim; Keycloak
      group-membership mapper), path-normalized.
    * **tenant** ← ``tenant_id``/``tenant``/``org_id``/``tid``/``org``.

    A validated identity must carry one non-empty string ``sub``, ``client_id``,
    or ``azp`` claim. Missing or malformed principals are rejected; this layer
    never invents a shared synthetic subject.
    """
    subject = ""
    for key in _SUBJECT_KEYS:
        if key not in claims or claims[key] is None:
            continue
        raw_subject = claims[key]
        if not isinstance(raw_subject, str) or not raw_subject.strip():
            raise ValueError("validated identity has an invalid subject claim")
        subject = raw_subject.strip()
        break
    if not subject:
        raise ValueError("validated identity is missing a subject claim")

    tenant = tenant_for(claims)
    email = claims.get("email")

    return NormalizedIdentity(
        subject=subject,
        roles=provider_roles(claims),
        groups=provider_groups(claims),
        tenant=str(tenant),
        email=str(email) if email else None,
        provider=detect_provider(claims),
        scopes=token_scopes(claims),
    )


def base_capabilities(
    identity: NormalizedIdentity,
    group_map: Mapping[str, Iterable[str]] | None = None,
) -> tuple[str, ...]:
    """Derive the caller's **base** capability set — the inheritance ceiling.

    The base is ``roles ∪ scopes ∪ capabilities(groups)``. By default a group
    name IS a capability (identity mapping), so an Okta group ``kg-admin`` and a
    Keycloak role ``kg-admin`` yield the same capability with zero config. When
    ``group_map`` is supplied (deployment config, e.g. Okta's opaque group ids →
    capability names), a mapped group expands to its listed capabilities; an
    unmapped group falls back to its own name so nothing is silently dropped.

    This set is a CEILING: downstream policy (:mod:`apply_tool_scope`, Eunomia,
    the impersonated identity's own k8s RBAC) may only intersect it.
    """
    caps: list[str] = []
    caps.extend(identity.roles)
    caps.extend(identity.scopes)
    for group in identity.groups:
        if group_map and group in group_map:
            caps.extend(str(c) for c in group_map[group])
        else:
            caps.append(group)
    return _dedup(caps)


__all__ = [
    "NormalizedIdentity",
    "base_capabilities",
    "detect_provider",
    "normalize_identity",
]
