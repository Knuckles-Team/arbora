"""Tasks run only against the no-auth sandbox with fixture connectors (ARBORA-FLEET-R093.3)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.evals.profile import EvalError

#: The sandbox health read: the door reports its mode and the fleet profile.
HealthRead = Callable[[], Awaitable[Mapping[str, Any]]]


class EvalTargetNotSandbox(EvalError):
    code = "EVAL_TARGET_NOT_SANDBOX"

    def __init__(self, mode: str) -> None:
        super().__init__(f"mode={mode}")
        self.mode = mode


async def require_sandbox(health: HealthRead) -> Mapping[str, Any]:
    """Refuse unless the target reports sandbox mode and a fixture-only fleet.

    Called before any model call, so a production door is never driven.
    """
    report = await health()
    mode = str(report.get("mode") or "unknown")
    if mode != "sandbox" or report.get("fleet") != "fixture":
        raise EvalTargetNotSandbox(mode if mode != "sandbox" else "non-fixture-fleet")
    return report
