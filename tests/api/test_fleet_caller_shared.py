"""Composite operations share one fleet caller (ARBORA-OPS-R959.1)."""

from __future__ import annotations

import pytest

from arbora.api.ops import _common, research


@pytest.mark.spec("ARBORA-OPS-R959.1")
def test_research_and_inventory_import_one_fleet_caller() -> None:
    assert research.FleetCaller is _common.FleetCaller
    assert _common.FleetCaller.__module__ == "arbora.api.ops._common"
    assert "class FleetCaller" not in open(research.__file__).read()
