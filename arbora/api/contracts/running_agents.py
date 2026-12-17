"""The typed answer of the one running-agents read (ARBORA-CAPACITY-R755).

Every UI (terminal, web, desktop, phone) consumes this shape. It is additive: a new field
is optional, an existing field is never renamed or retyped.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunningAgentsParams(_Model):
    """The read takes no parameters: the tenant and the owner are the verified caller."""


class BudgetDraw(_Model):
    """What a running agent draws: held capacity slots and the budget its run declared."""

    slots: int = Field(ge=0, description="capacity slots its held leases hold")
    cost_budget_micros: int | None = None
    token_budget: int | None = None
    declared_budget: dict[str, Any] | None = None
    declared_usage: dict[str, Any] | None = None


class RunningAgent(_Model):
    agent_id: str | None = Field(
        default=None, description="the routed agent; none for a plan run"
    )
    run_id: str
    work_item_id: str
    stage: str = Field(description="the run's WorkItem status: leased or running")
    budget_draw: BudgetDraw


class RunningAgentsResult(_Model):
    schema_version: str = SCHEMA_VERSION
    count: int = Field(ge=0)
    agents: list[RunningAgent]


__all__ = [
    "SCHEMA_VERSION",
    "BudgetDraw",
    "RunningAgent",
    "RunningAgentsParams",
    "RunningAgentsResult",
]
