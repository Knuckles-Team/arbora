"""Evolution proposal stage changes as ``evolution_proposal`` events (ARBORA-OPS-R960.9).

The proposal lifecycle is the engine ``RevisionMachine``; Arbora keeps no machine of its
own. This module remembers the stage the previous read reported for each proposal, in a
bounded map, and :func:`changed_stages` is the pure diff of two stage maps. The map is
rebuilt from the first page after a restart, and that first page never emits.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping

__all__ = ["MAX_PROPOSALS", "ProposalStages", "changed_stages", "proposal_iri"]

MAX_PROPOSALS = 4096


def proposal_iri(proposal_id: str) -> str:
    return f"urn:arbora:proposal:{proposal_id}"


def changed_stages(
    previous: Mapping[str, str], current: Mapping[str, str]
) -> list[tuple[str, str]]:
    """``(proposal id, new stage)`` for each proposal both maps hold with a different stage."""
    return [
        (proposal, stage)
        for proposal, stage in current.items()
        if proposal in previous and previous[proposal] != stage
    ]


class ProposalStages:
    """The last reported stage of up to :data:`MAX_PROPOSALS` proposals of each tenant."""

    def __init__(self, limit: int = MAX_PROPOSALS) -> None:
        self._limit = limit
        self._seen: dict[str, OrderedDict[str, str]] = {}

    def observe(self, tenant: str, page: Mapping[str, str]) -> list[tuple[str, str]]:
        """Record one page and return its changes; the first page of a tenant returns none."""
        known = self._seen.get(tenant)
        if known is None:
            self._seen[tenant] = OrderedDict()
            changes: list[tuple[str, str]] = []
        else:
            changes = changed_stages(known, page)
        self.record(tenant, page)
        return changes

    def record(self, tenant: str, stages: Mapping[str, str]) -> None:
        known = self._seen.setdefault(tenant, OrderedDict())
        for proposal, stage in stages.items():
            known[proposal] = stage
            known.move_to_end(proposal)
        while len(known) > self._limit:
            known.popitem(last=False)

    def clear(self) -> None:
        self._seen.clear()


#: The process-wide map the two proposal handlers share.
STAGES = ProposalStages()
