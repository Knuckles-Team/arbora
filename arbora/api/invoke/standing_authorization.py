"""Standing authorizations: one operation for one declared caller (ARBORA-OPS-R867.3).

A cold engine holds every write until its plan is confirmed (R867.2). An automated caller
that no person watches, such as a monitoring webhook, can never confirm one. The operator
grants it a standing authorization at provisioning: ``standing_authorizations.json`` in the
configuration directory names one operation and one exact principal per row. A grant clears
only the ``uncalibrated`` hold of an ordinary write; it never clears an engine verdict that
reached a decision, a destructive, admin or money operation, or any other caller.
A decision about an approval is a person's and cannot be granted.
``fleet.call`` cannot be granted either: its effect is the effect of the tool its arguments name, so
a grant for it would cover every tool of every connector. The file is
read again whenever it changes, so removing a row revokes it at the next call, and an
unreadable or invalid file revokes every grant. Each use is recorded as audit evidence.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.action_class import CALLED_TOOL_OPERATION
from arbora.api.invoke.attended import DECISION_OPERATION
from arbora.api.registry import Effect, Registry

__all__ = [
    "STANDING_FILE",
    "StandingAuthorizationError",
    "StandingAuthorizations",
    "StandingGrant",
    "load_standing_authorizations",
]

STANDING_FILE = "standing_authorizations.json"
_FIELDS = frozenset({"id", "op", "principal"})
#: Operations that no row may name, and why.
_NEVER_GRANTED: Mapping[str, str] = MappingProxyType(
    {
        CALLED_TOOL_OPERATION: "takes its effect from its arguments",
        DECISION_OPERATION: "is a person's decision",
    }
)
_logger = logging.getLogger(__name__)


class StandingAuthorizationError(ValueError):
    """The standing authorization file refuses the host start."""

    reason = "standing_authorization_invalid"

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(f"standing_authorization_invalid: {detail}")


@dataclass(frozen=True)
class StandingGrant:
    """One operation granted to one exact principal."""

    id: str
    op_id: str
    principal: str


def _require_grantable(op: Any) -> None:
    """Refuse an operation that no grant may name."""
    from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS

    if op is None:
        raise StandingAuthorizationError("the operation is unknown")
    if op.id in _NEVER_GRANTED:
        raise StandingAuthorizationError(
            f"{op.id} {_NEVER_GRANTED[op.id]} and cannot be granted; remove the row"
        )
    if op.effect is not Effect.WRITE or op.id in MONEY_OPERATIONS:
        raise StandingAuthorizationError("only an ordinary write may be granted")


def _row_name(position: int, row: Any) -> str:
    """How a refusal names one row: its position and, when it has one, its id."""
    row_id = row.get("id") if isinstance(row, Mapping) else None
    return (
        f"row {position} ({row_id})" if isinstance(row_id, str) else f"row {position}"
    )


def _grant_at(position: int, row: Any, registry: Registry) -> StandingGrant:
    try:
        return _grant_from_row(row, registry)
    except StandingAuthorizationError as exc:
        raise StandingAuthorizationError(
            f"{_row_name(position, row)}: {exc.detail}"
        ) from exc


def _grant_from_row(row: Any, registry: Registry) -> StandingGrant:
    if not isinstance(row, Mapping) or set(row) != _FIELDS:
        raise StandingAuthorizationError("a row needs exactly id, op and principal")
    values = {key: row[key] for key in _FIELDS}
    if not all(isinstance(v, str) and v.strip() == v and v for v in values.values()):
        raise StandingAuthorizationError("id, op and principal are non-empty text")
    if "*" in values["principal"] or "*" in values["op"]:
        raise StandingAuthorizationError(
            "a grant names one operation and one principal"
        )
    _require_grantable(registry.get(values["op"]))
    return StandingGrant(values["id"], values["op"], values["principal"])


def _read(path: Path, registry: Registry) -> tuple[StandingGrant, ...]:
    """The grants of ``path``; a refusal names the file and the row."""
    try:
        return _parse(path, registry)
    except StandingAuthorizationError as exc:
        raise StandingAuthorizationError(f"{path}: {exc.detail}") from exc


def _parse(path: Path, registry: Registry) -> tuple[StandingGrant, ...]:
    if not path.exists():
        return ()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StandingAuthorizationError("the file is not readable JSON") from exc
    rows = document.get("authorizations") if isinstance(document, Mapping) else None
    if not isinstance(rows, list):
        raise StandingAuthorizationError("the file needs an authorizations list")
    grants = tuple(
        _grant_at(position, row, registry) for position, row in enumerate(rows, 1)
    )
    pairs = {(g.op_id, g.principal) for g in grants}
    if len(pairs) != len(grants) or len({g.id for g in grants}) != len(grants):
        raise StandingAuthorizationError("a grant id or pair is repeated")
    return grants


class StandingAuthorizations:
    """The grants of the file, current as of the last call."""

    def __init__(self, registry: Registry, path: Path) -> None:
        self._registry = registry
        self._path = path
        self._stamp: tuple[int, int] | None = None
        self._grants = _read(path, registry)
        self._stamp = self._file_stamp()

    def _file_stamp(self) -> tuple[int, int] | None:
        try:
            stat = os.stat(self._path)
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size

    def _refresh(self) -> None:
        stamp = self._file_stamp()
        if stamp == self._stamp:
            return
        self._stamp = stamp
        try:
            self._grants = _read(self._path, self._registry)
        except StandingAuthorizationError as exc:
            _logger.error("standing authorizations revoked: %s", exc.detail)
            self._grants = ()

    def grant_for(self, op_id: str, principal: str) -> StandingGrant | None:
        """The grant of this exact operation and principal, else ``None``."""
        self._refresh()
        for grant in self._grants:
            if grant.op_id == op_id and grant.principal == principal:
                return grant
        return None


def load_standing_authorizations(
    registry: Registry, *, path: Path | None = None
) -> StandingAuthorizations:
    """Read ``standing_authorizations.json``; an invalid file stops the host start."""
    if path is None:
        from arbora.core.settings import config_dir

        path = config_dir() / STANDING_FILE
    return StandingAuthorizations(registry, path)
