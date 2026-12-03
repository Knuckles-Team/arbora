"""ARBORA-FLEET-R093.2: a new operation family without a task fails the coverage check."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from arbora.evals.coverage import (
    EvalCoverageIncomplete,
    Exemption,
    check_coverage,
    family_of,
    load_exemptions,
    registry_families,
    uncovered,
)
from arbora.evals.tasks import AREAS, load_suite
from tests.evals._support import op_task, suite_of


class _Op:
    def __init__(self, op_id: str, surfaces: frozenset) -> None:
        self.id = op_id
        self.surfaces = surfaces


def _registry() -> list[_Op]:
    from arbora.api.registry import Surface

    mcp, http = frozenset({Surface.MCP}), frozenset({Surface.HTTP})
    return [
        _Op("eg.graph.GetNodes", mcp),
        _Op("eg.graph.GetEdges", mcp),
        _Op("fleet.city.rules", mcp),
        _Op("workstream.attach", mcp),
        _Op("console.only.thing", http),
    ]


def _all_areas(*families: str):
    tasks = [
        op_task(f"t-{i}", family=family, area=area)
        for i, (family, area) in enumerate(zip(families, AREAS, strict=False))
    ]
    extra = [
        op_task(f"area-{area}", family=f"zz.{area}", area=area)
        for area in AREAS[len(families) :]
    ]
    return suite_of(*tasks, *extra)


@pytest.mark.spec("ARBORA-FLEET-R093.2")
def test_an_uncovered_family_or_area_fails_and_names_itself() -> None:
    assert family_of("eg.graph.GetNodes") == "eg.graph"
    assert family_of("workstream.attach") == "workstream.attach"
    assert registry_families(_registry()) == {
        "eg.graph",
        "fleet.city",
        "workstream.attach",
    }
    full = _all_areas("eg.graph", "fleet.city", "workstream.attach")
    check_coverage(_registry(), full)

    partial = suite_of(op_task("t-1", family="eg.graph", area="graph"))
    with pytest.raises(EvalCoverageIncomplete) as refused:
        check_coverage(_registry(), partial)
    assert refused.value.code == "EVAL_COVERAGE_INCOMPLETE"
    assert refused.value.families == ["fleet.city", "workstream.attach"]
    assert refused.value.areas == sorted(set(AREAS) - {"graph"})

    exempt = [
        Exemption(family="fleet.city", reason="read only fixture", owner="ARBORA-X-R1"),
        Exemption(
            family="workstream.attach", reason="covered elsewhere", owner="ARBORA-X-R2"
        ),
    ]
    families, areas = uncovered(registry_families(_registry()), full, exempt)
    assert families == [] and areas == []
    families, _ = uncovered(["brand.new"], full, exempt)
    assert families == ["brand.new"]


@pytest.mark.spec("ARBORA-FLEET-R093.2")
def test_the_closed_exemption_file_gives_a_reason_and_an_owner(tmp_path: Path) -> None:
    assert all(e.reason and e.owner for e in load_exemptions())
    good = tmp_path / "exempt.yaml"
    good.write_text(
        yaml.safe_dump(
            {
                "exempt": [
                    {"family": "a.b", "reason": "none yet", "owner": "ARBORA-Z-R9"}
                ]
            }
        ),
        encoding="utf-8",
    )
    assert load_exemptions(good)[0].family == "a.b"
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump({"exempt": [{"family": "a.b"}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_exemptions(bad)


@pytest.mark.spec("ARBORA-FLEET-R093.2")
def test_the_seed_suite_covers_every_area_of_the_closed_list() -> None:
    _, areas = uncovered([], load_suite())
    assert areas == []


@pytest.mark.spec("ARBORA-FLEET-R093.2")
def test_the_live_registry_is_fully_covered_by_the_suite() -> None:
    """The unit gate: every MCP family of the live registry has a task or an exemption."""
    from arbora.api.ops.registry_factory import get_registry

    check_coverage(get_registry(), load_suite(), load_exemptions())
