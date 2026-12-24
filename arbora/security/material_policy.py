"""The policy proof that the engine asks for with every changed object of an envelope."""

from __future__ import annotations

import hashlib
from typing import Any

__all__ = ["policy_proof"]


def policy_proof(object_id: str, readers: str) -> dict[str, Any]:
    """The rule that ``object_id`` stands under: ``readers`` names who reads it.

    The engine refuses an envelope whose content names an object without one. The client
    writes the verified tenant into it.
    """
    return {
        "policy_id": f"policy:{object_id}",
        "operation": "upsert",
        "object_id": object_id,
        "tenant": "",
        "classification": "internal",
        "policy_version": "graph-readers-1",
        "subject_set_digest": hashlib.sha256(readers.encode()).hexdigest(),
        "retention_policy": "default",
        "legal_hold": False,
    }
