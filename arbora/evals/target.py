"""The evaluation target guard: tasks run only against the no-auth arbora-city (ARBORA-FLEET-R093.3).

The harness reads the door endpoint from its profile and calls :func:`require_arbora_city` with the
arbora-city health read before any model call. The read reports the mode and where each connector
comes from (``ARBORA-DEPLOY-R019``); a target that does not report the arbora-city mode with a
fleet of fixtures and bounded base connectors refuses ``EVAL_TARGET_NOT_ARBORA_CITY`` naming the reported mode.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.deployment.arbora_city import (
    ARBORA_CITY_MODE,
    ORIGIN_BASE,
    ORIGIN_FIXTURE,
)

EVAL_TARGET_NOT_ARBORA_CITY = "EVAL_TARGET_NOT_ARBORA_CITY"
UNREPORTED = "unreported"
#: The origins that reach nothing outside the run.
CONTAINED = frozenset({ORIGIN_FIXTURE, ORIGIN_BASE})


class EvalTargetRefused(Exception):
    """The target is not a no-auth arbora-city that reaches nothing outside the run."""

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


def _contained(fleet: Any) -> bool:
    """True when each reported connector is a fixture or a base connector in its bounds."""
    if not isinstance(fleet, Mapping) or fleet.get("widened"):
        return False
    origins, names = fleet.get("origins"), fleet.get("connectors")
    return (
        isinstance(origins, Mapping)
        and isinstance(names, list)
        and bool(names)
        and set(names) == set(origins)
        and all(origin in CONTAINED for origin in origins.values())
    )


def require_arbora_city(
    read_health: Callable[[], Mapping[str, Any]],
) -> Mapping[str, Any]:
    """The health the target reported, or :class:`EvalTargetRefused` before anything runs."""
    health = _reported(read_health)
    mode = str(health.get("mode") or UNREPORTED)
    if mode != ARBORA_CITY_MODE:
        raise EvalTargetRefused(mode)
    if not _contained(health.get("fleet")):
        raise EvalTargetRefused(
            mode, " and a fleet that can reach something outside the run"
        )
    return health
