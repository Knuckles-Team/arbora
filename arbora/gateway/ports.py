"""Explicit application ports consumed by the arbora REST gateway.

The gateway owns HTTP and host composition.  Tool execution, engine access,
fleet discovery, and the canonical action routes are supplied by the arbora
MCP/fleet composition (G2); they are not imported from meristem
implementations by transport modules.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

__all__ = ["GatewayApplicationPort"]


@runtime_checkable
class GatewayApplicationPort(Protocol):
    """Application behavior composed behind the REST transport boundary."""

    async def execute_tool(self, tool: str, /, **kwargs: Any) -> Any:
        """Execute one canonical arbora action and return decoded data."""

    async def invoke_operation(
        self,
        op_id: str,
        params: Mapping[str, Any],
        /,
        *,
        request: Any,
        idempotency_key: str | None = None,
        plan_ref: str | None = None,
    ) -> Any:
        """Invoke one served operation as the verified caller of ``request``.

        The call runs through the one invoke pipeline, so authority, effect and
        audit are decided exactly as for any other surface (ARBORA-OPS-R039.7).
        A refusal raises ``OperationRefused``; success returns the result value.
        A call that waits for a confirmation is refused with its plan, and ``plan_ref``
        is the plan that came back with it.
        """

    def engine(self) -> Any:
        """Return the process-scoped engine adapter used by host-only routes."""

    def ensure_tools_registered(self) -> None:
        """Make the canonical action catalog available before routes are mounted."""

    def mount_rest_routes(self, app: Any, *, prefix: str) -> None:
        """Mount the canonical action-routed REST surface."""

    def remote_oauth_grant_bindings(self, actor: Any) -> Sequence[Any]:
        """Return current fleet OAuth bindings from the fleet authority."""
