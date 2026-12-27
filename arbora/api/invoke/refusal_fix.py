"""A refusal names the exact fix (ARBORA-FLEET-R092.2).

``fix_details`` builds, from the operation's params schema and the offending
arguments, the details a small model needs to correct its next call:
``expected_shape`` (field, type and required flag at its nesting), ``missing``,
``unknown`` (each with its closest valid name), ``valid_values`` (the allowed
values of an enum field), ``misplaced`` (envelope fields put inside ``params``)
and ``example`` (the ARBORA-FLEET-R092.1 call). The details carry schema names
and schema placeholders only, never a value the caller sent.
"""

from __future__ import annotations

import dataclasses
import difflib
import functools
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from arbora.api.mcp.examples import ExampleUnavailable, minimal_example, params_model
from arbora.core.answer_json import answer_default

#: The codes whose details carry the fix.
FIX_CODES = frozenset({"INVALID_ARGUMENT", "SCOPE_REQUIRED", "PLAN_MISMATCH"})
#: Fields of the call envelope; inside ``params`` they are misplaced.
ENVELOPE_FIELDS = ("op", "intent", "plan_ref", "execute", "idempotency_key")
#: A bound on the whole fix, so a refusal stays small.
MAX_FIX_BYTES = 16_384
_DEPTH = 3


def _kind(node: Mapping[str, Any]) -> str:
    kind = node.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    if kind:
        return str(kind)
    options = node.get("anyOf") or node.get("oneOf") or ()
    return "|".join(sorted({str(o.get("type", "object")) for o in options})) or "object"


def _resolved(node: Mapping[str, Any], defs: Mapping[str, Any]) -> Mapping[str, Any]:
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        return defs.get(ref.rsplit("/", 1)[-1], {})
    return node


def _shape(
    node: Mapping[str, Any], defs: Mapping[str, Any], depth: int
) -> dict[str, Any]:
    """The schema reduced to field, type and required flag at its nesting."""
    node = _resolved(node, defs)
    required = set(node.get("required", ()))
    shape: dict[str, Any] = {}
    for name, child in node.get("properties", {}).items():
        resolved = _resolved(child, defs)
        entry: dict[str, Any] = {"type": _kind(resolved), "required": name in required}
        if depth > 0 and resolved.get("properties"):
            entry["fields"] = _shape(resolved, defs, depth - 1)
        shape[name] = entry
    return shape


def _enums(node: Mapping[str, Any], defs: Mapping[str, Any]) -> dict[str, list[Any]]:
    node = _resolved(node, defs)
    found: dict[str, list[Any]] = {}
    for name, child in node.get("properties", {}).items():
        values = _resolved(child, defs).get("enum")
        if isinstance(values, list) and 0 < len(values) <= 64:
            found[name] = values
    return found


def _closest(name: str, names: list[str]) -> str | None:
    close = difflib.get_close_matches(name, names, n=1, cutoff=0.5)
    return close[0] if close else None


def _misplaced(arguments: Mapping[str, Any]) -> list[str]:
    return [name for name in ENVELOPE_FIELDS if name in arguments]


def _example(op: Any) -> dict[str, Any]:
    try:
        return {"example": minimal_example(op)}
    except ExampleUnavailable:
        return {}


def _against_schema(model: type[Any], arguments: Mapping[str, Any]) -> dict[str, Any]:
    """What the arguments lack, misname or misplace against the params schema."""
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})
    top = _resolved(schema, defs)
    names = list(top.get("properties", {}))
    unknown = [n for n in arguments if n not in names and n not in ENVELOPE_FIELDS]
    return {
        "expected_shape": _shape(schema, defs, _DEPTH),
        "missing": [n for n in top.get("required", ()) if n not in arguments],
        "unknown": [{"field": n, "closest": _closest(n, names)} for n in unknown],
        "valid_values": _enums(schema, defs),
        "misplaced": _misplaced(arguments),
    }


def fix_details(op: Any, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The fix for one refused call of ``op``; empty when the schema is not a model."""
    details = _example(op)
    model = params_model(op)
    if model is not None and isinstance(arguments, Mapping):
        details.update(_against_schema(model, arguments))
    return _bounded({k: v for k, v in details.items() if v not in ([], {}, None)})


def _bounded(details: dict[str, Any]) -> dict[str, Any]:
    if len(json.dumps(details, default=answer_default)) <= MAX_FIX_BYTES:
        return details
    return {
        k: v for k, v in details.items() if k in ("example", "missing", "misplaced")
    }


def project_fix(details: Mapping[str, Any]) -> dict[str, Any]:
    """The public fix keys of a refusal's details, each bounded and JSON-only."""
    keys = ("expected_shape", "unknown", "valid_values", "example", "misplaced")
    out = {k: details[k] for k in keys if k in details}
    if len(json.dumps(out, default=answer_default)) > MAX_FIX_BYTES:
        return {}
    return out


def _carries_details(outcome: Any) -> bool:
    """A refusal record (not a class, not a success value) that names a fixable code."""
    if getattr(outcome, "code", None) not in FIX_CODES:
        return False
    return (
        dataclasses.is_dataclass(outcome)
        and not isinstance(outcome, type)
        and not hasattr(outcome, "value")
    )


def _fixed(outcome: Any, op: Any, params: Any) -> Any:
    """``outcome`` with the fix merged into its details when it names one."""
    if op is None or not _carries_details(outcome):
        return outcome
    # What the refusal says itself is nearer to the fault: it can speak of a tool.
    details = {**fix_details(op, params), **getattr(outcome, "details", {})}
    return dataclasses.replace(outcome, details=details)


def names_the_fix[Invoke: Callable[..., Awaitable[Any]]](invoke: Invoke) -> Invoke:
    """Wrap the invocation boundary so a correctable refusal carries its fix."""

    @functools.wraps(invoke)
    async def wrapped(op_id: str, params: Any, *args: Any, **kwargs: Any) -> Any:
        outcome = await invoke(op_id, params, *args, **kwargs)
        services = kwargs.get("services")
        op = services.registry.get(op_id) if services is not None else None
        return _fixed(outcome, op, params)

    return cast(Invoke, wrapped)


__all__ = [
    "ENVELOPE_FIELDS",
    "FIX_CODES",
    "fix_details",
    "names_the_fix",
    "project_fix",
]
