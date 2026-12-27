"""Key-value namespaces that only arbora's own operations write (ARBORA-OPS-R918.19).

The engine serves a generic key-value write to every caller that holds its scope. These
namespaces hold state that arbora itself reads back and acts on, so a generic write to one
is refused; the operation that owns the state is the way to change it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused

__all__ = ["OWNED_NAMESPACES", "refuse_idle_rule", "refuse_owned_namespace"]

#: Every namespace arbora stores state under. A structural test compares this list with
#: the namespace constants of the package, so a new one can not be forgotten.
OWNED_NAMESPACES = frozenset(
    {
        "a2a-owner",
        "a2a.media",
        "a2a_events",
        "agents.budget",
        "agents.plans",
        "agents.stop",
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
        "memories",
        "memory",
        "messaging.links",
        "messaging.turns",
        "model.process",
        "model.route",
        "object_edits",
        "object_sets",
        "object_views",
        "preferences",
        "process.journal",
        "prompts",
        "resource_grants",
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


#: The steps of the engine's decision log that bring a guardrail rule into force.
_RULE_STEPS = frozenset({"approve_rule", "promote_rule", "propose_rule"})
_RULE_KIND = "guardrail_rule"
_IDLE_RULE = (
    "No agent obeys these rules yet, so the rule would protect nobody. Nothing was "
    "stored. Use an approval rule of arbora or the guardrails of an agent template."
)


def refuse_idle_rule(method: str, params: Mapping[str, Any]) -> None:
    """Refuse to publish a guardrail rule, which arbora does not enforce yet.

    A rule in the store looks like a protection (ARBORA-OPS-R918.86). Reading and revoking
    one stay open.
    """
    asked = params.get("op")
    if not isinstance(asked, Mapping):
        return
    step = asked.get("op")
    if (method == "DecisionLog" and step in _RULE_STEPS) or (
        method == "AgentComponent" and step == "publish" and _holds_rule(asked)
    ):
        raise OperationRefused(
            "POLICY_DENIED", {"reason": "rule_without_effect", "next_step": _IDLE_RULE}
        )


def _holds_rule(value: Any) -> bool:
    if isinstance(value, Mapping):
        return value.get("kind") == _RULE_KIND or any(map(_holds_rule, value.values()))
    return False
