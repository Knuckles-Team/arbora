"""What a token leaves of a person's rights (ARBORA-IDENTITY-R009.3).

The engine's store says what the person may do. The token can only narrow that: a client
which the provider limits stays limited. A token that states no right of arbora says
nothing about them, and the store counts. Providers write a right in several forms; what is
unclear limits, it never opens.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .scope_registry import scope_classes

__all__ = ["effective_scopes", "names_only_pages", "role_names", "unknown_rights"]

#: Classes that a token of an unlisted client never opens without stating the right.
_GUARDED = frozenset({"admin", "approver", "service-only"})
#: What a broad graph right contains.
_CONTAINS = MappingProxyType(
    {
        "kg:admin": ("kg:write", "kg:read", "work:write", "work:submit"),
        "kg:write": ("kg:read", "work:write", "work:submit"),
    }
)


#: Scopes of the sign-in itself. They have a separator or a path, and name no right.
_OF_THE_SIGN_IN = frozenset({"userinfo.email", "userinfo.profile"})
#: The last part of a scope that only opens arbora for a client, as providers name it.
_OPENS_ARBORA = frozenset(
    {"access", "access_as_user", "user_impersonation", ".default", "default"}
)


@dataclass(frozen=True)
class _Word:
    """What one name of a token says: whether it speaks of rights, and which one it names."""

    speaks: bool
    right: str = ""


def _families(known: Mapping[str, str]) -> set[str]:
    return {scope.split(":", 1)[0] for scope in known if ":" in scope}


def _has_scope_form(name: str, known: Mapping[str, str]) -> bool:
    family, separator, _ = name.partition(":")
    return name in known or bool(separator and family in _families(known))


def _canonical(name: str, known: Mapping[str, str]) -> str:
    """``name`` in the form of arbora's rights.

    A provider may write ``kg:read`` as ``Kg.Read``, ``api://arbora/kg:read`` or
    ``urn:arbora:kg:read``. What stands before the family of the right is dropped.
    """
    parts = name.casefold().rsplit("/", 1)[-1].replace(".", ":").split(":")
    families = _families(known)
    first = next((at for at, part in enumerate(parts) if part in families), 0)
    return ":".join(parts[first:])


def _read_scope(name: str, known: Mapping[str, str]) -> _Word:
    """A scope of the token. It was issued for arbora, so its form alone tells.

    A name without a separator and without a path belongs to the provider, such as
    ``openid``. Every other name speaks of rights, also one that arbora does not know.
    """
    last = name.casefold().rsplit("/", 1)[-1]
    if last in _OF_THE_SIGN_IN or last in _OPENS_ARBORA:
        return _Word(False)
    right = _canonical(name, known)
    return _Word(any(mark in name for mark in ":./"), right if right in known else "")


def _read_role(name: str, known: Mapping[str, str]) -> _Word:
    """A role or a group of the token. An organization names those as it likes.

    ``fleet.operators`` is a team. So another form than arbora's own speaks of rights only
    when it names one that exists.
    """
    lowered = name.casefold()
    right = lowered.replace(".", ":")
    if right in known:
        return _Word(True, right)
    return _Word(_has_scope_form(lowered, known))


def role_names(roles: Iterable[str]) -> tuple[str, ...]:
    """The roles of a person, without any that could be read as a right."""
    known = scope_classes()
    return tuple(role for role in roles if not _has_scope_form(role, known))


def _is_page(word: _Word) -> bool:
    return word.right.startswith("webui:")


def _words(
    scopes: Iterable[str], roles: Iterable[str], known: Mapping[str, str]
) -> list[_Word]:
    read = [_read_scope(name, known) for name in scopes]
    return read + [_read_role(name, known) for name in roles]


def _stated(words: Iterable[_Word]) -> tuple[bool, set[str]]:
    """Whether ``words`` speak of arbora's rights, and which of them they name.

    A name in the form of a right that nobody serves, such as a misspelled one, speaks of
    rights and names none. The registered page names choose pages of the web interface;
    they say nothing about rights.
    """
    words = [word for word in words if not _is_page(word)]
    named = {word.right for word in words if word.right}
    contained = {part for name in named for part in _CONTAINS.get(name, ())}
    return any(word.speaks for word in words), named | contained


def names_only_pages(scopes: Iterable[str], roles: Iterable[str] = ()) -> bool:
    """Whether page names are all that the token says about access."""
    words = _words(scopes, roles, scope_classes())
    return any(map(_is_page, words)) and not _stated(words)[0]


def unknown_rights(scopes: Iterable[str]) -> tuple[str, ...]:
    """The scopes that limit a token although arbora knows no right of that name."""
    known = scope_classes()
    read = ((name, _read_scope(name, known)) for name in scopes)
    return tuple(name for name, word in read if word.speaks and not word.right)


def effective_scopes(
    held: Iterable[str],
    scopes: Iterable[str],
    *,
    trusted: bool,
    roles: Iterable[str] = (),
) -> tuple[str, ...]:
    """The rights of one request: never more than the store, never more than the token.

    ``scopes`` are the scopes of the token, ``roles`` its roles and groups. ``trusted``
    says that the provider's client is listed as one that people sign in with.
    """
    known = scope_classes()
    rights = set(held) & set(known)
    speaks, named = _stated(_words(scopes, roles, known))
    if speaks:
        rights &= named
    elif not trusted:
        rights = {scope for scope in rights if known[scope] not in _GUARDED}
    return tuple(sorted(rights))
