"""Records only arbora writes: no caller writes them through a generic engine write.

Receipts (``ApprovalReceipt``, ``OrderConfirmation``), re-authentication, spent marks,
playbook runs and approval rules are ordinary graph nodes, and the engine admits a
generic node write of any label. An agent with general graph write could therefore forge
a ready receipt or a rule naming a role it holds. Every engine write an operation
serves passes ``OperationExecutor.dispatch``, so the refusal is made there, once, not
per operation: a write whose node id, label or text names one of these records is
refused ``POLICY_DENIED``. Arbora's own writes of them go through its service client,
never through a caller's generic engine operation.

An approval rule is policy a person edits, so an undelegated human on a session may
write one; no other caller may, and no caller writes the other records.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import msgpack

__all__ = ["reserved_write_refusal"]

_RECORDS = (
    "approvalreceipt",
    "approval-receipt",
    "orderconfirmation",
    "order-confirmation",
    "approvalreauth",
    "approval-reauth",
    "approval-spent",
    "approvalspent",
    "playbookrun",
    "playbook-run",
)
_RULES = ("approvalrule", "approval-rule")
_MAX_DEPTH = 8


def _decoded(value: Any, depth: int) -> Iterator[str]:
    """Every string a request carries, looking inside msgpack and byte payloads."""
    if depth > _MAX_DEPTH:
        yield "\0too-deep"
    elif isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        yield from _items(list(value.keys()) + list(value.values()), depth)
    elif isinstance(value, (list, tuple)):
        yield from _sequence(value, depth)
    elif isinstance(value, (bytes, bytearray, memoryview)):
        yield from _packed(bytes(value), depth)


def _items(values: list[Any], depth: int) -> Iterator[str]:
    for item in values:
        yield from _decoded(item, depth + 1)


def _sequence(value: Any, depth: int) -> Iterator[str]:
    """A list of byte values is one binary payload; any other list holds items."""
    if value and all(isinstance(i, int) and 0 <= i < 256 for i in value):
        yield from _decoded(bytes(value), depth + 1)
    else:
        yield from _items(list(value), depth)


def _packed(raw: bytes, depth: int) -> Iterator[str]:
    yield raw.decode("utf-8", errors="ignore")
    try:
        yield from _decoded(msgpack.unpackb(raw, raw=False), depth + 1)
    except (ValueError, TypeError, msgpack.exceptions.UnpackException):
        return


def _names(strings: Iterator[str], words: tuple[str, ...]) -> bool:
    return any(word in text.lower() for text in strings for word in words)


def _human(caller: Any) -> bool:
    return (
        getattr(caller, "principal_kind", None) == "human"
        and not getattr(caller, "delegated", True)
        and getattr(caller, "credential_kind", None) == "session"
    )


def reserved_write_refusal(params: Mapping[str, Any], caller: Any) -> str | None:
    """Why a generic engine write is refused, or ``None`` when it names no such record."""
    text = list(_decoded(params, 0))
    if "\0too-deep" in text:
        return "the request is nested too deeply to inspect"
    if _names(iter(text), _RECORDS):
        return "approval receipts and run records are written by arbora only"
    if _names(iter(text), _RULES) and not _human(caller):
        return "an approval rule is written by an undelegated person only"
    return None
