"""A ready-to-copy minimal example call for every operation (ARBORA-FLEET-R092.1).

The example is generated from the operation's params schema, never written by
hand: ``params`` holds exactly the required fields, each filled with the
schema's declared example, default, constant or first enum value, else a
type-valid placeholder. An engine operation's params are a reference; it is
resolved against the engine's generated request models, so an engine operation
gets the same example as any other.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

#: The write-class tools preview first and resubmit with the issued plan.
WRITE_TOOLS = frozenset({"write", "act", "manage"})
PLAN_REF_PLACEHOLDER = "<plan_ref from the preview>"

_STRINGS = (
    "example",
    "a",
    "1",
    "x" * 64,
    "sha256:" + "0" * 64,
    "https://example.test/a",
    "a.b",
    "tenant:one",
    "2026-01-01T00:00:00Z",
    "00000000-0000-4000-8000-000000000000",
)
_DEPTH = 14


class ExampleUnavailable(ValueError):
    """The params schema cannot produce a valid example (``INVALID_ARGUMENT``)."""

    code = "INVALID_ARGUMENT"

    def __init__(self, op_id: str, reason: str) -> None:
        super().__init__(f"{op_id}: {reason}")
        self.op_id = op_id
        self.reason = reason


def engine_params_model(method: str) -> type[BaseModel] | None:
    """The generated request model of one engine method, or ``None`` when it takes none."""
    from medulla.generated import models

    found = getattr(models, f"Method{method}Params", None)
    return found if isinstance(found, type) and issubclass(found, BaseModel) else None


def params_model(op: Any) -> type[BaseModel] | None:
    """The pydantic model that validates ``op``'s params, resolving an engine reference."""
    model = op.params
    if isinstance(model, type) and issubclass(model, BaseModel):
        return model
    method = getattr(model, "method", None)
    return engine_params_model(method) if method else None


def _resolve(node: Mapping[str, Any], defs: Mapping[str, Any]) -> Mapping[str, Any]:
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        return _resolve(defs.get(ref.rsplit("/", 1)[-1], {}), defs)
    return node


def _repeat(arg: Any) -> str:
    low, _high, body = arg
    return _sample(body) * low


def _category(arg: Any) -> str:
    import re._constants as const

    return "0" if arg is const.CATEGORY_DIGIT else "a"


def _atoms() -> dict[Any, Any]:
    import re._constants as const

    return {
        const.LITERAL: chr,
        const.IN: _member,
        const.MAX_REPEAT: _repeat,
        const.MIN_REPEAT: _repeat,
        const.SUBPATTERN: lambda arg: _sample(arg[3]),
        const.BRANCH: lambda arg: _sample(arg[1][0]),
        const.ANY: lambda _arg: "a",
        const.CATEGORY: _category,
    }


def _sample(parsed: Any) -> str:
    """One string that the parsed regular expression accepts."""
    atoms = _atoms()
    return "".join(atoms[op](arg) for op, arg in parsed if op in atoms)


def _member(items: Any) -> str:
    import re._constants as const

    for op, arg in items:
        if op is const.LITERAL:
            return chr(arg)
        if op is const.RANGE:
            return chr(arg[0])
        if op is const.CATEGORY:
            return "0" if arg is const.CATEGORY_DIGIT else "a"
    return "a"


def _from_pattern(pattern: str) -> str | None:
    import re._parser as parser

    try:
        candidate = _sample(parser.parse(pattern))
    except (re.error, ValueError, TypeError, RecursionError):
        return None
    return candidate if re.search(pattern, candidate) else None


def _string(node: Mapping[str, Any]) -> Any:
    if node.get("format") == "binary":
        return [0]  # engine octets travel as an integer array on the JSON wire
    if node.get("contentEncoding") == "base64":
        return "AAAA"
    pattern, low, high = (
        node.get("pattern"),
        node.get("minLength", 0),
        node.get("maxLength"),
    )
    sampled = _from_pattern(pattern) if pattern else None
    for candidate in (*((sampled,) if sampled else ()), *_STRINGS):
        padded = candidate + "x" * max(0, low - len(candidate))
        if high is not None:
            padded = padded[:high]
        if pattern is None or re.search(pattern, padded):
            return padded
    raise ValueError(f"no placeholder satisfies {pattern!r}")


def _number(node: Mapping[str, Any], integer: bool) -> int | float:
    low = node.get("minimum", node.get("exclusiveMinimum"))
    value: int | float = 1 if low is None else low
    if "exclusiveMinimum" in node and value == node["exclusiveMinimum"]:
        value += 1
    if "maximum" in node and value > node["maximum"]:
        value = node["maximum"]
    return int(value) if integer else float(value)


def _flatten(node: Mapping[str, Any], defs: Mapping[str, Any]) -> Mapping[str, Any]:
    """An object node with its properties, taking the first branch of a union root."""
    node = _resolve(node, defs)
    if node.get("properties"):
        return node
    for combined in ("allOf", "oneOf", "anyOf"):
        for option in node.get(combined, ()):
            option = _resolve(option, defs)
            if option.get("type") != "null":
                return _flatten(option, defs)
    return node


#: Arguments that hold the properties of a node or an edge, as the engine packs them.
_PACKED_MAPS = (
    "props_msgpack",
    "properties_msgpack",
    "updates_msgpack",
    "conditions_msgpack",
)


def _field(
    name: str, node: Mapping[str, Any], defs: Mapping[str, Any], depth: int
) -> Any:
    """The value of one field; octets that hold properties are an empty map."""
    value = _value(node, defs, depth)
    return [0x80] if value == [0] and name.endswith(_PACKED_MAPS) else value


def _object(
    node: Mapping[str, Any], defs: Mapping[str, Any], depth: int
) -> dict[str, Any]:
    if node.get("examples") and isinstance(node["examples"][0], dict):
        return dict(node["examples"][0])
    node = _flatten(node, defs)
    properties = node.get("properties", {})
    built = {
        name: _field(name, properties.get(name, {}), defs, depth - 1)
        for name in node.get("required", ())
    }
    extra = node.get("additionalProperties")
    if not built and node.get("minProperties"):
        built["example"] = (
            _value(extra, defs, depth - 1) if isinstance(extra, Mapping) else "example"
        )
    return built


def _array(node: Mapping[str, Any], defs: Mapping[str, Any], depth: int) -> list[Any]:
    count = node.get("minItems", 0)
    return [_value(node.get("items", {}), defs, depth - 1) for _ in range(count)]


def _typed(
    node: Mapping[str, Any], kind: str, defs: Mapping[str, Any], depth: int
) -> Any:
    if kind == "string":
        return _string(node)
    if kind in ("integer", "number"):
        return _number(node, kind == "integer")
    if kind == "boolean":
        return False
    if kind == "array":
        return _array(node, defs, depth)
    if kind == "object":
        return _object(node, defs, depth)
    raise ValueError(f"unsupported type {kind!r}")


def _first_option(node: Mapping[str, Any], defs: Mapping[str, Any]) -> Any:
    """The first non-null branch of a union, or ``None``."""
    for combined in ("anyOf", "oneOf", "allOf"):
        for option in node.get(combined, ()):
            if _resolve(option, defs).get("type") != "null":
                return option
    return None


def _declared(node: Mapping[str, Any]) -> Any:
    """A value the schema itself names (const, default, example, enum), or ``None``."""
    for key in ("const", "default"):
        if node.get(key) is not None:
            return node[key]
    for key in ("examples", "enum"):
        if node.get(key):
            return node[key][0]
    return None


def _kind(node: Mapping[str, Any]) -> str:
    kind = node.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "string")
    return kind or "object"


def _value(raw: Mapping[str, Any], defs: Mapping[str, Any], depth: int) -> Any:
    if depth < 0:
        raise ValueError("schema nests too deeply")
    node = _resolve(raw, defs)
    named = _declared(node)
    if named is not None:
        return named
    option = _first_option(node, defs)
    if option is not None:
        return _value(option, defs, depth)
    return _typed(node, _kind(node), defs, depth)


def example_params(op: Any) -> dict[str, Any]:
    """The required fields of ``op``'s params at their declared nesting."""
    model = params_model(op)
    if model is None:
        return {}
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})
    try:
        params = _object(schema, defs, _DEPTH)
        return _valid(model, schema, defs, params)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ExampleUnavailable(str(op.id), type(exc).__name__) from exc


def _accepts(model: type[BaseModel], params: Mapping[str, Any]) -> bool:
    try:
        model.model_validate(params)
    except ValueError:
        return False
    return True


_REPAIRS = (
    "0" * 64,
    "AAAA",
    "2026-01-01T00:00:00Z",
    "v1:" + "0" * 64,
    "1.0.0",
    "USD",
)


def _ordered(error: Mapping[str, Any]) -> tuple[str, ...]:
    """The repair strings, those the named validator most likely wants first."""
    if "datetime" in str(error["type"]):
        return (_REPAIRS[2],)
    return _REPAIRS


def _set_at(root: Any, path: tuple[Any, ...], value: Any) -> bool:
    node = root
    for key in path[:-1]:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            return False
    try:
        node[path[-1]] = value
    except (IndexError, TypeError):
        return False
    return True


def _extend(params: dict[str, Any], error: Mapping[str, Any]) -> bool:
    """Grow a too-short list to the length the validator names."""
    loc = tuple(error["loc"])
    need = (error.get("ctx") or {}).get("min_length")
    held = _get(params, loc) if loc else None
    if error["type"] != "too_short" or not isinstance(held, list) or not need:
        return False
    padded = [*held] + [held[0] if held else 0] * (need - len(held))
    return _set_at(params, loc, padded)


def _swap(params: dict[str, Any], error: Mapping[str, Any]) -> bool:
    """Try the repair strings at the string leaf the error names."""
    loc = tuple(error["loc"])
    if not loc or not isinstance(_get(params, loc), str):
        return False
    return any(
        _get(params, loc) != candidate and _set_at(params, loc, candidate)
        for candidate in _ordered(error)
    )


def _repair(model: type[BaseModel], params: dict[str, Any]) -> bool:
    """Replace one leaf a validator named, or bump one number; ``True`` on a change."""
    from pydantic import ValidationError

    try:
        model.model_validate(params)
    except ValidationError as exc:
        for error in exc.errors():
            if _extend(params, error) or _swap(params, error):
                return True
    return _bump(model, params, params)


def _leaves(node: Any, path: tuple[Any, ...] = ()) -> Any:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _leaves(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _leaves(value, (*path, index))
    elif isinstance(node, int) and not isinstance(node, bool):
        yield path
    elif isinstance(node, str) and node == _REPAIRS[2]:
        yield path


def _bump(model: type[BaseModel], root: dict[str, Any], params: dict[str, Any]) -> bool:
    """Add one to the first number whose change makes ``params`` valid."""
    for path in list(_leaves(params)):
        value = _get(root, path)
        _set_at(
            root, path, "2026-01-01T00:00:01Z" if isinstance(value, str) else value + 1
        )
        if _accepts(model, root):
            return True
        _set_at(root, path, value)
    return False


def _get(root: Any, path: tuple[Any, ...]) -> Any:
    node = root
    for key in path:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            return None
    return node


def _valid(
    model: type[BaseModel],
    schema: Mapping[str, Any],
    defs: Mapping[str, Any],
    params: dict[str, Any],
) -> dict[str, Any]:
    """``params``, or the smallest addition of optional fields the model accepts.

    A model that demands exactly one of several optional fields is satisfied by
    adding one of them.
    """
    for _round in range(24):
        if _accepts(model, params):
            return params
        if not _repair(model, params):
            break
    optional = [n for n in schema.get("properties", {}) if n not in params]
    for name in optional:
        trial = {**params, name: _value(schema["properties"][name], defs, _DEPTH - 1)}
        if _accepts(model, trial):
            return trial
    model.model_validate(params)
    return params


def minimal_example(op: Any) -> dict[str, Any]:
    """``{tool, arguments: {op, params}}``, copyable and valid against the schema."""
    return {
        "tool": op.verb.value,
        "arguments": {"op": str(op.id), "params": example_params(op)},
    }


def execute_example(example: Mapping[str, Any]) -> dict[str, Any] | None:
    """The resubmit form of a write-class example, ``None`` for a read."""
    if example["tool"] not in WRITE_TOOLS:
        return None
    return {
        "tool": example["tool"],
        "arguments": {
            **example["arguments"],
            "plan_ref": PLAN_REF_PLACEHOLDER,
            "execute": True,
        },
    }


def fleet_example(server: str, tool: str) -> dict[str, Any]:
    """The copyable call of one fleet tool through ``fleet.call``."""
    return {
        "tool": "act",
        "arguments": {
            "op": "fleet.call",
            "params": {"server": server, "tool": tool, "arguments": {}},
        },
    }


__all__ = [
    "ExampleUnavailable",
    "engine_params_model",
    "example_params",
    "execute_example",
    "fleet_example",
    "minimal_example",
    "params_model",
]
