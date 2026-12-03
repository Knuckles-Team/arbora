"""A ready-to-copy minimal example call for every operation (ARBORA-FLEET-R092.1).

The example is generated from the registry ``OpSpec`` params schema and never
hand-written, so an operation cannot lack one. ``params`` holds exactly the
required fields at their declared nesting, filled with the schema's declared
example or a type-valid placeholder.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, ValidationError

#: The placeholder a caller replaces with the plan reference of the preview.
PLAN_REF_PLACEHOLDER = "<plan_ref from the preview>"

#: The verbs whose call previews first and then resubmits.
PREVIEW_VERBS = frozenset({"write", "act", "manage"})

_MAX_DEPTH = 8


class ExampleUnavailable(ValueError):
    """The params schema cannot produce a valid example; names the operation."""

    code = "INVALID_ARGUMENT"

    def __init__(self, op_id: str, reason: str) -> None:
        super().__init__(f"{self.code}: no valid example for op {op_id}: {reason}")
        self.op_id = op_id
        self.reason = reason


def _resolve(schema: Mapping[str, Any], root: Mapping[str, Any]) -> Mapping[str, Any]:
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        target = root.get("$defs", {}).get(ref.removeprefix("#/$defs/"))
        if isinstance(target, Mapping):
            return {**target, **{k: v for k, v in schema.items() if k != "$ref"}}
    return schema


def _sample(parsed: Any) -> str:
    """One string that matches a parsed regular expression (smallest repeat)."""
    out: list[str] = []
    for code, arg in parsed:
        name = str(code)
        if name == "LITERAL":
            out.append(chr(arg))
        elif name == "ANY":
            out.append("a")
        elif name == "IN":
            out.append(_set_member(arg))
        elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            out.append(_sample(arg[2]) * arg[0])
        elif name == "SUBPATTERN":
            out.append(_sample(arg[3]))
        elif name == "BRANCH":
            out.append(_sample(arg[1][0]))
    return "".join(out)


def _set_member(items: Any) -> str:
    for code, arg in items:
        name = str(code)
        if name == "LITERAL":
            return chr(arg)
        if name == "RANGE":
            return chr(arg[0])
        if name == "CATEGORY":
            return "0" if "DIGIT" in str(arg) and "NOT" not in str(arg) else "a"
    return "a"


def _from_pattern(pattern: str) -> str | None:
    import re
    import re._parser as parser

    try:
        value = _sample(parser.parse(pattern))
    except (re.error, ValueError, IndexError):
        return None
    return value if re.search(pattern, value) else None


def _string(schema: Mapping[str, Any]) -> str:
    pattern = schema.get("pattern")
    if isinstance(pattern, str):
        matched = _from_pattern(pattern)
        if matched is not None:
            return matched
    fmt = schema.get("format")
    known = {
        "date-time": "2026-01-01T00:00:00Z",
        "date": "2026-01-01",
        "uri": "https://example.invalid/resource",
        "email": "user@example.invalid",
        "uuid": "00000000-0000-4000-8000-000000000000",
    }
    value = known.get(str(fmt), "example")
    minimum = int(schema.get("minLength", 0))
    maximum = schema.get("maxLength")
    if len(value) < minimum:
        value = (value * (minimum // len(value) + 1))[:minimum]
    if isinstance(maximum, int) and len(value) > maximum:
        value = value[:maximum]
    return value


def _number(schema: Mapping[str, Any], *, integer: bool) -> int | float:
    low = schema.get("minimum")
    if low is None and "exclusiveMinimum" in schema:
        low = schema["exclusiveMinimum"] + 1
    high = schema.get("maximum")
    value: int | float = low if isinstance(low, (int, float)) else 0
    if isinstance(high, (int, float)) and value > high:
        value = high
    return int(value) if integer else float(value)


def _array(schema: Mapping[str, Any], root: Mapping[str, Any], depth: int) -> list[Any]:
    count = int(schema.get("minItems", 0))
    items = schema.get("items")
    if count == 0 or not isinstance(items, Mapping):
        return []
    return [_value(items, root, depth + 1) for _ in range(count)]


def _required_names(schema: Mapping[str, Any]) -> tuple[str, ...]:
    """The fields the example must carry: the required ones, or else the first
    alternative of a declared one-of-required (``anyOf``/``oneOf`` of ``required``)."""
    required = tuple(schema.get("required", ()))
    if required:
        return required
    for key in ("anyOf", "oneOf"):
        for option in schema.get(key, ()):
            if _only_required(option):
                return tuple(option["required"])
    return ()


def _only_required(option: Any) -> bool:
    return (
        isinstance(option, Mapping)
        and bool(option.get("required"))
        and set(option) == {"required"}
    )


def _object(
    schema: Mapping[str, Any], root: Mapping[str, Any], depth: int
) -> dict[str, Any]:
    properties = schema.get("properties", {})
    found = {
        name: _value(properties.get(name, {}), root, depth + 1)
        for name in _required_names(schema)
    }
    extra = schema.get("additionalProperties")
    if not found and int(schema.get("minProperties", 0)) > 0:
        shape = extra if isinstance(extra, Mapping) else {}
        found["example"] = _value(shape, root, depth + 1)
    return found


def _alternatives(schema: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """The value alternatives of ``anyOf``/``oneOf``: not null, not one-of-required."""
    return [
        option
        for option in schema.get(key, ())
        if isinstance(option, Mapping)
        and option.get("type") != "null"
        and not _only_required(option)
    ]


def _variant(
    schema: Mapping[str, Any], root: Mapping[str, Any], depth: int
) -> Any | None:
    for key in ("anyOf", "oneOf"):
        options = _alternatives(schema, key)
        if options:
            return _value(options[0], root, depth + 1)
    return None


def _typed(schema: Mapping[str, Any], root: Mapping[str, Any], depth: int) -> Any:
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((item for item in kind if item != "null"), None)
    if kind == "string":
        return _string(schema)
    if kind in ("integer", "number"):
        return _number(schema, integer=kind == "integer")
    if kind == "boolean":
        return False
    if kind == "array":
        return _array(schema, root, depth)
    if kind == "object" or "properties" in schema:
        return _object(schema, root, depth)
    return "example"


def _value(schema: Mapping[str, Any], root: Mapping[str, Any], depth: int) -> Any:
    if depth > _MAX_DEPTH:
        return None
    schema = _resolve(schema, root)
    if "const" in schema:
        return schema["const"]
    examples = schema.get("examples")
    if isinstance(examples, list) and examples:
        return examples[0]
    if schema.get("enum"):
        return schema["enum"][0]
    if "default" in schema and schema["default"] is not None:
        return schema["default"]
    chosen = _variant(schema, root, depth)
    return chosen if chosen is not None else _typed(schema, root, depth)


@lru_cache(maxsize=4096)
def _model_params(op_id: str, model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    params = _value(schema, schema, 0)
    try:
        model.model_validate(params, extra="forbid")
    except ValidationError as exc:
        fields = [".".join(map(str, item["loc"])) for item in exc.errors()]
        raise ExampleUnavailable(op_id, f"invalid fields {fields}") from exc
    return dict(params)


def _example_params(op: Any) -> dict[str, Any]:
    model = op.params
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        return {}  # engine-validated schema: the catalog carries none to fill
    return copy.deepcopy(_model_params(op.id, model))


def minimal_example(op: Any) -> dict[str, Any]:
    """The example call of ``op``: ``{tool, arguments: {op, params}}``.

    A write, act or manage operation also carries ``example_execute``, the
    resubmit form with ``plan_ref`` and ``execute: true``.
    """
    params = _example_params(op)
    verb = op.verb.value
    found: dict[str, Any] = {
        "example": {"tool": verb, "arguments": {"op": op.id, "params": params}}
    }
    if verb in PREVIEW_VERBS:
        found["example_execute"] = {
            "tool": verb,
            "arguments": {
                "op": op.id,
                "params": params,
                "plan_ref": PLAN_REF_PLACEHOLDER,
                "execute": True,
            },
        }
    return found


def fleet_example(item: Mapping[str, Any]) -> dict[str, Any]:
    """The same shape for one fleet tool entry, called through ``fleet.call``."""
    schema = item.get("input_schema")
    filled = _value(schema, schema, 0) if isinstance(schema, Mapping) else {}
    arguments = {
        "server": str(item.get("server") or ""),
        "tool": str(item.get("name") or item.get("tool") or ""),
        "arguments": dict(filled) if isinstance(filled, Mapping) else {},
    }
    call = {"tool": "act", "arguments": {"op": "fleet.call", "params": arguments}}
    resubmit = {
        "tool": "act",
        "arguments": {
            "op": "fleet.call",
            "params": arguments,
            "plan_ref": PLAN_REF_PLACEHOLDER,
            "execute": True,
        },
    }
    return {"example": call, "example_execute": resubmit}
