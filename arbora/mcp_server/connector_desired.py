"""The desired-status reader behind ``fleet.status`` (ARBORA-OPS-R973).

The connector control plane owns each connector's desired status. This reader asks it through its
repository port, inside the caller's own access scope, and answers the stored value; with no
repository bound, or no record for a server, it answers ``None`` and never infers a status.
"""

from __future__ import annotations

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


__all__ = ["ControlPlaneDesiredStatus"]
