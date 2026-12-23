"""What a provider's token says to the engine's mapping rules (ARBORA-IDENTITY-R056).

A browser sign-in and a bearer token reach the engine through this one selection, so both
state the same facts under the same names and neither takes away a role that the other
gave. The names of the role and group claims differ between providers and are settings.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .tenant_rules import GROUPS_CLAIMS, claim_names, pointed, tenant_for

__all__ = [
    "EDITOR_CLAIM",
    "GROUPS_CLAIMS",
    "REQUIRED_CLAIM",
    "ROLES_CLAIMS",
    "SIGN_IN_CLIENTS",
    "ClaimRuleInvalid",
    "as_text_list",
    "claim_and_value",
    "is_admitted",
    "missing_claim",
    "provider_groups",
    "provider_roles",
    "required_claim",
    "rule_claims",
    "sign_in_clients",
    "states_roles",
    "unmapped_writer",
]

ROLES_CLAIMS = "ARBORA_ROLES_CLAIMS"
REQUIRED_CLAIM = "ARBORA_REQUIRED_CLAIM"
EDITOR_CLAIM = "ARBORA_EDITOR_CLAIM"
SIGN_IN_CLIENTS = "ARBORA_SIGN_IN_CLIENTS"

#: Read when no name is configured: the common places of the usual providers.
_ROLE_NAMES = ("roles", "role", "/realm_access/roles")
_CLIENT_ROLES = "resource_access"
_GROUP_NAMES = ("groups", "group")


class ClaimRuleInvalid(ValueError):
    """A claim setting that cannot be read; arbora does not start with it."""


def sign_in_clients() -> frozenset[str]:
    """The provider's clients that people sign in with; only they may change roles.

    The client of the web interface when no other is named.
    """
    return frozenset(
        claim_names(SIGN_IN_CLIENTS) or claim_names("WEBUI_OIDC_CLIENT_ID")
    )


def as_text_list(value: Any) -> list[str]:
    """The non-empty texts of a claim: a list, a separated text, or one value.

    An entry that is an object stands for its name.
    """
    if value is None:
        return []
    if isinstance(value, str):
        return value.replace(",", " ").split()
    if isinstance(value, Mapping):
        names = (value.get("name"), value.get("displayName"), value.get("id"))
        return [str(name) for name in names if name][:1]
    if isinstance(value, Iterable):
        return [text for item in value for text in as_text_list(item)]
    return str(value).split(maxsplit=0)


def _entries(value: Any) -> list[str]:
    """The entries of a role or group claim; an entry of a list may contain spaces."""
    if isinstance(value, list | tuple):
        return [
            text
            for item in value
            for text in (
                [item.strip()] if isinstance(item, str) else as_text_list(item)
            )
            if text
        ]
    return as_text_list(value)


def _whole(value: Any) -> list[str]:
    """One text as one value, whatever it contains; nothing for an empty one."""
    return [str(value)] if value else []


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _at(claims: Any, place: Iterable[str]) -> Any:
    """What stands at ``place``, ``None`` where the path ends early."""
    for name in place:
        claims = claims.get(name) if isinstance(claims, Mapping) else None
    return claims


def _client_roles(claims: Mapping[str, Any]) -> list[str]:
    """The roles at the clients that people sign in with here.

    Whoever manages the roles of another client must not make an administrator of arbora;
    such a client counts only where ``ARBORA_ROLES_CLAIMS`` points to it.
    """
    places = ((_CLIENT_ROLES, name, "roles") for name in sorted(sign_in_clients()))
    return [role for place in places for role in _entries(_at(claims, place))]


def provider_roles(claims: Mapping[str, Any]) -> tuple[str, ...]:
    """The roles that the token states, from the configured claims only when any is."""
    configured = claim_names(ROLES_CLAIMS)
    found = [
        role
        for name in configured or _ROLE_NAMES
        for role in _entries(pointed(claims, name))
    ]
    return _unique(found if configured else [*found, *_client_roles(claims)])


def provider_groups(claims: Mapping[str, Any]) -> tuple[str, ...]:
    """The groups that the token states, without the leading slash of a group path."""
    names = claim_names(GROUPS_CLAIMS) or _GROUP_NAMES
    return _unique(
        group.removeprefix("/")
        for name in names
        for group in _entries(pointed(claims, name))
    )


def states_roles(claims: Mapping[str, Any]) -> bool:
    """Whether the token has any role or group claim, also an empty one."""
    names = (
        *(claim_names(ROLES_CLAIMS) or (*_ROLE_NAMES, _CLIENT_ROLES)),
        *(claim_names(GROUPS_CLAIMS) or _GROUP_NAMES),
    )
    return any(pointed(claims, name) is not None for name in names)


def unmapped_writer(claims: Mapping[str, Any]) -> bool:
    """Whether the token states the right to change shared data and no setting maps it.

    Earlier versions read such a role as the right itself.
    """
    from arbora.core.environment import read_env

    if str(read_env(EDITOR_CLAIM) or "").strip():
        return False
    return not {"kg:write", "kg:admin"}.isdisjoint(provider_roles(claims))


def required_claim() -> tuple[str, str] | None:
    """``(claim, value)`` that every person's token must state, ``None`` when unset."""
    from arbora.core.environment import read_env

    text = str(read_env(REQUIRED_CLAIM) or "").strip()
    if not text:
        return None
    return claim_and_value(REQUIRED_CLAIM, text)


def claim_and_value(setting: str, text: str) -> tuple[str, str]:
    """Read ``<claim>=<value>`` of ``setting``; anything else refuses."""
    name, separator, value = text.partition("=")
    if not separator or not name.strip() or not value.strip():
        raise ClaimRuleInvalid(f"{setting} must have the form <claim>=<value>")
    return name.strip(), value.strip()


def is_admitted(claims: Mapping[str, Any]) -> bool:
    """Whether the token states the required claim; without the setting, always."""
    required = required_claim()
    if required is None:
        return True
    name, value = required
    return value in _stated(claims, name)


def _stated(claims: Mapping[str, Any], name: str) -> tuple[str, ...]:
    """The values under ``name``; ``roles`` and ``groups`` stand for the configured claims."""
    if name == "roles":
        return provider_roles(claims)
    if name == "groups":
        return provider_groups(claims)
    return tuple(_entries(pointed(claims, name)))


def missing_claim(claims: Mapping[str, Any]) -> str:
    """The name of the required claim when the token states nothing under it."""
    name, _ = required_claim() or ("", "")
    return "" if _stated(claims, name) else name


def rule_claims(claims: Mapping[str, Any]) -> dict[str, list[str]]:
    """The facts of verified ``claims`` that the engine's mapping rules may read.

    ``iss`` comes from the verified token, so a rule can cover every person of one
    provider. A claim that states nothing is left out and takes its roles away.
    """
    facts = {
        "iss": _whole(claims.get("iss")),
        "tenant": _whole(tenant_for(claims)),
        "roles": list(provider_roles(claims)),
        "groups": list(provider_groups(claims)),
    }
    return {name: values for name, values in facts.items() if values}
