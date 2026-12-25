"""Seed the host tenant's default approval rules once arbora serves (ARBORA-HOST-R051.3)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.approval_seeding import SeedState, TenantSeeds

__all__ = [
    "RULES",
    "add_approval_rules",
    "approval_seed_probe",
    "report_missing_approver",
]

logger = logging.getLogger(__name__)

#: The name of the publication, and of the readiness check.
RULES = "approval_rules"
HEALTH_PROBE = "approval_seed"

#: How the check reads for each state of the host tenant. A seed that is not there yet
#: does not gate: who needs a rule waits. One that stopped does (ARBORA-OPS-R918.8.2).
_STATUS: Mapping[SeedState, str] = MappingProxyType(
    {
        SeedState.NOT_ATTEMPTED: "degraded",
        SeedState.SEEDING: "degraded",
        SeedState.SEEDED: "ok",
        SeedState.STOPPED: "unhealthy",
    }
)


_UNSEEDED: Mapping[str, str] = MappingProxyType(
    {"reason": "default approval rules are not seeded; what needs one is refused"}
)
#: A healthy check gives no reason.
_REASON: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {"ok": MappingProxyType({})}
)


def add_approval_rules(
    publications: Any,
    seeds: TenantSeeds,
    tenant: Callable[[], str],
    approvals: Any,
    bound: Callable[[Callable[[], Awaitable[Any]]], Any],
) -> Callable[..., dict[str, Any]]:
    """Publish the rules after the start; returns the readiness check of the seed."""

    async def publish() -> None:
        if await seeds.ensure(tenant(), at_once=True):
            await report_missing_approver(tenant(), approvals)

    def owed() -> int:
        return int(seeds.state(tenant()) is not SeedState.SEEDED)

    publications.add(RULES, bound(publish), owed)
    return partial(approval_seed_probe, seeds, tenant)


async def _missing_step(tenant: str, approvals: Any) -> Any:
    try:
        return await approvals.missing_step(tenant)
    except Exception:
        logger.warning("the approvers of the tenant could not be read", exc_info=True)
        return None


async def report_missing_approver(tenant: str, approvals: Any) -> None:
    """Say at the start that no approval can count yet, and what to do (R918.15).

    It is a warning and no refusal: reads and unapproved work go on without an approver.
    """
    missing = None if approvals is None else await _missing_step(tenant, approvals)
    if missing is not None:
        logger.warning(
            "Nobody can approve an operation yet: %s. Next step: %s",
            missing["reason"],
            missing["next_step"],
        )


def _status_of(state: SeedState, others: int) -> str:
    """The status; never ``ok`` once the seed of another tenant has stopped."""
    status = _STATUS[state]
    return "degraded" if status == "ok" and others else status


def approval_seed_probe(
    seeds: TenantSeeds, tenant: Callable[[], str], _session: Any = None
) -> dict[str, Any]:
    """The ``approval_seed`` readiness check (ARBORA-OPS-R918.8.2).

    ``retry``: the engine refused the seed or did not answer, so every gated plan refuses
    until a later try succeeds; that holds the host not ready.
    """
    state = seeds.state(tenant())
    others = seeds.stopped() - (state is SeedState.STOPPED)
    status = _status_of(state, others)
    return {
        "name": HEALTH_PROBE,
        "status": status,
        "detail": {HEALTH_PROBE: state.value, "other_tenants_waiting": others},
        **_REASON.get(status, _UNSEEDED),
    }
