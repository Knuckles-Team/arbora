"""The engine's client names the graphs of tenants, and nothing else does (ARBORA-HOST-R045)."""

from __future__ import annotations

from pathlib import Path

import pytest

import arbora


@pytest.mark.spec("ARBORA-HOST-R045")
def test_nothing_in_arbora_spells_the_name_of_a_tenant_graph_itself() -> None:
    sources = Path(arbora.__file__).parent.rglob("*.py")
    assert [str(p) for p in sources if "tenant__" in p.read_text("utf-8")] == []
