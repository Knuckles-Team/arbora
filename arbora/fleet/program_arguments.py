"""Which tools of a pack take no text that their program would carry out (ARBORA-OPS-R867.24).

A tool that is named ``cmd`` and does one fixed thing is judged by what its pack states. One
that takes a command, a script or an expression does whatever that text says.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

from arbora.core.call_texts import told_by

__all__ = [
    "brings_a_program",
    "carries_program",
    "is_fixed_command",
    "names_a_program",
    "without_cmd",
]

_DEPTH = 12
_CLOSED = frozenset({"integer", "number", "boolean", "null"})
#: Words of an argument that holds something to carry out.
_CARRIED = re.compile(
    r"(?:command|cmd|expression|formula|code|quer(?:y|ies)|macro|script|program|lisp"
    r"|python|javascript|sql|eval)"
)
#: Longer words with one of these inside that say something else.
_OTHER = re.compile(
    r"descriptions?|(?:sub|super|tran)scripts?|(?:time|uni|bar|en|de)[ _-]?code[ds]?",
    re.IGNORECASE,
)
#: The name of another tool or field in a description is no word about this argument.
_REFERENCE = re.compile(r"\w+_\w+|\w+\.\w+")
#: Words in the name of a tool that starts something that was written elsewhere.
_STARTS = re.compile(
    r"script|macro|plugin|addon|extension|python|lisp|batch|automat(?:e|ion)"
    r"|(?:^|[_ -])(?:run|js|exec|eval)(?=[_ A-Z-]|$)",
    re.IGNORECASE,
)
_CMD = re.compile(r"(?:(?<=[_-])|^)cmd[_-](?=.)", re.IGNORECASE)


def without_cmd(tool: str) -> str:
    """The name without the word ``cmd`` before a name of its own; else unchanged."""
    return _CMD.sub("", tool)


def is_fixed_command(tool: str) -> bool:
    """Whether the name says one thing to do, and nothing that runs what others wrote."""
    return without_cmd(tool) != tool and not _STARTS.search(_OTHER.sub(" ", tool))


def names_a_program(text: str) -> bool:
    """Whether the name or description of an argument speaks of something to carry out."""
    return bool(_CARRIED.search(_OTHER.sub(" ", text).lower()))


def brings_a_program(arguments: Any) -> bool:
    """The same for the arguments of a call, also one that its schema does not name."""
    told = told_by(arguments, everything=True)
    return any(names_a_program(key) for one in told for key in (one.key, *one.above))


def carries_program(schema: Any) -> bool:
    """Whether an argument in ``schema`` is a free text that is carried out.

    A schema that nobody can read, or one that goes too deep, counts as one that does.
    """
    if not isinstance(schema, Mapping):
        return True
    return any(_is_carried(name, held) for name, held in _arguments(schema, _DEPTH))


def _is_carried(name: str, schema: Any) -> bool:
    if not isinstance(schema, Mapping):
        return True
    told = _REFERENCE.sub(" ", str(schema.get("description") or ""))
    says = names_a_program(name) or names_a_program(told)
    return says and _is_free(schema)


def _is_free(schema: Any) -> bool:
    """Whether the value is open: no closed list, no number and no yes or no."""
    if not isinstance(schema, Mapping):
        return True
    if "enum" in schema or "const" in schema:
        return False
    choices = schema.get("anyOf") or schema.get("oneOf")
    if choices:
        return any(map(_is_free, choices))
    named = schema.get("type")
    types = named if isinstance(named, list) and named else [named]
    return not _CLOSED.issuperset(map(str, types))


def _arguments(schema: Any, depth: int) -> Iterator[tuple[str, Any]]:
    """Each named argument at any depth; one without a readable form as such."""
    if not depth:
        yield "", None
        return
    for part in _parts(schema):
        named = part.get("properties")
        for name, held in (named if isinstance(named, Mapping) else {}).items():
            yield str(name), held
            yield from _arguments(held, depth - 1)


def _parts(schema: Any) -> Iterator[Mapping[str, Any]]:
    """The schema and what it is put together from."""
    waiting = [schema]
    while waiting:
        part = waiting.pop()
        if not isinstance(part, Mapping):
            continue
        yield part
        for key in ("anyOf", "oneOf", "allOf"):
            waiting.extend(part.get(key) or ())
        waiting.extend((part.get("items"), part.get("additionalProperties")))
        waiting.extend(_named(part, "$defs") + _named(part, "definitions"))


def _named(part: Mapping[str, Any], key: str) -> list[Any]:
    held = part.get(key)
    return list(held.values()) if isinstance(held, Mapping) else []
