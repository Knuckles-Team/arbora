"""Whether a text or the arguments of a call name an address that would be opened.

This makes plain cases visible to a person. It is no protection: words can be sent to a
known system too, and a name can be written in a way that nobody recognizes.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

__all__ = ["named_address", "names_address"]

_ADDRESS = re.compile(
    r"\b(?:https?|ftps?|sftp|wss?|ssh|git|file)://|\bmailto:\S|\bwww\.\w|/dev/(?:tcp|udp)/"
    r"|(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])",
    re.IGNORECASE,
)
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


def names_address(arguments: Any) -> bool:
    """Whether one of the arguments is or contains an address."""
    return any(
        named_address(text)
        or _HOST.match(text)
        or (_NAMES.search(name) and _DOTTED.search(text))
        for name, text in _leaves(arguments)
    )
