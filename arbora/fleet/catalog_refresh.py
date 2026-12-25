"""When a pass has the running catalog read again (ARBORA-FLEET-R041.17.7)."""

from __future__ import annotations

import logging
from collections.abc import Collection
from typing import Any

from arbora.core.turns import in_turn
from arbora.fleet.onboarding_pass import OnboardingReport

logger = logging.getLogger(__name__)

__all__ = ["newly_through", "refresh_serving_catalog"]


def newly_through(
    multiplexer: Any, report: OnboardingReport, fleet: Collection[str]
) -> set[str]:
    """The connectors that a pass got through and that the running catalog lacks."""
    through = {*report.onboarded, *report.renewed, *report.imported}
    known = (through | report.recorded) & set(fleet)
    return known - set(multiplexer.admitted_connectors())


def _nothing_new(
    multiplexer: Any,
    report: OnboardingReport,
    fleet: Collection[str],
    replaced: Collection[str],
) -> bool:
    return not replaced and not newly_through(multiplexer, report, fleet)


async def _reread(
    multiplexer: Any,
    report: OnboardingReport,
    fleet: Collection[str],
    replaced: Collection[str],
) -> None:
    if not replaced:
        await multiplexer.refresh_engine_catalog(fresh=False)
    if replaced or newly_through(multiplexer, report, fleet):
        await multiplexer.refresh_engine_catalog()


async def refresh_serving_catalog(
    multiplexer: Any,
    report: OnboardingReport,
    fleet: Collection[str],
    replaced: Collection[str] = (),
) -> bool:
    """Re-read the EG catalog when a pass changed what it can admit.

    The multiplexer refuses a refresh once a child runs. Then the new servers wait for
    the next restart, and the refusal is logged. The refresh runs on this thread.

    ``replaced`` names the connectors with a new pack. Without one, the kept snapshot
    holds every connector that was proven meanwhile, and the engine is read only for
    one that it lacks: an unchanged start reads the catalog once
    (ARBORA-FLEET-R041.17.7).
    """

    if _nothing_new(multiplexer, report, fleet, replaced):
        return False
    try:
        async with in_turn(multiplexer.fleet.catalog_turn):
            await _reread(multiplexer, report, fleet, replaced)
    except Exception as exc:  # serving continues on the prior catalog
        logger.warning(
            "fleet catalog refresh after onboarding refused: %s", exc, exc_info=True
        )
        return False
    return True
