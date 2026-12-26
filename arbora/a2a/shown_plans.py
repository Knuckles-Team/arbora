"""The plans that a person was shown and can start as they are (ARBORA-A2A-R045.5).

A model proposes the parts of a question, and it proposes others the next time. So the
preview keeps its graph, with the revision of every agent, and answers a reference to it. A
start with the reference runs that graph and asks no model. The reference is no approval:
the start itself and each call of its agents are confirmed as always.

A plan is kept for the person who saw it, as long as the plan of a write. Its reference and
its key begin with the time at which it ends, so the oldest plans come first and each new
one clears some that are over.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.invoke.plan import PLAN_TTL_MS
from arbora.core.process_kv import ProcessKv
from arbora.core.run_graph import RunGraph
from arbora.core.tree_budget import Amount
from arbora.security.proposer import proposer_of

__all__ = ["PLANS_NAMESPACE", "ShownPlan", "ShownPlans"]

PLANS_NAMESPACE = "agents.plans"
_REFERENCE = re.compile(r"agent_plan:([0-9]{13}):([0-9a-f]{64})")
#: How many old plans one new plan clears, so the store never grows without an end.
_CLEARED = 8


@dataclass(frozen=True, slots=True)
class ShownPlan:
    """What a preview showed: the words it was asked with, the agents and why."""

    question: str
    #: Every agent in the revision that it had when the plan was shown.
    graph: RunGraph
    #: One agent does it all, so its run has no graph of steps.
    alone: bool = False
    choice: Mapping[str, Any] = field(default_factory=dict)
    #: What the model used to make the plan; it counts for the tree that starts with it.
    used: Amount = Amount()

    def record(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "graph": self.graph.record(),
            "alone": self.alone,
            "choice": dict(self.choice),
            "used": asdict(self.used),
        }

    @classmethod
    def of_record(cls, kept: Mapping[str, Any]) -> ShownPlan:
        graph = RunGraph.of_record(kept["graph"])
        used = Amount(**kept["used"])
        return cls(kept["question"], graph, kept["alone"], kept["choice"], used)


def _key(ends_ms: str, session: Any, digest: str) -> str:
    whose = json.dumps([str(session.tenant), proposer_of(session)[0]])
    return f"{ends_ms}:{hashlib.sha256(whose.encode()).hexdigest()}:{digest}"


def _digest(record: Mapping[str, Any]) -> str:
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


class ShownPlans:
    """Keeps and reads the plans in the tenant of the verified session."""

    def __init__(
        self, engine_of: Callable[[], Any], *, clock: Callable[[], float] = time.time
    ) -> None:
        self._records = ProcessKv(engine_of, PLANS_NAMESPACE)
        self._clock = clock

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    async def keep(self, session: Any, plan: ShownPlan) -> dict[str, Any]:
        """The reference that starts ``plan``, and when it ends."""
        now_ms = self._now_ms()
        for key, version in await self._records.first(_CLEARED):
            if int(key.partition(":")[0]) <= now_ms:
                await self._records.remove(key, version)
        record, ends_ms = plan.record(), now_ms + PLAN_TTL_MS
        digest = _digest(record)
        if not await self._records.cas(_key(str(ends_ms), session, digest), 0, record):
            raise RuntimeError("the plan was not kept")
        return {"plan": f"agent_plan:{ends_ms}:{digest}", "expires_at_ms": ends_ms}

    async def read(self, session: Any, reference: str) -> ShownPlan:
        """The plan that this person was shown; refused by name when there is none."""
        named = _REFERENCE.fullmatch(reference)
        if named is None:
            raise AgentStartRefused("plan_not_found")
        ends_ms, digest = named.groups()
        if int(ends_ms) <= self._now_ms():
            raise AgentStartRefused("plan_expired")
        found = await self._records.get(_key(ends_ms, session, digest))
        if found is None or _digest(found[0]) != digest:
            raise AgentStartRefused("plan_not_found")
        return ShownPlan.of_record(found[0])
