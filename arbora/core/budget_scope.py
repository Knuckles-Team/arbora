"""Model requests of a tree that no run of an agent sends (ARBORA-A2A-R043.4).

Two kinds have no run around them. A question is split into parts before its run exists, so
its use is noted here and counts as soon as the tree has an account. And a program that a
person starts beside the runs is the only member of a tree of its own.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType, SimpleNamespace
from typing import Any

from arbora.core.tree_budget import Amount

__all__ = ["OwnTree", "current_tree", "note_early_use", "used_before_a_run"]

_EARLY: ContextVar[list[Amount] | None] = ContextVar("arbora_early_use", default=None)
_TREE: ContextVar[OwnTree | None] = ContextVar("arbora_own_tree", default=None)


@contextmanager
def used_before_a_run() -> Iterator[list[Amount]]:
    """Collect what the requests of this block use, for the account that comes after it."""
    noted: list[Amount] = []
    token = _EARLY.set(noted)
    try:
        yield noted
    finally:
        _EARLY.reset(token)


def note_early_use(used: Amount) -> None:
    noted = _EARLY.get()
    if noted is not None:
        noted.append(used)


@dataclass(frozen=True, slots=True)
class OwnTree:
    """Work without a run and without a work item, which reads like the first run of a tree.

    It lives in one process, and its account ends with it. So its reservations are never
    those of somebody who is gone.
    """

    root_run: str
    work_item_id: str = ""
    claim: Any = field(default_factory=lambda: MappingProxyType({"fencing_token": 1}))
    definition: Any = field(default_factory=lambda: SimpleNamespace(budgeted=True))

    @contextmanager
    def works(self) -> Iterator[OwnTree]:
        token = _TREE.set(self)
        try:
            yield self
        finally:
            _TREE.reset(token)

    def end(self, ended: Exception) -> Exception:
        return ended


def current_tree() -> OwnTree | None:
    return _TREE.get()
