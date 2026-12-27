"""The model that a person chooses for a run (ARBORA-A2A-R016.6).

The model registry is the one list. An entry can name its ``readers``, in the form that the
readers of a connector have; without them everybody who may start a run may use the model.
A person names a model by its id in the registry, and the list never holds an address or a
key. The choice counts for the run that the person starts. An agent below it works with the
model that it has.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.domain.agent_host.open_models import models_for
from arbora.core.a2a_errors import A2ADenied, A2AInvalid
from arbora.core.model_registry import model_price
from arbora.core.settings import RuntimeConfig
from arbora.core.tree_budget import TreeBudget

__all__ = [
    "MODEL_FIELD",
    "MODEL_KEY",
    "ModelNotAvailable",
    "chosen_model",
]

#: Where a message names the model, and where the durable record of the run keeps it.
MODEL_FIELD = "arboraModelProfile"
MODEL_KEY = "a2a_model_profile"
_MOST = 512


class ModelNotAvailable(A2AInvalid):
    """No model with this name is there for this person; says which ones are."""

    def __init__(self, allowed: list[str]) -> None:
        super().__init__("model_not_available", field=f"message.metadata.{MODEL_FIELD}")
        self.allowed = allowed

    def details(self) -> dict[str, Any]:
        return {**super().details(), "allowed": self.allowed}


def chosen_model(
    named: Any, session: Any, config: RuntimeConfig, budget: TreeBudget | None
) -> str:
    """The model that the person of ``session`` named, once every rule about it holds.

    An unknown name and one that is not for this person get the same answer. A budget that
    limits the cost needs the price of the model.
    """
    from .run_budget import BudgetLimits
    from .template_start import require_person

    if not isinstance(named, str) or not named.strip() or len(named) > _MOST:
        raise A2AInvalid(
            "model_profile_invalid", field=f"message.metadata.{MODEL_FIELD}"
        )
    try:
        require_person(session)
    except AgentStartRefused:
        raise A2ADenied("model_only_by_a_person") from None
    allowed = models_for(session, config)
    if named not in allowed:
        raise ModelNotAvailable(sorted(allowed))
    priced = model_price(allowed[named]) is not None
    replace(BudgetLimits.of(config), priced=priced).for_start(budget)
    return named
