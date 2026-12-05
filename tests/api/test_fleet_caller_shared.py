"""One fleet caller serves every composite operation (ARBORA-OPS-R959.1)."""

from __future__ import annotations

import importlib
import importlib.util

import pytest

from arbora.api.ops import _common

pytestmark = pytest.mark.spec("ARBORA-OPS-R959.1")

#: Composite operation modules that call fleet children, by their import site.
CALL_SITES = ("arbora.api.ops.research", "arbora.api.ops.development_scm")


def test_research_and_inventory_import_one_fleet_caller() -> None:
    """The class is defined once, in ``_common``, and every call site imports it."""
    assert _common.FleetCaller.__module__ == "arbora.api.ops._common"
    research = importlib.import_module("arbora.api.ops.research")
    assert research.FleetCaller is _common.FleetCaller
    for name in CALL_SITES:
        source = importlib.import_module(name).__file__
        assert source is not None
        with open(source, encoding="utf-8") as handle:
            text = handle.read()
        assert "class FleetCaller" not in text, name
        assert "import FleetCaller" in text or "FleetCaller," in text, name
    inventory = importlib.util.find_spec("arbora.api.ops.inventory")
    if inventory is not None and inventory.origin is not None:
        with open(inventory.origin, encoding="utf-8") as handle:
            text = handle.read()
        assert "class FleetCaller" not in text
        assert "FleetCaller" in text
