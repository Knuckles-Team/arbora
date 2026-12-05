"""The suite must cover every registered operation family (ARBORA-FLEET-R093.2).

An operation family is the first two dot-separated segments of an operation id
(``eg.graph``, ``fleet.city``, ``workstream.attach``), taken from the live registry.
Every family with an MCP-surface operation needs a task naming it, or an entry in the
closed exemption file that gives a reason and an owner row. Each area of the closed
list needs at least one task.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import yaml

from arbora.evals.tasks import AREAS, Suite

EVAL_COVERAGE_INCOMPLETE = "EVAL_COVERAGE_INCOMPLETE"


class EvalCoverageIncomplete(ValueError):
    code = EVAL_COVERAGE_INCOMPLETE

    def __init__(self, families: list[str], areas: list[str]) -> None:
        self.families, self.areas = families, areas
        super().__init__(
            f"{EVAL_COVERAGE_INCOMPLETE}: uncovered families {families}; uncovered areas {areas}"
        )


def family_of(op_id: str) -> str:
    return ".".join(op_id.split(".")[:2])


def registry_families(registry: Iterable[object]) -> set[str]:
    """Families with at least one MCP-surface operation."""
    from arbora.api.registry import Surface

    return {
        family_of(str(op.id))
        for op in registry
        if Surface.MCP in getattr(op, "surfaces", ())
    }


def load_exemptions(path: Path) -> dict[str, str]:
    """``family -> owner row`` of the closed exemption file; a bare entry is refused."""
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    exempt: dict[str, str] = {}
    for entry in raw.get("exempt", ()):
        if not (entry.get("family") and entry.get("reason") and entry.get("owner")):
            raise ValueError(
                f"exemption {entry!r} needs a family, a reason and an owner row"
            )
        exempt[str(entry["family"])] = str(entry["owner"])
    return exempt


def check_coverage(
    families: Iterable[str], suite: Suite, exempt: Iterable[str] = ()
) -> None:
    """A pure diff of registry families against suite families; refuse naming the gaps."""
    covered = {task.family for task in suite.tasks} | set(exempt)
    missing = sorted(set(families) - covered)
    missing_areas = sorted(set(AREAS) - {task.area for task in suite.tasks})
    if missing or missing_areas:
        raise EvalCoverageIncomplete(missing, missing_areas)
