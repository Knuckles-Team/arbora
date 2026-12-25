"""Key-value namespaces that only arbora's own operations write (ARBORA-OPS-R918.19).

The engine serves a generic key-value write to every caller that holds its scope. These
namespaces hold state that arbora itself reads back and acts on, so a generic write to one
is refused; the operation that owns the state is the way to change it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused

__all__ = ["OWNED_NAMESPACES", "refuse_owned_namespace"]

#: Every namespace arbora stores state under. A structural test compares this list with
#: the namespace constants of the package, so a new one can not be forgotten.
OWNED_NAMESPACES = frozenset(
    {
        "a2a",
        "a2a-owner",
        "a2a.media",
        "a2a_events",
        "approval.bypass",
        "approval.expected",
        "approval.spent",
        "arbora.identity.disabled",
        "arbora.identity.scim-person",
        "arbora.identity.token-cutoff",
        "arbora.fleet-catalog",
        "business.profile",
        "capacity-admission",
        "development.delivery.effect",
        "development.scm.cursor",
        "memory",
        "model.process",
        "model.route",
        "object_edits",
        "object_sets",
        "object_views",
        "preferences",
        "process.journal",
        "prompts",
        "resource_grants",
        "usecase-run",
        "usecase-run-plan",
        "webhook_dead_letters",
        "webhook_subscriptions",
    }
)
#: The engine's generic writes that name a namespace.
WRITES = frozenset({"KvCas", "KvDeclareNamespace", "KvDelete", "KvPut"})


def refuse_owned_namespace(method: str, params: Mapping[str, Any]) -> None:
    """Refuse a generic write to a namespace that one of arbora's operations owns."""
    if method in WRITES and str(params.get("namespace")) in OWNED_NAMESPACES:
        raise OperationRefused(
            "POLICY_DENIED", {"field": "namespace", "reason": "namespace_reserved"}
        )
