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

__all__ = ["readable_parts", "tool_groups"]

_NO_ADDRESS = "[address not readable]"
_NO_TEXT = "[not readable]"
_NO_REFERENCE = "[not a valid reference]"
#: Where a secret lies, as the server registry accepts it.
_REFERENCE = re.compile(r"(?:env|vault|secret)://[A-Za-z0-9][A-Za-z0-9_./#-]*")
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


def _reference(text: str) -> str:
    """The place of a secret; a text that is no place could be the secret itself."""
    return text if _REFERENCE.fullmatch(text) else _NO_REFERENCE


def _hosts(names: Sequence[str]) -> list[str]:
    return [_text("host", name) for name in names]


#: How a part is shown; one without an entry is shown as it is, after the mask.
_AS: Mapping[str, Callable[[str], str | None]] = MappingProxyType(
    {
        "url": _address,
        "issuer": _address,
        "command": _command,
        "secret_ref": _reference,
    }
)
#: The same for a list of texts; any other list stays hidden.
_LIST_AS: Mapping[str, Callable[[Sequence[str]], list[str]]] = MappingProxyType(
    {"args": _words, "allowed_private_hosts": _hosts}
)
#: Tool names are put together in rows of this many characters.
_ROW = 400
#: Most rows of one group; the tools that run without a question get the most.
_ROWS = 6
_ROWS_UNATTENDED = 30


def _readable(name: str, value: Any) -> Any:
    """What is shown of one part, or ``None`` when it stays hidden."""
    if isinstance(value, str):
        return _AS.get(name, lambda text: _text(name, text))(value)
    if name in _LIST_AS and _is_texts(value):
        return _LIST_AS[name](value)
    return None


def _is_texts(value: Any) -> bool:
    return isinstance(value, list | tuple) and all(isinstance(v, str) for v in value)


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


def _tool(name: str) -> str:
    """A tool's name; quoted when it could be read as more than one."""
    return name if re.fullmatch(r"[\w.:/-]+", name, re.ASCII) else json.dumps(name)


def _in_rows(names: Collection[str]) -> list[list[str]]:
    rows: list[list[str]] = []
    room = 0
    for name in sorted(names):
        if len(name) + 2 > room:
            rows.append([])
            room = _ROW
        rows[-1].append(name)
        room -= len(name) + 2
    return rows


def _group(label: str, tools: Collection[str], most: int = _ROWS) -> dict[str, str]:
    """How many tools a group has and how many of them are cut, then the names in rows."""
    rows = _in_rows([_tool(name) for name in tools])[:most]
    cut = len(tools) - sum(map(len, rows))
    count = f"{len(tools)} tools" + f", {cut} of them not shown" * bool(cut)
    return {label: count} | {
        f"{label}[{i}]": ", ".join(row) for i, row in enumerate(rows)
    }


def _unattended(tools: Any, stated: Mapping[Any, Any]) -> dict[str, str]:
    """The tools that run without a question, and those of them without a stated effect."""
    if not _is_texts(tools):
        return {}
    unstated = set(tools) - set(stated)
    rows = _group("unattended", set(tools), _ROWS_UNATTENDED)
    return rows | (
        _group("unattended, effect not stated", unstated) if unstated else {}
    )


def tool_groups(params: Mapping[str, Any]) -> dict[str, str]:
    """What the admission of a server decides for its tools, grouped.

    ``unattended`` tools run without a question later; one without a stated effect counts
    as ``write``. A group says its number of tools, so an approver sees when names are
    missing from the bounded text.
    """
    given = params.get("effects")
    effects = given if isinstance(given, Mapping) else {}
    rows = _unattended(params.get("unattended"), effects)
    if not _is_texts(list(effects.values())):
        return rows
    for effect in sorted(set(effects.values())):
        tools = [str(tool) for tool, stated in effects.items() if stated == effect]
        rows |= _group(f"effects.{_tool(effect)}", tools)
    return rows
