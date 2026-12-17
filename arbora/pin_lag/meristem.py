"""The meristem harness symbols no public module exports (PIN-LAG: remove when one does).

Every host port, answer type, plan type and run module Arbora needs is exported by a
meristem public module and is imported directly. Three harness contracts are still
reachable only through private modules (``PUBLIC_HOST_MODULES`` of meristem 6.1.3 and
``main`` does not list them): the changeset cycle's outcome types, the edit engine and
the flag and friction tool contract. Arbora reaches them here, by name, and refuses
``UNAVAILABLE`` naming the module when a release drops one.
"""

from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace
from typing import Any

from arbora.pin_lag.unavailable import PinLagUnavailable

__all__ = ["PinLagUnavailable", "apply_edits", "changeset_types", "knowledge_tools"]


def knowledge_tools() -> Any:
    """The harness's flag and friction tool contract: no public module exports it yet."""
    try:
        return import_module("meristem.harness.knowledge_tools")
    except ImportError:
        raise PinLagUnavailable("meristem.harness.knowledge_tools") from None


def apply_edits(edits: list[Any], root: Any, *, dry_run: bool = False) -> Any:
    """The harness edit engine: no public module exports it yet (gap filed)."""
    try:
        engine = import_module("meristem.harness.edit_engine").apply_edits
    except (ImportError, AttributeError):
        raise PinLagUnavailable("meristem.harness.edit_engine.apply_edits") from None
    return engine(edits, root, dry_run=dry_run)


def changeset_types() -> SimpleNamespace:
    """The changeset cycle's outcome types, or refuse naming the first one missing."""
    try:
        loop = import_module("meristem.harness.changeset_loop")
    except ImportError:
        raise PinLagUnavailable("meristem.harness.changeset_loop") from None
    found: dict[str, Any] = {}
    for name in ("Submitted", "SourceConflict"):
        value = getattr(loop, name, None)
        if value is None:
            raise PinLagUnavailable(f"meristem.harness.changeset_loop.{name}")
        found[name] = value
    return SimpleNamespace(**found)
