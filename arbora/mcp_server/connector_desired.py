"""The desired-status reader behind ``fleet.status`` (ARBORA-OPS-R973).

The connector control plane owns each connector's desired status. This reader asks it through its
repository port, inside the caller's own access scope, and answers the stored value; with no
repository bound, or no record for a server, it answers ``None`` and never infers a status.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arbora.control_plane.connectors.models import AccessScope, scope_digest_for


class ControlPlaneDesiredStatus:
    """``reader(caller, server_id) -> desired status | None`` over a connector repository."""

    def __init__(self, repository: Any = None) -> None:
        self._repository = repository

    def __call__(self, caller: Any, server_id: str) -> str | None:
        if self._repository is None:
            return None
        tenant = str(caller.tenant)
        principal = str(getattr(caller, "principal", None) or tenant)
        scope = AccessScope(
            scope_version="connector-access-scope.v1",
            tenant_id=tenant,
            principal_id=principal,
            grant_digests=(),
            scope_digest=scope_digest_for(tenant, principal, ()),
        )
        record = self._repository.get_desired(scope, server_id)
        return None if record is None else str(record.desired_status)


@dataclass(frozen=True)
class DesiredRecord:
    """The one field the status read takes from a desired-state record."""

    desired_status: str


class FleetCatalogDesiredSource:
    """The connector desired-state read over the fleet's own connector catalog.

    The catalog file (``mcpServers``) is where the operator turns a connector off: an entry
    with ``disabled`` true is ``disabled``, any other entry is ``enabled``, and a server the
    catalog does not list has no record. The file is re-read only when it changes.
    """

    def __init__(self, path: Callable[[], str | Path]) -> None:
        self._path = path
        self._seen: tuple[str, int, int] | None = None
        self._servers: dict[Any, Any] = {}

    def _catalog(self) -> dict[Any, Any]:
        from arbora.fleet.mcp_catalog import parse_mcp_servers

        path = Path(self._path())
        try:
            stat = os.stat(path)
        except OSError:
            self._seen, self._servers = None, {}
            return self._servers
        marker = (str(path), stat.st_mtime_ns, stat.st_size)
        if marker != self._seen:
            try:
                self._servers = parse_mcp_servers(path.read_bytes())
            except (OSError, ValueError):
                self._servers = {}
            self._seen = marker
        return self._servers

    def get_desired(self, scope: Any, server_id: str) -> DesiredRecord | None:
        entry = self._catalog().get(server_id)
        if not isinstance(entry, dict):
            return None
        return DesiredRecord("disabled" if entry.get("disabled") else "enabled")


__all__ = ["ControlPlaneDesiredStatus", "DesiredRecord", "FleetCatalogDesiredSource"]
