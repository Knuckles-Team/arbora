"""Arbora's verifier for an effect-gated connector call (SCION-CONNECTOR-CONTROL-R944.1).

A connector tool with an external effect runs only with a proof bound to the call: the
approval id, the tool, the digest of the tool name and arguments, the calling actor and a
deadline. The connector library checks that binding itself and asks one port whether the
proof's ``evidence`` is genuine and then to spend the approval. Arbora answers both
from its one approval receipt (ARBORA-OPS-R993): the evidence is the digest of the receipt
a human approver issued for operation ``tool`` and proposal digest ``digest``, so a proof
for another call, another approval or another tenant is not genuine, and the spend is the
receipt's one ``issued`` to ``spent`` edge, so a second spend answers ``False``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arbora.api.ops.approval_receipts import receipt_approver, spend_receipt

__all__ = ["ReceiptApprovalVerifier"]


class ReceiptApprovalVerifier:
    """The ``ApprovalVerifier`` port over the approval receipts of the serving tenant."""

    def __init__(self, current_context: Callable[[], Any]) -> None:
        self._context = current_context

    async def verify(self, proof: Any) -> str | None:
        """The principal that approved, when the evidence is the issued receipt of exactly
        this approval and call; ``None`` otherwise.

        The library refuses a call whose caller is that principal, so a person never
        approves their own effect.
        """
        return await receipt_approver(
            self._context(),
            str(proof.approval_id),
            str(proof.tool),
            str(proof.digest),
            str(proof.evidence),
        )

    async def spend(self, approval_id: str) -> bool:
        """Mark the approval spent once; ``False`` when it was already spent or is absent."""
        return await spend_receipt(self._context(), approval_id)
