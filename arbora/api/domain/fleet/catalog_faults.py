"""One faulty component record stops only itself (ARBORA-FLEET-R051.1).

A fleet catalog is read from many records. A record that can not be served is left out and
named here, with its connector where the record says it, so that a reader can tell "this
connector has no such record" from "its record could not be used". A fault of the answer
itself (its receipt, its tenant, its paging) is no :class:`FaultyRecord` and stops the read.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


class FleetCatalogIntegrityError(RuntimeError):
    """EG returned incomplete, mixed-snapshot, or untrustworthy catalog data."""


@dataclass(frozen=True, slots=True)
class SkippedComponent:
    """A component record that the catalog does not serve."""

    component_id: str
    kind: str
    #: The connector the record belongs to, or ``""`` when that can not be read.
    connector: str
    reason: str
    #: What the server calls it, or ``""`` when that can not be read.
    name: str = ""
    #: A record outside the names of the connector packs. It claims no connector.
    foreign: bool = False


class FaultyRecord(FleetCatalogIntegrityError):
    """One record that can not be served; ``reason`` holds none of its content."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def describe(skipped: Iterable[SkippedComponent], *, limit: int = 20) -> str:
    """The skipped records in one log line, bounded."""
    rows = sorted(skipped, key=lambda row: row.component_id)
    named = [
        f"{row.component_id} ({row.kind}, connector {row.connector or 'unknown'}): {row.reason}"
        for row in rows[:limit]
    ]
    more = len(rows) - len(named)
    return "; ".join([*named, *([f"and {more} more"] if more else [])])


def damaged_servers(skipped: Iterable[SkippedComponent]) -> set[str]:
    """The connectors of the server records that were left out."""
    servers = (r for r in skipped if r.kind == "mcp_server" and not r.foreign)
    return {record.connector for record in servers}


__all__ = [
    "FaultyRecord",
    "FleetCatalogIntegrityError",
    "SkippedComponent",
    "damaged_servers",
    "describe",
]
