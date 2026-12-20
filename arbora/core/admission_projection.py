"""Admitted is one named projection of the connector machines (ARBORA-FLEET-R127.2).

Arbora stores no admission status. :func:`admission` is a pure function of the
facts of the three machines that already exist: ``FleetOnboarding`` (R080),
``CatalogServing`` (R081) and ``ConnectorDesiredStatus`` (R082). The multiplexer,
the capability binder, the built-in offering and the use-case prompts all call
it; no other set intersection decides admission. ``Configured`` is not a value:
a connector with a registration and no admitted pack is ``Registered``.
"""

from __future__ import annotations

from enum import StrEnum

#: The onboarding states in which a pass is under way or waiting on a person.
_ONBOARDING_BUSY = frozenset({"debouncing", "running", "backoff", "awaiting_approval"})
#: The catalog states that hold an engine catalog read (a snapshot is one).
_CATALOG_SERVING = frozenset({"snapshot", "serving", "degraded"})


class Admission(StrEnum):
    """What a connector is, as far as the fleet is concerned."""

    UNREGISTERED = "Unregistered"
    REGISTERED = "Registered"
    ONBOARDING = "Onboarding"
    ADMITTED = "Admitted"
    WITHDRAWN = "Withdrawn"
    QUARANTINED = "Quarantined"


def admission(
    *,
    registered: bool,
    in_catalog: bool,
    desired: str | None = None,
    onboarding: str | None = None,
    catalog: str | None = None,
) -> Admission:
    """The admission of one connector from the facts of the three machines.

    ``in_catalog`` is whether the engine catalog read names the connector.
    ``desired`` is its ``ConnectorDesiredStatus`` (``enabled`` when unknown),
    ``onboarding`` its ``FleetOnboarding`` state (``idle`` when unknown) and
    ``catalog`` the ``CatalogServing`` state (``serving`` when unknown). A fact a
    reader does not observe is the settled one, so a reader that sees only the
    engine catalog answers from that alone.
    """
    desired = desired or "enabled"
    if desired == "quarantined":
        return Admission.QUARANTINED
    if desired == "removed":
        registered = False
    if not registered and not in_catalog:
        return Admission.UNREGISTERED
    if in_catalog:
        settled = (onboarding or "idle") == "idle"
        serving = (catalog or "serving") in _CATALOG_SERVING
        if desired == "enabled" and settled and serving:
            return Admission.ADMITTED
        return Admission.WITHDRAWN
    if (onboarding or "idle") in _ONBOARDING_BUSY:
        return Admission.ONBOARDING
    return Admission.REGISTERED


__all__ = ["Admission", "admission"]
