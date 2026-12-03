"""A refusal names the exact fix (ARBORA-FLEET-R092.2).

``fix_details`` builds the typed refusal ``details`` from the operation's params
schema and the offending arguments: the expected shape, the missing fields, the
unknown fields with their closest valid name, the allowed values of an enum
field and the ready-to-copy example call. It adds no refusal code; the codes
stay those of the one taxonomy. It reads only schema names and the names the
caller sent, never a value the caller sent.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from arbora.api.mcp.examples import minimal_example

_MAX_FIELDS = 64
_MAX_VALUES = 32
_MAX_DEPTH = 3


def _resolve(schema: Mapping[str, Any], root: Mapping[str, Any]) -> Mapping[str, Any]:
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        target = root.get("$defs", {}).get(ref.removeprefix("#/$defs/"))
        if isinstance(target, Mapping):
            return target
    return schema


def _variants(schema: Mapping[str, Any], root: Mapping[str, Any]) -> list[Any]:
    """The schema itself, or its non-null alternatives."""
    options = [
        _resolve(option, root)
        for key in ("anyOf", "oneOf")
        for option in schema.get(key, ())
        if isinstance(option, Mapping) and option.get("type") != "null"
    ]
    return options or [schema]


def _type_name(schema: Mapping[str, Any], root: Mapping[str, Any]) -> str:
    kinds: list[str] = []
    for variant in _variants(_resolve(schema, root), root):
        kind = variant.get("type")
        if isinstance(kind, list):
            kinds.extend(str(item) for item in kind if item != "null")
        elif isinstance(kind, str):
            kinds.append(kind)
        elif "enum" in variant:
            kinds.append("enum")
    return "|".join(dict.fromkeys(kinds)) or "any"


def _object_variant(
    schema: Mapping[str, Any], root: Mapping[str, Any]
) -> Mapping[str, Any] | None:
    for variant in _variants(_resolve(schema, root), root):
        if isinstance(variant.get("properties"), Mapping):
            return variant
    return None


def _enum_values(schema: Mapping[str, Any], root: Mapping[str, Any]) -> list[Any]:
    for variant in _variants(_resolve(schema, root), root):
        values = variant.get("enum")
        if isinstance(values, list) and values:
            return values[:_MAX_VALUES]
    return []


def expected_shape(
    schema: Mapping[str, Any], root: Mapping[str, Any], depth: int = 0
) -> list[dict[str, Any]]:
    """The params schema reduced to field, type and required flag at its nesting."""
    body = _object_variant(schema, root)
    if body is None:
        return []
    required = set(body.get("required", ()))
    shape: list[dict[str, Any]] = []
    for name, child in list(body["properties"].items())[:_MAX_FIELDS]:
        row: dict[str, Any] = {
            "field": name,
            "type": _type_name(child, root),
            "required": name in required,
        }
        nested = expected_shape(child, root, depth + 1) if depth < _MAX_DEPTH else []
        if nested:
            row["fields"] = nested
        shape.append(row)
    return shape


def _closest(name: str, names: Sequence[str]) -> str | None:
    found = difflib.get_close_matches(name, list(names), n=1, cutoff=0.5)
    return found[0] if found else None


def _walk(
    schema: Mapping[str, Any],
    root: Mapping[str, Any],
    given: Mapping[str, Any],
    path: str,
    out: dict[str, Any],
    depth: int,
) -> None:
    body = _object_variant(schema, root)
    if body is None or depth > _MAX_DEPTH:
        return
    properties: Mapping[str, Any] = body["properties"]
    for name in body.get("required", ()):
        if name not in given:
            out["missing"].append(f"{path}{name}")
    for name, value in given.items():
        child = properties.get(name)
        if child is None:
            if body.get("additionalProperties") in (None, False):
                closest = _closest(str(name), list(properties))
                out["unknown"].append(
                    {"field": f"{path}{str(name)[:128]}", "closest": closest}
                )
            continue
        _check_value(child, root, value, f"{path}{name}", out, depth)
    for name, child in properties.items():
        if name not in given and name in body.get("required", ()):
            values = _enum_values(child, root)
            if values:
                out["valid_values"][f"{path}{name}"] = values


def _check_value(
    child: Mapping[str, Any],
    root: Mapping[str, Any],
    value: Any,
    path: str,
    out: dict[str, Any],
    depth: int,
) -> None:
    values = _enum_values(child, root)
    if values and value not in values:
        out["valid_values"][path] = values
    elif isinstance(value, Mapping):
        _walk(child, root, value, f"{path}.", out, depth + 1)


def fix_details(
    op: Any, arguments: Mapping[str, Any], *, misplaced: Sequence[str] = ()
) -> dict[str, Any]:
    """Typed refusal details: shape, missing, unknown, valid values and example."""
    model = op.params
    details: dict[str, Any] = {"example": minimal_example(op)["example"]}
    if misplaced:
        names = [str(name)[:128] for name in misplaced][:_MAX_FIELDS]
        details["misplaced"] = names
        details["example"] = {
            "tool": op.verb.value,
            "arguments": {
                "op": op.id,
                "params": {name: f"<your value for {name}>" for name in names},
            },
        }
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        return details
    schema = model.model_json_schema()
    found: dict[str, Any] = {"missing": [], "unknown": [], "valid_values": {}}
    _walk(schema, schema, arguments, "", found, 0)
    details["expected_shape"] = expected_shape(schema, schema)
    for key, value in found.items():
        if value:
            details[key] = value
    return details
