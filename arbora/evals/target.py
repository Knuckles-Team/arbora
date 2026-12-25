"""The evaluation target guard: tasks run only against the no-auth arbora-city (ARBORA-FLEET-R093.3).

The harness reads the door endpoint from its profile and calls :func:`require_arbora_city` with the
arbora-city health read before any model call. The read reports the mode and whether the fleet is
fixture-only (``ARBORA-DEPLOY-R019``); a target that does not report the arbora-city mode with a
fixture-only fleet refuses ``EVAL_TARGET_NOT_ARBORA_CITY`` naming the reported mode.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.deployment.arbora_city import ARBORA_CITY_MODE

EVAL_TARGET_NOT_ARBORA_CITY = "EVAL_TARGET_NOT_ARBORA_CITY"
UNREPORTED = "unreported"


class EvalTargetRefused(Exception):
    """The target is not the no-auth arbora-city with fixture connectors."""

    code = EVAL_TARGET_NOT_ARBORA_CITY

    def __init__(self, mode: str, detail: str = "") -> None:
        self.mode = mode
        super().__init__(
            f"{EVAL_TARGET_NOT_ARBORA_CITY}: the target reports mode {mode}{detail}"
        )


def _reported(read_health: Callable[[], Mapping[str, Any]]) -> Mapping[str, Any]:
    try:
        health = read_health()
    except (OSError, ValueError):
        return {}
    return health if isinstance(health, Mapping) else {}


def require_arbora_city(
    read_health: Callable[[], Mapping[str, Any]],
) -> Mapping[str, Any]:
    """The health the target reported, or :class:`EvalTargetRefused` before anything runs."""
    health = _reported(read_health)
    mode = str(health.get("mode") or UNREPORTED)
    fleet = health.get("fleet")
    fixture_only = isinstance(fleet, Mapping) and fleet.get("fixture_only") is True
    if mode != ARBORA_CITY_MODE:
        raise EvalTargetRefused(mode)
    if not fixture_only:
        raise EvalTargetRefused(mode, " and a fleet that is not fixture-only")
    return health
