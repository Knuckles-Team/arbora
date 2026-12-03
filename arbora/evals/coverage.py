"""A new operation family without a task fails the coverage check (ARBORA-FLEET-R093.2).

The operation family is the first two dot-separated segments of an operation id.
Every family with at least one MCP-surface operation needs a task whose ``family``
names it, or an entry in the closed exemption file ``exempt.yaml`` that gives a
reason and an owner row. Every area of the closed list needs at least one task.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from arbora.evals.profile import EvalError
from arbora.evals.tasks import AREAS, SUITE_ROOT, Suite


class EvalCoverageIncomplete(EvalError):
    code = "EVAL_COVERAGE_INCOMPLETE"

    def __init__(self, families: list[str], areas: list[str]) -> None:
        super().__init__(f"families={families} areas={areas}")
        self.families = families
        self.areas = areas


class Exemption(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    family: str
    reason: str = Field(min_length=3)
    owner: str = Field(min_length=3)


def family_of(op_id: str) -> str:
    """The first two dot-separated segments of an operation id."""
    return ".".join(op_id.split(".")[:2])


def registry_families(registry: Iterable[Any]) -> set[str]:
    """Families with at least one MCP-surface operation, from the live registry."""
    from arbora.api.registry import Surface

    return {family_of(op.id) for op in registry if Surface.MCP in op.surfaces}


def load_exemptions(path: Path | None = None) -> tuple[Exemption, ...]:
    target = path or SUITE_ROOT / "exempt.yaml"
    if not target.is_file():
        return ()
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    return tuple(Exemption.model_validate(row) for row in raw.get("exempt", ()))


def uncovered(
    families: Iterable[str], suite: Suite, exemptions: Iterable[Exemption] = ()
) -> tuple[list[str], list[str]]:
    """The uncovered families and areas, each sorted."""
    covered = {task.family for task in suite.tasks} | {e.family for e in exemptions}
    areas = {task.area for task in suite.tasks}
    return (
        sorted(set(families) - covered),
        sorted(set(AREAS) - areas),
    )


def check_coverage(
    registry: Iterable[Any], suite: Suite, exemptions: Iterable[Exemption] = ()
) -> None:
    """Refuse with ``EVAL_COVERAGE_INCOMPLETE`` naming each uncovered family and area."""
    families, areas = uncovered(registry_families(registry), suite, exemptions)
    if families or areas:
        raise EvalCoverageIncomplete(families, areas)
