"""Proposal stage changes become ``evolution_proposal`` events (ARBORA-OPS-R960.9).

The lifecycle belongs to the engine ``RevisionMachine``; Arbora keeps no machine
of its own, only the last stage each page read reported.
"""

from __future__ import annotations

from collections.abc import Mapping

#: Proposals remembered; the oldest are forgotten first.
MAX_PROPOSALS = 4096


def changed_stages(
    previous: Mapping[str, str], current: Mapping[str, str]
) -> list[tuple[str, str]]:
    """``(proposal id, stage)`` for each proposal whose stage differs from before."""
    return [
        (proposal, stage)
        for proposal, stage in sorted(current.items())
        if proposal in previous and previous[proposal] != stage
    ]


class ProposalStages:
    """The bounded map of the last stage per proposal.

    The map is empty after a restart and the first page only fills it, so a
    restart never emits for the page it rebuilds from.
    """

    def __init__(self, limit: int = MAX_PROPOSALS) -> None:
        self._limit = limit
        self._stages: dict[str, str] = {}
        self._primed = False

    def observe(self, page: Mapping[str, str]) -> list[tuple[str, str]]:
        """Record one page read and return the stage changes it shows."""
        changes = changed_stages(self._stages, page) if self._primed else []
        self._primed = True
        for proposal, stage in page.items():
            self._stages.pop(proposal, None)
            self._stages[proposal] = stage
        while len(self._stages) > self._limit:
            self._stages.pop(next(iter(self._stages)))
        return changes


STAGES = ProposalStages()

__all__ = ["MAX_PROPOSALS", "STAGES", "ProposalStages", "changed_stages"]
