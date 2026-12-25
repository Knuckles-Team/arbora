"""One pass over the fleet, and its report (ARBORA-FLEET-R028).

``FleetOnboarding`` knows how one connector is brought in. This is the order of a pass:
renew every registration, bring in what the catalog lacks, and say what came out.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from arbora.fleet.evidence_first import is_recorded
from arbora.fleet.fleet_import import Prepared, import_fleet
from arbora.fleet.not_ready import note_stopped, note_through
from arbora.fleet.onboarding import FleetOnboarding, _failure
from arbora.fleet.onboarding_capture import (
    FleetEndpoint,
    _child_auth,
    self_served_connectors,
)

__all__ = ["OnboardingReport", "onboard_fleet"]

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class OnboardingReport:
    """What one onboarding pass did, per server name."""

    renewed: list[str] = field(default_factory=list)
    onboarded: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    #: Per-connector surface counts and ``surface_gap`` entries (R040).
    surfaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The connectors that one read of the catalog can cover now, and those whose pack
    #: this pass replaced or brought in.
    imported: set[str] = field(default_factory=set)
    #: The connectors whose recorded pack the engine confirms; they are listed at once.
    recorded: set[str] = field(default_factory=set)
    changed: set[str] = field(default_factory=set)
    #: The connectors that this pass has finished, whatever came out.
    through: set[str] = field(default_factory=set)

    def as_dict(self, *, private: bool = False) -> dict[str, Any]:
        """Render the report; ``private`` keeps only each failure's error type."""

        failed = {
            name: detail.partition(":")[0] if private else detail
            for name, detail in sorted(self.failed.items())
        }
        return {
            "renewed": sorted(self.renewed),
            "onboarded": sorted(self.onboarded),
            "failed": failed,
            "surfaces": {name: self.surfaces[name] for name in sorted(self.surfaces)},
        }


class _RegistryUnavailable(Exception):
    """No server can be registered now, so the pass ends."""


def _name_unregistered(report: Any, refused: Mapping[str, Exception]) -> None:
    for name, fault in refused.items():
        report.failed.setdefault(name, _failure(fault))
        logger.warning("%s is not registered: %s", name, fault, exc_info=fault)


async def _renew_all(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str,
    report: OnboardingReport,
) -> None:
    targets = await onboarding.self_endpoints(self_served_connectors(), served_url)
    targets.update({item.name: item.url for item in endpoints})
    refused: dict[str, Exception] = {}
    report.renewed.extend(await onboarding.renew(targets, refused=refused))
    _name_unregistered(report, refused)


async def _renew_or_end(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str,
    report: OnboardingReport,
) -> None:
    try:
        await _renew_all(onboarding, endpoints, served_url=served_url, report=report)
    except Exception as exc:  # the registry may be briefly unavailable
        report.failed["registry"] = _failure(exc)
        logger.warning("fleet registration renewal failed: %s", exc, exc_info=True)
        raise _RegistryUnavailable from exc


async def _onboard_all(
    onboarding: FleetOnboarding,
    pending: Sequence[FleetEndpoint],
    report: OnboardingReport,
    progress: Callable[[], None] = lambda: None,
) -> None:
    if not pending:
        return
    try:
        auth = _child_auth(onboarding.config)
    except Exception as exc:  # no service identity: nothing can be captured
        report.failed["child-auth"] = _failure(exc)
        logger.warning(
            "fleet onboarding has no child credential: %s", exc, exc_info=True
        )
        return
    async for outcomes in import_fleet(
        onboarding,
        pending,
        auth=auth,
        imported=partial(_note_names, report.changed, lambda item: item.sent),
        readable=partial(_note_names, report.imported, lambda _item: True),
    ):
        for endpoint, changed, fault in outcomes:
            _report(onboarding, report, endpoint.name, changed, fault)
        progress()


async def _list_recorded(
    onboarding: FleetOnboarding,
    pending: Sequence[FleetEndpoint],
    report: OnboardingReport,
    progress: Callable[[], None],
) -> None:
    """List every connector whose pack the engine still holds as it was recorded.

    Its server has said nothing yet; a call waits for the proof (ARBORA-FLEET-R101.30.2).
    """
    rows = await onboarding.overview.rows()
    report.recorded |= {
        item.name for item in pending if is_recorded(item.name, rows.get(item.name))
    }
    if report.recorded:
        progress()


def _note_names(
    names: set[str], which: Callable[[Prepared], bool], group: Iterable[Prepared]
) -> None:
    names.update(item.name for item in group if which(item))


def _report(
    onboarding: FleetOnboarding,
    report: OnboardingReport,
    connector: str,
    changed: bool,
    fault: Exception | None,
) -> None:
    """Note how the pass ended for one connector."""
    report.through.add(connector)
    if fault is not None:
        note_stopped(connector, fault)
        report.failed[connector] = _failure(fault)
        logger.warning(
            "fleet onboarding of %s failed: %s", connector, fault, exc_info=fault
        )
    else:
        note_through(connector)
        (report.onboarded if changed else report.renewed).append(connector)
    surfaces = onboarding.surfaces.get(connector)
    if surfaces is not None:
        report.surfaces[connector] = surfaces


async def onboard_fleet(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str = "",
    admitted: Collection[str] = (),
    progress: Callable[[OnboardingReport], None] = lambda _report: None,
) -> OnboardingReport:
    """Run one idempotent pass: renew every lease, onboard every new server.

    ``admitted`` names servers the serving catalog already holds; a pass
    skips their capture and import but still renews their leases. ``progress`` is
    called with the report so far whenever a group of connectors is through.
    """

    report = OnboardingReport()
    pending = [item for item in endpoints if item.name not in admitted]
    # Beside the reads of the servers; the first import waits for its registration.
    with contextlib.suppress(_RegistryUnavailable), onboarding.one_overview(pending):
        async with asyncio.TaskGroup() as steps:
            steps.create_task(
                _renew_or_end(
                    onboarding, endpoints, served_url=served_url, report=report
                )
            )
            told = partial(progress, report)
            steps.create_task(_list_recorded(onboarding, pending, report, told))
            steps.create_task(_onboard_all(onboarding, pending, report, told))
        await onboarding.keep_refusals()
    return report
