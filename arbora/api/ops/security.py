"""Security posture read operation (ARBORA-OPS-R024.2).

``security.posture.read`` surfaces whatever the composed
``security_posture_reader`` port currently reports for the caller's own
tenant. :mod:`arbora.api.ops._common` supplies the OpSpec, the
not-composed refusal, and the empty-params/result pair; this module adds
only the port protocol and the findings shape.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from arbora.api.ops import _common
from arbora.api.registry import OpSpec
from arbora.api.registry.offer import not_offered

SecurityPostureReadParams, SecurityPostureReadResult = _common.read_op_models(
    "SecurityPostureRead"
)


class SecurityPosture(_common.TenantState):
    """A tenant-scoped security posture; the reader owns its exact shape."""

    findings: tuple[str, ...] = ()


@runtime_checkable
class SecurityPostureReader(Protocol):
    """The one typed port Arbora calls the security posture method through."""

    async def read(self, *, tenant: str) -> SecurityPosture: ...


@not_offered("ARBORA-OPS-R024.2")
async def handle_security_posture_read(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Return this tenant's security posture through the composed reader."""
    return await _common.handle_tenant_read(
        context,
        service_name="security_posture_reader",
        unavailable_reason="security posture reader is not composed",
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _common.build_tenant_read_op(
            op_id="security.posture.read",
            summary="Show this tenant's current security posture",
            examples=("show the current security posture",),
            params=SecurityPostureReadParams,
            result=SecurityPostureReadResult,
            handler="arbora.api.ops.security.handle_security_posture_read",
            scope="security:read",
        ),
    )


specs = operations

__all__ = [
    "SecurityPosture",
    "SecurityPostureReadParams",
    "SecurityPostureReadResult",
    "SecurityPostureReader",
    "handle_security_posture_read",
    "operations",
    "specs",
]
