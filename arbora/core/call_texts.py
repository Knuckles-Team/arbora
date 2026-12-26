"""What the arguments of a connector call say, read once for every rule about money.

A value can stand below other values, in a JSON text, or under letters that only look like
others. What can not be read to its end is told as ``UNREADABLE``, never left out.
"""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from typing import Any, NamedTuple
from urllib.parse import unquote

__all__ = [
    "HOLDS_JSON",
    "UNREADABLE",
    "Told",
    "beside_the_loop",
    "decoded",
    "is_broken",
    "is_choice",
    "normal",
    "opened",
    "parts_of",
    "plain",
    "told_by",
]

#: Deeper than this nobody reads the arguments.
_DEPTH = 5
#: The word in front makes it count as spending wherever words are judged.
UNREADABLE = "pay: too deep to read"
#: Arguments with more signs and values than this are judged beside the serving loop.
_LONG = 65_536
#: Arguments that may hold the real ones as one text.
HOLDS_JSON = ("json", "params", "arguments", "args", "payload", "input", "body")
#: Arguments with which one tool chooses among several operations.
_CHOOSES = frozenset(
    "op operation action command cmd tool method function verb type mode operationname "
    "actionname actiontype operationtype commandname toolname methodname "
    "functionname".split()
)


class Told(NamedTuple):
    #: The argument that holds the value, in small letters without any sign.
    key: str
    value: Any
    #: Whether it, or an argument above it, chooses an operation.
    chooses: bool
    #: The arguments above it, outermost first.
    above: tuple[str, ...] = ()


def plain(key: str) -> str:
    return re.sub(r"[^a-z]", "", normal(key).lower())


def normal(text: str) -> str:
    """The text with ordinary letters for their wide or styled forms, without hidden signs."""
    if text.isascii():
        return text
    shown = unicodedata.normalize("NFKC", text)
    return "".join(sign for sign in shown if unicodedata.category(sign) != "Cf")


def is_choice(key: str) -> bool:
    name = plain(key)
    return name in _CHOOSES or name.removesuffix("s") in _CHOOSES


def parts_of(value: Any) -> list[tuple[str, Any]]:
    if isinstance(value, Mapping):
        return [(str(key), item) for key, item in value.items()]
    return [("", item) for item in value] if isinstance(value, (list, tuple)) else []


def _from_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return text


def _is_json(value: Any) -> bool:
    return isinstance(value, str) and value.lstrip().startswith(("{", "[", '"'))


def opened(value: Any) -> Any:
    """What stands in a JSON text, also when that is again a JSON text."""
    for _ in range(_DEPTH):
        inner = _from_json(value) if _is_json(value) else value
        if inner is value or inner == value:
            return value
        value = inner
    return {True: UNREADABLE, False: value}[_is_json(value)]


def is_broken(text: str) -> bool:
    """Whether a text begins as JSON and is none."""
    return text.lstrip().startswith(("{", "["))


def decoded(text: str) -> str:
    """The address as its server reads it, also when it is encoded more than once."""
    for _ in range(_DEPTH):
        inner = unquote(text)
        if inner == text:
            return text
        text = inner
    return UNREADABLE


def _is_long(arguments: Any) -> bool:
    """Whether to read them takes a while; it stops counting as soon as that is known."""
    left, waiting = _LONG, [arguments]
    while waiting:
        value = waiting.pop()
        left -= len(value) if hasattr(value, "__len__") else 1
        if left < 0:
            return True
        waiting += [one for pair in parts_of(value) for one in pair]
    return False


async def beside_the_loop[Found](arguments: Any, judge: Callable[[], Found]) -> Found:
    """What ``judge`` says of the arguments, without holding up other callers for long ones."""
    if _is_long(arguments):
        return await asyncio.to_thread(judge)
    return judge()


def told_by(arguments: Any, *, everything: bool) -> Iterator[Told]:
    """Each value of the arguments at any depth.

    ``everything`` also opens a JSON text under a name that does not announce one. That is
    for a tool that passes on what it gets; elsewhere such a text may be a message.
    """
    return _walk(Told("", arguments, False), "", _DEPTH, everything)


def _walk(at: Told, name: str, depth: int, everything: bool) -> Iterator[Told]:
    opens = everything or name.lower().endswith(HOLDS_JSON)
    value = opened(at.value) if opens else at.value
    parts = parts_of(value)
    if parts and not depth:
        yield Told("", UNREADABLE, True)
        return
    if not isinstance(value, (Mapping, list, tuple)):
        yield at._replace(value=value)
    for key, item in parts:
        choosing = at.chooses or is_choice(key)
        inner = Told(plain(key) or at.key, item, choosing, (*at.above, at.key))
        yield from _walk(inner, key or name, depth - 1, everything)
