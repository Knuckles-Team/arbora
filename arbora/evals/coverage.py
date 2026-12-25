"""The suite must cover every registered operation family (ARBORA-FLEET-R093.2).

An operation family is the first two dot-separated segments of an operation id
(``eg.graph``, ``fleet.city``, ``workstream.attach``), taken from the live registry.
Every family with an MCP-surface operation needs a task naming it, or an entry in the
closed exemption file that gives a reason and an owner row. Each area of the closed
list needs at least one task.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from arbora.evals.tasks import AREAS, Suite

EVAL_COVERAGE_INCOMPLETE = "EVAL_COVERAGE_INCOMPLETE"


class EvalCoverageIncomplete(ValueError):
    code = EVAL_COVERAGE_INCOMPLETE

    def __init__(self, families: list[str], areas: list[str]) -> None:
        self.families, self.areas = families, areas
        super().__init__(
            f"{EVAL_COVERAGE_INCOMPLETE}: uncovered families {families}; uncovered areas {areas}. "
            "Cover each by adding a task to a file under evals/mcp-first-try/tasks/, shaped as "
            "`- {id: <family-with-dashes>, area: <one of the ten areas>, family: <family>, "
            "prompt: <plain words that do not name the operation>, expect: {kind: op_call, "
            "op: <operation id>, params_match: {}}, budget: 3}`. "
            "There is no exemption list."
        )


def family_of(op_id: str) -> str:
    return ".".join(op_id.split(".")[:2])


def _is_offered(op: Any) -> bool:
    """Whether a model can choose the operation: arbora alone uses its own records."""
    from arbora.api.registry import PrincipalRule, Surface

    own = getattr(op, "principals", None) is PrincipalRule.PROCESS_ONLY
    return Surface.MCP in getattr(op, "surfaces", ()) and not own


def registry_families(registry: Iterable[Any]) -> set[str]:
    """Families with at least one MCP-surface operation that a caller can use."""
    return {family_of(str(op.id)) for op in filter(_is_offered, registry)}


def check_coverage(families: Iterable[str], suite: Suite) -> None:
    """A pure diff of registry families against suite families; refuse naming the gaps."""
    covered = {task.family for task in suite.tasks}
    missing = sorted(set(families) - covered)
    missing_areas = sorted(set(AREAS) - {task.area for task in suite.tasks})
    if missing or missing_areas:
        raise EvalCoverageIncomplete(missing, missing_areas)
