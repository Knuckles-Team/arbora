"""Install the approval verifier a connector tool with an effect needs (ARBORA-OPS-R993.2).

A connector tool with an external effect runs only with an approval proof bound to the
call, and the connector library asks one port, supplied by the host, whether the proof is
genuine and to spend it. Without the port every such call refuses, so a host that serves
those tools and holds no verifier is a deployment that fails per call. This start-up step
installs arbora's verifier, which answers from the approval receipt of the serving tenant
read off the verified request, and refuses to start when the library offers no port or
the verifier did not install.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from arbora.api.invoke.request_binding import request_context
from arbora.api.ops.effect_approval import ReceiptApprovalVerifier

__all__ = ["EffectApprovalVerifierUnavailable", "effect_approval_startup"]


class EffectApprovalVerifierUnavailable(RuntimeError):
    """The connector library has no approval port, or the verifier did not install."""


def effect_approval_startup() -> Callable[[], Coroutine[Any, Any, None]]:
    """The start-up step: install the verifier, or refuse to start."""

    async def install() -> None:
        try:
            from scion_sdk.mcp import approval
        except ImportError as error:
            raise EffectApprovalVerifierUnavailable(
                "the connector library has no approval verifier port; "
                "install scion-sdk 0.18.0 or newer"
            ) from error
        approval.set_approval_verifier(ReceiptApprovalVerifier(request_context))
        if not isinstance(approval.approval_verifier(), approval.ApprovalVerifier):
            raise EffectApprovalVerifierUnavailable(
                "the approval verifier did not install; a host that serves "
                "approval-required tools refuses to start without one"
            )

    return install
