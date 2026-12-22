"""Admitted is one projection of the connector machines (ARBORA-FLEET-R127.2)."""

from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.admission_projection import Admission, admission
from arbora.core.capability_binding import CapabilityBinder
from arbora.fleet.multiplexer import MCPMultiplexer

pytestmark = pytest.mark.spec("ARBORA-FLEET-R127.2")

_DESIRED = ("enabled", "disabled", "quarantined", "removed")
_ONBOARDING = (
    "idle",
    "debouncing",
    "running",
    "backoff",
    "awaiting_approval",
    "failed",
)
_CATALOG = ("cold", "loading", "snapshot", "serving", "degraded", "closing")


def test_each_combination_of_the_three_machines_gives_one_value() -> None:
    seen: set[Admission] = set()
    for registered, in_catalog, desired, onboarding, catalog in itertools.product(
        (True, False), (True, False), _DESIRED, _ONBOARDING, _CATALOG
    ):
        value = admission(
            registered=registered,
            in_catalog=in_catalog,
            desired=desired,
            onboarding=onboarding,
            catalog=catalog,
        )
        seen.add(value)
        admitted = value is Admission.ADMITTED
        expected = (
            in_catalog
            and desired == "enabled"
            and onboarding == "idle"
            and catalog in ("snapshot", "serving", "degraded")
        )
        assert admitted is expected
    assert seen == set(Admission)


def test_a_configured_connector_without_an_admitted_pack_is_only_registered() -> None:
    assert admission(registered=True, in_catalog=False) is Admission.REGISTERED
    assert admission(registered=False, in_catalog=False) is Admission.UNREGISTERED
    assert (
        admission(registered=True, in_catalog=False, onboarding="running")
        is Admission.ONBOARDING
    )
    assert (
        admission(registered=True, in_catalog=True, desired="disabled")
        is Admission.WITHDRAWN
    )


def test_a_quarantined_connector_is_not_admitted() -> None:
    assert (
        admission(registered=True, in_catalog=True, desired="quarantined")
        is Admission.QUARANTINED
    )


def test_the_binder_and_the_multiplexer_never_disagree() -> None:
    """Both readers ask the projection about the same engine-catalog fact."""
    declarations = SimpleNamespace(
        connectors=lambda: ["good", "pending"],
        declaration_of=lambda name: {
            "capabilities": [{"id": "records_read", "tool": "records_read_tool"}]
        },
        deployed_pack=lambda name: object() if name == "good" else None,
    )
    binder = CapabilityBinder(declarations)
    served = {binding.server for binding in binder.providers("records_read")}

    mux: Any = MCPMultiplexer.__new__(MCPMultiplexer)
    mux._catalog_state = SimpleNamespace(value="serving")
    mux._fleet_catalog = SimpleNamespace(
        servers=[
            SimpleNamespace(registration=SimpleNamespace(name="good")),
            SimpleNamespace(registration=SimpleNamespace(name="pending")),
        ]
    )
    mux.load_catalog = lambda: {"good": {}}
    assert mux.admitted_connectors() == {"good"} == served
