"""Whether a text or the arguments of a call name an address that would be opened.

This makes plain cases visible to a person. It is no protection: words can be sent to a
known system too, and a name can be written in a way that nobody recognizes.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping
from typing import Any

__all__ = ["named_address", "names_address"]

_ADDRESS = re.compile(
    r"\b[a-z][a-z0-9+.-]*://|\bmailto:\S|\bwww\.\w|/dev/(?:tcp|udp)/"
    r"|(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])",
    re.IGNORECASE,
)
#: A graph query that sends a part of itself to another place. The place can be a variable
#: or a short name; one that is written out has a scheme already.
_SERVICE = re.compile(
    r"\bservice(?:\s|#[^\n]*\n)+(?:silent(?:\s|#[^\n]*\n)+)?(?:[?$]\w|[\w.-]*:)",
    re.IGNORECASE,
)
#: Graph queries and texts of a program may write a sign as its number.
_NUMBERED = re.compile(r"\\u([0-9a-f]{4})", re.IGNORECASE)
#: The place of a whole address. One with an account before the host, or with any sign
#: that programs read in different ways, does not match and stays an address.
_PLACE = re.compile(r"\b[a-z][a-z0-9+.-]*://([\w.-]+)(?::\d+)?(?=[/?#>\"'\s]|$)", re.I)
#: A host with a path, a port or a question behind it, without a scheme before it.
_HOST = re.compile(r"^\s*(?:[\w-]+\.)+[a-z]{2,}(?:[/?#]|:\d)", re.IGNORECASE)
#: A name or a path with a dot, or a port; one plain word is no address of the network.
_DOTTED = re.compile(r"\w[.:]\w")
#: An argument with one of these names is an address, however its value is written.
_NAMES = re.compile(
    r"(?:^|_)(?:url|uri|href|host|hostname|domain|endpoint|webhook|callback|link)s?$",
    re.IGNORECASE,
)


def named_address(text: str) -> bool:
    """Whether ``text`` has an address with its scheme, a number address or a device."""
    return _ADDRESS.search(text) is not None


def _leaves(value: Any, name: str = "") -> Iterator[tuple[str, str]]:
    """Every single value with the name of its argument, at any depth."""
    if isinstance(value, Mapping):
        for key, inner in value.items():
            yield "", str(key)
            yield from _leaves(inner, str(key))
    elif isinstance(value, list | tuple):
        for inner in value:
            yield from _leaves(inner, name)
    elif value not in (None, ""):
        yield name, str(value)


def _is_address(name: str, text: str) -> bool:
    return bool(
        named_address(text)
        or _SERVICE.search(text)
        or _HOST.match(text)
        or (_NAMES.search(name) and _DOTTED.search(text))
    )


def _without(text: str, own_hosts: Collection[str]) -> str:
    """``text`` in plain signs, without the places of the systems in ``own_hosts``."""
    plain = _NUMBERED.sub(lambda found: chr(int(found[1], 16)), text)
    return _PLACE.sub(
        lambda found: "" if found[1].lower() in own_hosts else found[0], plain
    )


def names_address(arguments: Any, own_hosts: Collection[str] = ()) -> bool:
    """Whether one of the arguments is or contains an address.

    One at a host in ``own_hosts`` is none: the words stay where they are.
    """
    return any(
        _is_address(name, _without(text, own_hosts))
        for name, text in _leaves(arguments)
    )
