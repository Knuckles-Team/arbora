"""The use cases as stored workflows of the engine (ARBORA-FLEET-R099.6).

The registry of the engine is the only store. Each case that can run stands there with its
steps, their order and their pinned agents, so that a plain question finds it. A start
builds the graph from the catalogue again; the registration only says which case it is.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from medulla import EngineResponseError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.run_graph import ANSWER_STEP, GraphStep, RunGraph, StepAgent
from arbora.usecase.catalogue import UsecaseCase
from arbora.usecase.run_graphs import WORKFLOW_PREFIX, UsecaseGraphs

__all__ = ["WorkflowRecords", "registration_of"]

logger = logging.getLogger(__name__)

WORKFLOW_LABEL = "WorkflowRegistration"
_MAX_REGISTRATIONS = 10_000
#: ``(graph) -> graph`` with every agent in the definition that it has now.
Pinned = Callable[[RunGraph], Awaitable[RunGraph]]
#: ``(method, params, tenant) -> answer`` as the process of arbora.
Send = Callable[[str, dict[str, Any], str], Awaitable[Any]]


def _step(step: Any, assistant: StepAgent) -> dict[str, Any]:
    """One step for the engine; the assistant itself does a step without another agent."""
    agent = step.agent or assistant
    return {
        "step_id": step.step_id,
        "prompt": step.prompt,
        "depends_on": sorted(step.after),
        "changes": step.changes,
        "agent": {
            "agent_id": agent.agent_id,
            "version": agent.version,
            "definition_digest": agent.definition_digest,
        },
    }


def registration_of(
    case: UsecaseCase, graph: RunGraph, assistant: StepAgent
) -> dict[str, Any]:
    """What the engine stores of ``case``, without its version."""
    body = {
        "steps": [_step(step, assistant) for step in graph.steps],
        "summary": case.title or case.question,
        "questions": [case.question],
    }
    text = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    digest = "sha256:" + hashlib.sha256(text).hexdigest()
    return {**body, "workflow_id": graph.workflow_id, "content_digest": digest}


def _number(version: Any) -> int:
    return int(version) if str(version).isdigit() else 0


def _identity(row: Mapping[str, Any]) -> dict[str, str]:
    return {
        "workflow_id": str(row["workflow_id"]),
        "version": str(row["version"]),
        "content_digest": str(row["content_digest"]),
    }


class _Stored:
    """What the engine holds of one workflow: its newest version, and all that are active."""

    def __init__(self, rows: Iterable[Mapping[str, Any]]) -> None:
        self.rows = sorted(rows, key=lambda row: _number(row["version"]))
        self.active = [row for row in self.rows if row.get("lifecycle") == "active"]

    def is_now(self, digest: str) -> bool:
        """Whether the newest version is active and says just this."""
        newest = self.rows[-1] if self.rows else {}
        return newest in self.active and newest.get("content_digest") == digest

    @property
    def older(self) -> list[Mapping[str, Any]]:
        """The active versions before the newest one."""
        return [row for row in self.active if row is not self.rows[-1]]

    @property
    def next_version(self) -> str:
        return str(1 + max((_number(row["version"]) for row in self.rows), default=0))


_NOTHING = _Stored(())


class WorkflowRecords:
    """Writes the cases that can run now; a case that says the same is not written again."""

    def __init__(
        self, graphs: UsecaseGraphs, send: Send, tenant: str, pinned: Pinned
    ) -> None:
        self._graphs, self._pinned = graphs, pinned
        self._send, self._tenant = send, tenant

    async def refresh(self) -> None:
        """Store each case that can run and is new or changed, and withdraw what is gone."""
        stored = await self._stored()
        assistant = await self._assistant()
        cases = {f"{WORKFLOW_PREFIX}{case.id}": case for case in self._graphs.cases}
        written = [
            name
            for name, case in cases.items()
            if await self._try(case, assistant, stored.get(name, _NOTHING))
        ]
        gone = [held for name, held in stored.items() if _is_gone(name, cases)]
        for row in (row for held in gone for row in held.active):
            await self._withdraw(row)
        if written:
            logger.info("stored use cases as workflows: %s", ", ".join(written))

    async def _assistant(self) -> StepAgent:
        from arbora.core.agent_names import FLEET_AGENT_NAME

        agent = StepAgent(FLEET_AGENT_NAME, "default-agent")
        alone = RunGraph("", (GraphStep(ANSWER_STEP, "", "", agent=agent),))
        return (await self._pinned(alone)).agents[0]

    async def _stored(self) -> dict[str, _Stored]:
        from arbora.api.ops.engine_calls import node_rows

        request = {"label": WORKFLOW_LABEL, "limit": _MAX_REGISTRATIONS}
        raw = await self._send("GetNodesByLabel", request, self._tenant)
        by_id: dict[str, list[Mapping[str, Any]]] = {}
        for _node, row in node_rows(raw):
            by_id.setdefault(str(row.get("workflow_id") or ""), []).append(row)
        return {name: _Stored(rows) for name, rows in by_id.items()}

    async def _try(
        self, case: UsecaseCase, assistant: StepAgent, have: _Stored
    ) -> bool:
        """:meth:`_store`, where a refusal of the engine holds up no other case."""
        try:
            return await self._store(case, assistant, have)
        except EngineResponseError as refused:
            logger.warning("the use case %s is not stored: %s", case.id, refused)
            return False

    async def _store(
        self, case: UsecaseCase, assistant: StepAgent, have: _Stored
    ) -> bool:
        """Whether ``case`` got a new version."""
        try:
            graph = await self._pinned(self._graphs.in_words(case))
        except (OperationRefused, PermissionError) as refused:
            # Its connector is not here or not proven; the next pass looks again.
            logger.info("the use case %s can not run now: %s", case.id, refused)
            return False
        new = registration_of(case, graph, assistant)
        is_new = not have.is_now(new["content_digest"])
        if is_new:
            await self._write({**new, "version": have.next_version}, "active")
        for row in have.active if is_new else have.older:
            await self._withdraw(row)
        return is_new

    async def _withdraw(self, row: Mapping[str, Any]) -> None:
        """A run that works keeps its version; a new question does not find this one."""
        await self._write(row, "withdrawn")

    async def _write(self, row: Mapping[str, Any], lifecycle: str) -> None:
        registration = {
            "identity": _identity(row),
            "owner_scope": "",
            "lifecycle": lifecycle,
            "steps": row.get("steps") or [],
            "summary": row.get("summary"),
            "questions": row.get("questions") or [],
        }
        op = {"op": "register", "registration": registration}
        await self._send("WorkflowRegistry", {"op": op}, self._tenant)


def _is_gone(name: str, cases: Mapping[str, UsecaseCase]) -> bool:
    """Whether ``name`` is a use case that the catalogue holds no longer."""
    return name.startswith(WORKFLOW_PREFIX) and name not in cases
