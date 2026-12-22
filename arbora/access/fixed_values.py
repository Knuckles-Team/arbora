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
_DEFINITIONS = "#/$defs/"


def _resolved(spec: Any, schema: Mapping[str, Any]) -> Any:
    ref = spec.get("$ref") if isinstance(spec, Mapping) else None
    if not isinstance(ref, str) or not ref.startswith(_DEFINITIONS):
        return spec
    return (schema.get("$defs") or {}).get(ref.removeprefix(_DEFINITIONS))


def _choices(spec: Mapping[str, Any]) -> list[Any]:
    """The values that ``spec`` itself allows, when it names each of them."""
    if spec.get("type") == "boolean":
        return [True, False]
    if "const" in spec:
        return [spec["const"]]
    named = spec.get("enum")
    return named if isinstance(named, list) else []


def _allowed(spec: Any, schema: Mapping[str, Any], depth: int = 0) -> Iterator[Any]:
    spec = _resolved(spec, schema)
    if not isinstance(spec, Mapping) or depth > _MAX_DEPTH:
        return
    yield from _choices(spec)
    for key in ("anyOf", "oneOf"):
        for branch in spec.get(key) or ():
            yield from _allowed(branch, schema, depth + 1)


def _text(value: Any) -> str:
    """One scalar as JSON; empty for a structure and for a long text."""
    if not isinstance(value, str | int | float | bool | None):
        return ""
    text = json.dumps(value)
    return text if len(text) <= _MAX_TEXT else ""


def fixed_values(schema: Any) -> FixedValues:
    """Each value that the schema of a tool fixes for one of its arguments."""
    declared = schema.get("properties") if isinstance(schema, Mapping) else None
    if not isinstance(declared, Mapping):
        return frozenset()
    found = (
        (str(name), text)
        for name, spec in declared.items()
        for text in map(_text, _allowed(spec, schema))
        if text
    )
    return frozenset(islice(found, _MAX_VALUES))


def is_fixed(name: str, value: Any, fixed: FixedValues) -> bool:
    """Whether ``value`` is one of the values that the schema fixes for ``name``."""
    return (name, _text(value)) in fixed
