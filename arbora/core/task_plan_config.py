"""The trusted task-plan configuration shape (ARBORA-HOST-R038.6).

Lives in core so ``core.settings`` validates ``ARBORA_TASK_PLAN`` without importing
the invoke pipeline or the MCP server; the runtime in ``mcp_server.task_plan`` imports
this class.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from arbora.core.claims import freeze_claims

__all__ = ["TaskPlanConfig"]


@dataclass(frozen=True)
class TaskPlanConfig:
    """Trusted composition settings, never fields of a model proposal.

    A limit that is ``None`` is that of each run (``ARBORA_RUN_BOUNDS``).
    """

    # The schema is published per tenant at request time.  Keep the field for
    # positional/config compatibility, but an operator may omit it entirely.
    feature_schema: Mapping[str, Any] = field(default_factory=dict)
    policy: Mapping[str, Any] = field(default_factory=dict)
    max_concurrency: int = 0
    max_steps: int | None = None
    request_limit: int | None = None
    total_tokens_limit: int | None = None
    timeout_seconds: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.feature_schema, Mapping) or not isinstance(
            self.policy, Mapping
        ):
            raise ValueError("task plan schema and policy must be mappings")
        _require_count("max_concurrency", self.max_concurrency)
        for name in ("max_steps", "request_limit", "total_tokens_limit"):
            if getattr(self, name) is not None:
                _require_count(name, getattr(self, name))
        if self.timeout_seconds is not None:
            _require_time(self.timeout_seconds)
        object.__setattr__(self, "feature_schema", freeze_claims(self.feature_schema))
        object.__setattr__(self, "policy", freeze_claims(self.policy))

    def engine_bounds(self, steps: int) -> dict[str, int]:
        """The bounds that the engine reads for a plan of ``steps`` steps."""
        most = self.max_steps or steps
        return {
            "max_concurrency": min(self.max_concurrency, most),
            "max_steps": most,
        }


def _require_count(name: str, value: Any) -> None:
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def _require_time(value: Any) -> None:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("task plan timeout must be finite and positive")
