"""The argument values that a tool's input schema fixes (ARBORA-OPS-R918.28).

An enum, a constant and a boolean are choices of the tool and no text of the caller, so an
approver may read them although the connector does not say which arguments are secret.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from itertools import islice
from typing import Any

__all__ = ["FixedValues", "fixed_values", "is_fixed"]

#: Pairs of an argument name and one allowed value, as JSON text.
type FixedValues = frozenset[tuple[str, str]]

_MAX_VALUES = 2048
_MAX_TEXT = 200
_MAX_DEPTH = 4
#: The parts of one schema that are read. A schema that needs more fixes nothing.
_MAX_VISITS = 4096
_DEFINITIONS = "#/$defs/"


def _resolved(spec: Any, schema: Mapping[str, Any]) -> Any:
    ref = spec.get("$ref") if isinstance(spec, Mapping) else None
    if not isinstance(ref, str) or not ref.startswith(_DEFINITIONS):
        return spec
    known = schema.get("$defs")
    if not isinstance(known, Mapping):
        return None
    return known.get(ref.removeprefix(_DEFINITIONS))


class _TooLarge(Exception):
    """The schema has more parts than arbora reads."""


def _branches(spec: Mapping[str, Any]) -> list[Any]:
    lists = (spec.get("anyOf"), spec.get("oneOf"))
    return [branch for named in lists if isinstance(named, list) for branch in named]


def _choices(spec: Mapping[str, Any]) -> list[Any]:
    """The values that ``spec`` itself allows, when it names each of them."""
    if spec.get("type") == "boolean":
        return [True, False]
    if "const" in spec:
        return [spec["const"]]
    named = spec.get("enum")
    return named if isinstance(named, list) else []


def _allowed(
    spec: Any, schema: Mapping[str, Any], visits: Iterator[int], depth: int = 0
) -> Iterator[Any]:
    if next(visits, None) is None:
        raise _TooLarge
    spec = _resolved(spec, schema)
    if not isinstance(spec, Mapping) or depth > _MAX_DEPTH:
        return
    yield from _choices(spec)
    for branch in _branches(spec):
        yield from _allowed(branch, schema, visits, depth + 1)


def _text(value: Any) -> str:
    """One scalar as JSON; empty for a structure and for a long text."""
    if not isinstance(value, str | int | float | bool | None):
        return ""
    text = json.dumps(value)
    return text if len(text) <= _MAX_TEXT else ""


def _read(found: Iterator[tuple[str, str]]) -> FixedValues:
    try:
        return frozenset(islice(found, _MAX_VALUES))
    except _TooLarge:
        return frozenset()


def fixed_values(schema: Any) -> FixedValues:
    """Each value that the schema of a tool fixes for one of its arguments."""
    declared = schema.get("properties") if isinstance(schema, Mapping) else None
    if not isinstance(declared, Mapping):
        return frozenset()
    visits = iter(range(_MAX_VISITS))
    found = (
        (str(name), text)
        for name, spec in declared.items()
        for text in map(_text, _allowed(spec, schema, visits))
        if text
    )
    return _read(found)


def is_fixed(name: str, value: Any, fixed: FixedValues) -> bool:
    """Whether ``value`` is one of the values that the schema fixes for ``name``."""
    return (name, _text(value)) in fixed
