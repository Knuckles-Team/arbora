"""Refusals of a name that does not exist: the near names, the shape, the count.

An unknown operation, tool, argument or value is refused before it runs
(ARBORA-FLEET-R170.4). The refusal carries names and schema parts, never a value that the
caller sent.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.ecosystem.nearest import nearest
from arbora.observability.gateway_metrics import REFUSED_NAMES

__all__ = ["argument_fault", "count_refused"]

_MOST_FIELDS = 64
_KINDS: Mapping[str, str] = MappingProxyType(
    {
        "UNKNOWN_OP": "operation",
        "VERB_MISMATCH": "verb",
        "UNKNOWN_TOOL": "tool",
        "INVALID_ARGUMENT": "argument",
    }
)


def count_refused(code: object) -> None:
    """Count a refusal of something that does not exist; others are not counted here."""
    if kind := _KINDS.get(str(code)):
        REFUSED_NAMES.labels(kind=kind).inc()


def _closed(schema: Mapping[str, Any]) -> bool:
    """Whether the schema names every argument that there is.

    One that is composed of parts, or that says that more may come, does not.
    """
    more = schema.get("additionalProperties", False)
    composed = ("$ref", "allOf", "anyOf", "oneOf", "patternProperties")
    return more is False and not any(part in schema for part in composed)


def _choices(node: Any) -> list[Any] | None:
    """The values that a field may have, where its schema lists them."""
    if not isinstance(node, Mapping):
        return None
    if isinstance(node.get("enum"), (list, tuple)):
        return list(node["enum"])
    return [node["const"]] if "const" in node else None


def _shape(properties: Mapping[str, Any], required: Iterable[str]) -> dict[str, Any]:
    must = set(required)
    return {
        name: {
            "type": str((node if isinstance(node, Mapping) else {}).get("type", "any")),
            "required": name in must,
        }
        for name, node in list(properties.items())[:_MOST_FIELDS]
    }


def _unlisted(
    properties: Mapping[str, Any], given: Mapping[str, Any]
) -> dict[str, Any]:
    """The listed values of each given field whose value is not among them."""
    listed = {name: _choices(properties.get(name)) for name in given}
    return {name: v for name, v in listed.items() if v and given[name] not in v}


def _unknown(
    names: Iterable[str], properties: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Each name that the tool does not have, with the one most like it."""
    strange = [name for name in names if name not in properties][:_MOST_FIELDS]
    near = {name: nearest(name, properties, most=1) for name in strange}
    return [
        {"field": name[:128], "closest": found[0] if found else None}
        for name, found in near.items()
    ]


def argument_fault(schema: Any, arguments: Any) -> dict[str, Any] | None:
    """What is wrong with the arguments of a tool, or ``None``.

    Only what is certain counts: an argument that the tool does not have, one that is
    missing, a value outside a list. Whether a text can stand for a number, the tool says.
    """
    if not isinstance(schema, Mapping) or not schema.get("properties"):
        return None
    properties, required = schema["properties"], schema.get("required") or ()
    given = arguments if isinstance(arguments, Mapping) else {}
    found = _wrong(schema, properties, required, given)
    if not found:
        return None
    return {
        "reason": "the arguments do not fit the schema of the tool; nothing was sent",
        "expected_shape": _shape(properties, required),
        **found,
    }


def _wrong(
    schema: Mapping[str, Any],
    properties: Mapping[str, Any],
    required: Iterable[str],
    given: Mapping[str, Any],
) -> dict[str, Any]:
    listed = _unlisted(properties, given)
    wrong: dict[str, Any] = {
        "missing": [name for name in required if name not in given],
        "invalid": sorted(listed),
        "unknown": _unknown(given, properties) if _closed(schema) else [],
        "valid_values": listed,
    }
    return {name: what for name, what in wrong.items() if what}
