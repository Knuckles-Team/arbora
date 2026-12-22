"""The parts an approver reads of an argument that holds free configuration.

The address of a server, the command it starts and the issuer of a sign-in provider decide
what an approval means, so they are shown; every other part is listed by its name
(ARBORA-OPS-R918.18). An address is shown without its user part, query and fragment; its path
is shown. A value after a flag or a name of a credential is masked by the SDK's rule, and a
text with characters that do not print is not shown.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import Any
from urllib.parse import SplitResult, urlsplit

from scion_sdk.privacy import sanitize_tool_response

__all__ = ["readable_parts"]

_NO_ADDRESS = "[address not readable]"
_NO_TEXT = "[not readable]"
#: ``user:password@host`` without a scheme; an image that names its digest is none.
_SIGNED_IN = re.compile(r"[^/@]*:[^@]*@(?!sha256:)")


def _address(text: str) -> str | None:
    """Scheme, host, port and path of ``text``, or ``None`` when that cannot be read."""
    if "\\" in text or not text.isprintable() or " " in text:
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if not parts.scheme or not parts.hostname:
        return None
    shown = f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}{parts.path}"
    left = [name for name, there in _left_out(parts) if there]
    return f"{shown} [{', '.join(left)} not shown]" if left else shown


def _left_out(parts: SplitResult) -> Iterator[tuple[str, bool]]:
    yield "user part", "@" in parts.netloc
    yield "query", bool(parts.query)
    yield "fragment", bool(parts.fragment)


def _masked(name: str, value: str) -> str:
    """``value`` as the SDK lets it be shown under ``name``."""
    key = name.lstrip("-").replace("-", "_")
    return str(sanitize_tool_response({key: value})[key])


def _text(name: str, value: str) -> str:
    return _masked(name, value) if value.isprintable() else _NO_TEXT


def _is_address(text: str) -> bool:
    return "://" in text or _SIGNED_IN.match(text) is not None


def _holds_address(word: str, name: str) -> bool:
    """Whether ``word`` is an address, though its password or query may hold a ``=``."""
    return _is_address(name) or (":" in name and _is_address(word))


def _word(word: str, before: str) -> str:
    """One word of a command line, read together with the word before it.

    A word is an address when its first part is one: a ``=`` after that is in the query.
    """
    name, given, value = word.partition("=")
    if _holds_address(word, name):
        return _address(word) or _NO_ADDRESS
    if given:
        return f"{_text('word', name)}={_text(name, _word(value, ''))}"
    return _text(before if before.startswith("-") else "word", word)


def _words(words: Sequence[str]) -> list[str]:
    return [
        _word(word, before) for before, word in zip(["", *words], words, strict=False)
    ]


def _line(text: str) -> str:
    return " ".join(_words(text.split()))


def _command(text: str) -> str:
    return _line(text) if text.isprintable() else _NO_TEXT


#: How a part is shown; one without an entry is shown as it is, after the mask.
_AS: Mapping[str, Callable[[str], str | None]] = MappingProxyType(
    {"url": _address, "issuer": _address, "command": _command}
)


def _readable(name: str, value: Any) -> Any:
    """What is shown of one part, or ``None`` when it stays hidden."""
    if isinstance(value, str):
        return _AS.get(name, lambda text: _text(name, text))(value)
    if name == "args" and isinstance(value, list | tuple):
        return _words(value) if all(isinstance(word, str) for word in value) else None
    return None


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """One JSON object; a name given twice could be read in two ways."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a name is given twice")
    return found


def _document(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value, object_pairs_hook=_once)
    except (ValueError, RecursionError):
        return None


def readable_parts(
    value: Any, names: Collection[str]
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The shown and the hidden parts of ``value``; ``None`` when it is no configuration."""
    given = _document(value)
    if not isinstance(given, Mapping) or not given:
        return None
    read = {name: _readable(name, given[name]) for name in names if name in given}
    shown = {name: part for name, part in read.items() if part is not None}
    return shown, {k: v for k, v in given.items() if k not in shown}
