"""The context of a change in the engine's agent library, made from a verified session."""

from __future__ import annotations

import secrets
import time
from typing import Any

__all__ = ["mutation_context"]


def mutation_context(session: Any, purpose_id: str) -> dict[str, Any]:
    """A best-effort ``AgentLibraryMutationContext`` for one assembly step.

    EG's admitted-context step replaces the policy fields with its own
    current owner policy digest before any durable commit or publish (see
    ``arbora.api.contracts.provisioning``); this context only has to carry the
    verified session's identity and scope, not a pre-validated policy
    decision.
    """
    actor_id = str(session.actor.actor_id)
    return {
        "request_id": secrets.randbits(63),
        "principal": actor_id,
        "caller_principal": actor_id,
        "attempt_nonce": secrets.token_hex(32),
        "tenant_id": str(session.tenant),
        "actor_scope": actor_id,
        "purpose_id": purpose_id,
        "policy_revision": str(session.policy_version),
        "policy_digest": f"sha256:{session.policy_version}",
        "policy_decision_id": "",
        "idempotency_key": secrets.token_hex(16),
        "expected_revision": None,
        "trace_id": str(session.trace_context),
        "created_at_ms": int(time.time() * 1000),
    }
