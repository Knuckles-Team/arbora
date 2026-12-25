"""An argument that is given as one JSON text, opened once (ARBORA-OPS-R918.18).

A text inside such a text is not opened again: whoever shows the values says that there is
more. A text that can be read in two ways is not opened at all.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import Any

from scion_sdk.mcp.secret_arguments import mask_values, secret_values

from arbora.core.call_texts import parts_of

__all__ = ["MASK", "hides_more", "inner_of", "inner_secrets", "without_secrets"]

type Path = tuple[str, ...]

#: What the connector SDK puts in the place of a secret value.
MASK = "[REDACTED_SECRET]"
#: How a JSON text with values in it begins; ``[note]`` in a prompt is none.
_HOLDS_VALUES = re.compile(r'\s*(?:\{|\[\s*[\[{"])')
_IN_A_TEXT = re.compile(r'\s*"\s*(?:\{|\[)')
#: A line break as an approval item writes it out.
_WRITTEN_OUT = MappingProxyType({"n": "\n", "r": "\r", "t": "\t"})
#: An argument that holds all the others as one text.
_WHOLE_BODY = "params_json"
_DEEPEST = 64


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    read = dict(pairs)
    if len(read) != len(pairs):
        raise ValueError("a name stands twice")
    return read


def _no_number(name: str) -> Any:
    raise ValueError(f"{name} is no JSON")


def _is_deep(value: Any) -> bool:
    """Whether ``value`` holds more groups inside each other than anybody reads."""
    level = [value]
    for _ in range(_DEEPEST):
        level = [item for one in level for _name, item in parts_of(one)]
    return bool(level)


def _parsed(text: str) -> Any:
    try:
        # Not strict: a line break inside a value is still one value.
        read = json.loads(
            text,
            object_pairs_hook=_once,
            strict=False,
            # A number stays the text that was sent: a float would change its digits.
            parse_float=str,
            parse_int=str,
            parse_constant=_no_number,
        )
    except (ValueError, RecursionError):
        return None
    return None if _is_deep(read) else read


def _with_breaks(text: str) -> str:
    return re.sub(r"\\([nrt])", lambda found: _WRITTEN_OUT[found[1]], text)


def inner_of(text: str) -> Mapping[str, Any] | list[Any] | None:
    """The group or list that ``text`` is, or ``None``.

    The item of an approval writes line breaks out, so they are also read in that form.
    """
    if not text.lstrip().startswith(("{", "[")):
        return None
    read = _parsed(text)
    if read is None:
        read = _parsed(_with_breaks(text))
    return read if isinstance(read, dict | list) else None


def hides_more(text: str) -> bool:
    """Whether ``text`` looks like a JSON text, so values can stand in it."""
    return any((_HOLDS_VALUES.match(text), _IN_A_TEXT.match(text)))


def _leaves(value: Any, path: Path, *, opens: bool) -> Iterator[Any]:
    """What stands at ``path``; a text on the way there is opened once."""
    if isinstance(value, list | tuple):
        for item in value:
            yield from _leaves(item, path, opens=opens)
    elif not path:
        yield value
    elif isinstance(value, Mapping):
        yield from _leaves(value.get(path[0]), path[1:], opens=opens)
    elif isinstance(value, str):
        # What is not opened is told as the text it is, so nobody takes it for read.
        yield from _leaves_inside(value, path) if opens else (value,)


def _leaves_inside(text: str, path: Path) -> Iterator[Any]:
    inner = inner_of(text)
    if inner is not None:
        yield from _leaves(inner, path, opens=False)


def inner_secrets(given: Mapping[str, Any], declared: Iterable[Path]) -> frozenset[str]:
    """The texts at the ``declared`` paths, also where a JSON text stands on the way."""
    found = [leaf for path in declared for leaf in _leaves(given, path, opens=True)]
    return secret_values({"": found}, ("",))


def _below(path: Path, declared: Collection[Path]) -> set[Path]:
    """The ``declared`` paths that go on below ``path``, from there."""
    size = len(path)
    rest = {one[size:] for one in declared if one[:size] == path and one[size:]}
    return rest | set(declared) if path == (_WHOLE_BODY,) else rest


def without_secrets(
    value: Any, path: Path, declared: Collection[Path], secrets: Collection[str]
) -> Any:
    """``value`` of the argument ``path``; masked whole when a secret in it could stay.

    The connector declares a secret below this argument and the caller gave a text. It is
    shown only when it can be opened and nothing but a mask stands at each such place.
    """
    below = _below(path, declared)
    if not below or not isinstance(value, str) or not value.strip():
        return value
    shown = str(mask_values(value, secrets))
    inner = _parsed(shown)
    if not isinstance(inner, dict | list):
        return MASK
    left = (leaf for rest in below for leaf in _leaves(inner, rest, opens=False))
    return shown if all(leaf in (None, "", MASK) for leaf in left) else MASK
