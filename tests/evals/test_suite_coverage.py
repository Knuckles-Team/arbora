"""A new operation family without a task fails the coverage check (ARBORA-FLEET-R093.2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.evals.coverage import (
    EvalCoverageIncomplete,
    check_coverage,
    family_of,
    load_exemptions,
    registry_families,
)
from arbora.evals.tasks import AREAS, Suite, load_suite
from tests.evals._support import task

ROOT = Path(__file__).resolve().parents[2] / "evals" / "mcp-first-try"


def _suite(*items: object) -> Suite:
    return Suite(tasks=tuple(items), digest="sha256:" + "0" * 64)  # type: ignore[arg-type]


@pytest.mark.spec("ARBORA-FLEET-R093.2")
def test_an_uncovered_family_or_area_fails_and_names_itself() -> None:
    assert family_of("fleet.city.rules") == "fleet.city"
    assert family_of("workstream.attach") == "workstream.attach"
    every_area = [
        task(f"t-{area}", area=area, family=f"{area}.x", op=f"{area}.x.y")
        for area in AREAS
    ]
    check_coverage({"graph.x"}, _suite(*every_area))
    with pytest.raises(EvalCoverageIncomplete) as raised:
        check_coverage({"graph.x", "newfam.read"}, _suite(*every_area))
    assert raised.value.families == ["newfam.read"] and raised.value.areas == []
    assert "newfam.read" in str(raised.value)
    check_coverage(
        {"graph.x", "newfam.read"}, _suite(*every_area), exempt=["newfam.read"]
    )
    with pytest.raises(EvalCoverageIncomplete) as no_area:
        check_coverage({"graph.x"}, _suite(*every_area[:-1]))
    assert no_area.value.areas == ["city"]
    assert "EVAL_COVERAGE_INCOMPLETE" == no_area.value.code


@pytest.mark.spec("ARBORA-FLEET-R093.2")
def test_the_shipped_suite_and_exemptions_cover_the_live_registry() -> None:
    check_coverage(
        registry_families(get_registry()),
        load_suite(ROOT),
        load_exemptions(ROOT / "exempt.yaml"),
    )


@pytest.mark.spec("ARBORA-FLEET-R093.2")
def test_an_exemption_without_a_reason_or_an_owner_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "exempt.yaml"
    path.write_text("exempt:\n  - family: a.b\n    reason: later\n", encoding="utf-8")
    with pytest.raises(ValueError, match="owner"):
        load_exemptions(path)
