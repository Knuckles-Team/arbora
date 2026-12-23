"""What a token leaves of a person's rights (ARBORA-IDENTITY-R009.3).

The engine's store says what the person may do. The token can only narrow that: a client
which the provider limits stays limited. A token that states no right of arbora says
nothing about them, and the store counts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType

from .scope_registry import scope_classes

__all__ = ["effective_scopes", "names_only_pages", "role_names"]

#: Classes that a token of an unlisted client never opens without stating the right.
_GUARDED = frozenset({"admin", "approver", "service-only"})
#: What a broad graph right contains.
_CONTAINS = MappingProxyType(
    {
        "kg:admin": ("kg:write", "kg:read", "work:write", "work:submit"),
        "kg:write": ("kg:read", "work:write", "work:submit"),
    }
)


def _families(known: Mapping[str, str]) -> set[str]:
    return {scope.split(":", 1)[0] for scope in known if ":" in scope}


def _has_scope_form(name: str, known: Mapping[str, str]) -> bool:
    family, separator, _ = name.partition(":")
    return name in known or bool(separator and family in _families(known))


def role_names(roles: Iterable[str]) -> tuple[str, ...]:
    """The roles of a person, without any that could be read as a right."""
    known = scope_classes()
    return tuple(role for role in roles if not _has_scope_form(role, known))


def _is_page(name: str, known: Mapping[str, str]) -> bool:
    return name.startswith("webui:") and name in known


def _stated(names: Iterable[str], known: Mapping[str, str]) -> tuple[bool, set[str]]:
    """Whether ``names`` speak of arbora's rights, and which of them they name.

    A name in the form of a right that nobody serves, such as a misspelled one, speaks of
    rights and names none. The registered page names choose pages of the web interface;
    they say nothing about rights.
    """
    names = tuple(name for name in names if not _is_page(name, known))
    named = {name for name in names if name in known}
    speaks = any(_has_scope_form(name, known) for name in names)
    contained = {part for name in named for part in _CONTAINS.get(name, ())}
    return speaks, named | contained


def names_only_pages(names: Iterable[str]) -> bool:
    """Whether page names are all that ``names`` say about access."""
    names, known = tuple(names), scope_classes()
    return any(_is_page(name, known) for name in names) and not _stated(names, known)[0]


def effective_scopes(
    held: Iterable[str], token: Iterable[str], *, trusted: bool
) -> tuple[str, ...]:
    """The rights of one request: never more than the store, never more than the token.

    ``trusted`` says that the provider's client is listed as one that people sign in with.
    """
    known = scope_classes()
    rights = set(held) & set(known)
    speaks, named = _stated(tuple(token), known)
    if speaks:
        rights &= named
    elif not trusted:
        rights = {scope for scope in rights if known[scope] not in _GUARDED}
    return tuple(sorted(rights))
