"""What a token leaves of a person's rights (ARBORA-IDENTITY-R009.3).

The engine's store says what the person may do. The token can only narrow that: a client
which the provider limits stays limited. A token that states no right of arbora says
nothing about them, and the store counts. Providers write a right in several forms; what is
unclear limits, it never opens.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from urllib.parse import unquote

from .scope_registry import scope_classes

__all__ = [
    "effective_scopes",
    "names_only_pages",
    "resembling_rights",
    "role_names",
    "unknown_rights",
]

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
_OF_THE_SIGN_IN = frozenset(
    f"{path}userinfo.{part}"
    for path in ("", "https://www.googleapis.com/auth/")
    for part in ("email", "profile")
)
#: The last part of a scope that only opens arbora for a client, as providers name it.
_OPENS_ARBORA = frozenset(
    {"access", "access_as_user", "user_impersonation", ".default"}
)
#: What may stand before a right of arbora. Behind any other name it is not arbora's.
_OWN_PREFIXES = ("api://arbora/", "urn:arbora:", "arbora:", "arbora.", "arbora/")
#: The marks that divide the parts of a right, in the forms in which providers write it.
_MARKS = re.compile(r"[:._-]")
_PARTS = re.compile(r"[:._/-]+")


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


def _plain(name: str) -> str:
    """``name`` without what only its writing adds: capitals, wide letters, ``%3A``."""
    return unicodedata.normalize("NFKC", unquote(name)).casefold().strip()


def _without_own_prefix(name: str) -> str:
    prefix = next((own for own in _OWN_PREFIXES if name.startswith(own)), "")
    return name.removeprefix(prefix)


@lru_cache(maxsize=4)
def _by_form(rights: frozenset[str]) -> Mapping[str, str]:
    """Each right by its one form with ``:`` between its parts."""
    return MappingProxyType({_MARKS.sub(":", right): right for right in rights})


def _right_written(name: str, known: Mapping[str, str]) -> str:
    """The right that ``name`` is, whatever marks divide it: ``kg.read`` or ``kg_read``.

    The whole name must be the right. ``not:kg:admin`` and ``api://other/kg:admin`` are
    names of somebody else, and give nothing.
    """
    asked = _MARKS.sub(":", _without_own_prefix(name))
    return _by_form(frozenset(known)).get(asked, "")


def _contains_right(name: str, known: Mapping[str, str]) -> bool:
    """Whether a right stands somewhere in ``name``."""
    parts = f":{':'.join(_PARTS.split(name))}:"
    return any(f":{':'.join(_PARTS.split(right))}:" in parts for right in known)


def _opens_only(name: str, known: Mapping[str, str]) -> bool:
    """Whether a scope only lets its client in. With a right before it, it says more."""
    before, _, last = _without_own_prefix(name).rpartition("/")
    if last not in _OPENS_ARBORA:
        return False
    return not (_has_scope_form(before, known) or _contains_right(before, known))


def _read_scope(name: str, known: Mapping[str, str]) -> _Word:
    """A scope of the token. It was issued for arbora, so its form alone tells.

    A name without a separator and without a path belongs to the provider, such as
    ``openid``. Every other name speaks of rights, also one that arbora does not know.
    """
    plain = _plain(name)
    if plain in _OF_THE_SIGN_IN or _opens_only(plain, known):
        return _Word(False)
    right = _right_written(plain, known)
    return _Word(bool(right) or any(mark in plain for mark in ":./"), right)


def _read_role(name: str, known: Mapping[str, str]) -> _Word:
    """A role or a group of the token. An organization names those as it likes.

    ``fleet.operators`` and ``kg-admin`` are teams. So another form than arbora's own
    speaks of rights only when it is one that exists, or an address with one in it.
    """
    plain = _plain(name)
    right = _without_own_prefix(plain).replace(".", ":")
    if right in known:
        return _Word(True, right)
    return _Word(any((_has_scope_form(plain, known), _address_of_right(plain, known))))


def _address_of_right(plain: str, known: Mapping[str, str]) -> bool:
    address = plain.startswith("urn:") or "://" in plain
    return address and _contains_right(plain, known)


def role_names(roles: Iterable[str]) -> tuple[str, ...]:
    """The roles of a person, without any that could be read as a right."""
    known = scope_classes()
    return tuple(role for role in roles if not _read_role(role, known).speaks)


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


def resembling_rights(scopes: Iterable[str]) -> tuple[str, ...]:
    """The scopes that limit nobody but look like a right without its marks."""
    known = scope_classes()
    closed = {_MARKS.sub("", right) for right in known}
    return tuple(
        name
        for name in scopes
        if not _read_scope(name, known).speaks
        and _MARKS.sub("", _without_own_prefix(_plain(name))) in closed
    )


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
