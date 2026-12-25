"""Words of a caller that claim an approval (ARBORA-FLEET-R077.1).

A connector can take an argument such as ``confirm=true`` as the consent to a call. An
agent or a client can put it into any call, so it approves nothing for arbora: the call
asks a person, and an argument that the tool does not have is refused by its name.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

__all__ = ["argument_names", "declares_confirm", "claims_approval", "unknown_claim"]

#: The arguments that claim an approval, in small letters without separators.
_CLAIMS = frozenset(
    {"confirm", "confirmed", "confirmation", "approve", "approved", "approval"}
    | {"approvalref", "approvalid", "userconfirmed", "userapproved"}
)
#: A longer text is a document and holds no packed arguments.
_MAX_PACKED_CHARS = 65_536


def _is_claim(name: Any) -> bool:
    return str(name).lower().replace("_", "").replace("-", "") in _CLAIMS


def _properties(schema: Any) -> Mapping[str, Any] | None:
    found = schema.get("properties") if isinstance(schema, Mapping) else None
    return found if isinstance(found, Mapping) else None


def argument_names(schema: Any) -> frozenset[str] | None:
    """The arguments that a tool declares; ``None`` when its schema names none at all."""
    properties = _properties(schema)
    return None if properties is None else frozenset(map(str, properties))


def declares_confirm(schema: Any) -> bool:
    """Whether a tool's input schema declares a ``confirm`` argument that can be true."""
    confirm = (_properties(schema) or {}).get("confirm")
    return isinstance(confirm, Mapping) and _may_be_true(confirm)


def _may_be_true(schema: Mapping[str, Any]) -> bool:
    """A boolean, also beside other types; a schema that names no type allows one too."""
    kinds = schema.get("type")
    if kinds is not None:
        return "boolean" in ([kinds] if isinstance(kinds, str) else kinds)
    choices = [c for key in ("anyOf", "oneOf") for c in schema.get(key) or ()]
    named = [c for c in choices if isinstance(c, Mapping)]
    return not named or any(map(_may_be_true, named))


def claims_approval(arguments: Any) -> bool:
    """Whether the caller claims an approval, also in an object inside the arguments.

    The rows of a list are data and are not read. ``False`` and nothing claim nothing.
    """
    return any(
        _is_claim(name) and value not in (None, False, "", {})
        for held in _objects(arguments)
        for name, value in held.items()
    )


def _objects(value: Any) -> Iterator[Mapping[str, Any]]:
    """The object, those inside it, and those that are packed into it as JSON text."""
    waiting = [value]
    while waiting:
        held = _unpacked(waiting.pop())
        if isinstance(held, Mapping):
            yield held
            waiting.extend(held.values())


def _unpacked(value: Any) -> Any:
    if not isinstance(value, str) or len(value) > _MAX_PACKED_CHARS:
        return value
    if not value.lstrip().startswith("{"):
        return value
    try:
        return json.loads(value)
    except (ValueError, RecursionError):
        return value


def unknown_claim(arguments: Any, declared: frozenset[str] | None) -> str:
    """The claim that the tool has no argument for; empty when there is none."""
    if declared is None or not isinstance(arguments, Mapping):
        return ""
    unknown = (str(name) for name in arguments if name not in declared)
    return next(filter(_is_claim, unknown), "")
