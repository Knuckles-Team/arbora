"""An engine that chooses workflows and agents, with the answers in the shape of the real one.

The shapes are the ones of recorded answers. ``tests/scenarios/test_choice_real_boot.py``
asks the real engine.
"""

from __future__ import annotations

from typing import Any

from arbora.a2a.choice import AgentChoice

ONE = 1 << 32


def _q32(score: float) -> int:
    return int(score * ONE)


class ChoosingEngine:
    """``workflows`` and ``agents`` are the likeness of each one, the best first."""

    def __init__(self) -> None:
        self.workflows: dict[str, float] = {}
        self.agents: dict[str, float] = {}
        self.fault: Exception | None = None
        self.asked: list[str] = []

    async def send(self, method: str, params: dict[str, Any], tenant: str) -> Any:
        assert (method, tenant) == ("Decide", "tenant:one")
        if self.fault is not None:
            raise self.fault
        asked = params["request"]
        [name] = {item["name"] for item in asked["params"]} - {"graph"}
        self.asked.append(name)
        answer = self._workflow() if name == "workflow_query" else self._agent()
        return {"records": [{**answer, "inputs": {"params": self._read(asked)}}]}

    def _read(self, asked: dict[str, Any]) -> list[dict[str, Any]]:
        """The parameters as the record holds them: with what the engine found."""
        rows = [
            {"identity": {"workflow_id": name}, "score_q32": _q32(score), "text": ""}
            for name, score in self.workflows.items()
        ]
        found = {"considered": len(rows), "matches": rows}
        return [
            {
                "name": item["name"],
                "value": {**item["value"], "value": {"text": "", "ranking": found}},
            }
            if item["name"] == "workflow_query"
            else item
            for item in asked["params"]
        ]

    def _workflow(self) -> dict[str, Any]:
        scores = [*self.workflows.values(), 0.0, 0.0]
        if scores[0] < 0.5:
            return _abstained("NO_WORKFLOW_FOR_QUESTION", "none speaks of it")
        if scores[0] - scores[1] < 0.05:
            return _abstained("WORKFLOW_TIE", " and ".join(self.workflows))
        return {"answer": {"type": "task_plan", "value": {"tasks": []}}}

    def _agent(self) -> dict[str, Any]:
        ranked = list(self.agents.items())
        if not ranked:
            return _abstained("NO_AGENT_FOR_STEP", "request")
        if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
            return _abstained("AGENT_TIE", f"request: {', '.join(self.agents)}")
        name, score = ranked[0]
        choice = {
            "task_id": "request",
            "agent_id": name,
            "relevance_q32": _q32(score),
            "words": ["mailing", "list"],
        }
        for other, less in ranked[1:2]:
            choice |= {"next_agent_id": other, "next_relevance_q32": _q32(less)}
        return {"answer": {"type": "task_plan", "value": {"agent_choices": [choice]}}}

    def choice(self, workflows: Any = None) -> AgentChoice:
        pin = {"component_id": "s", "kind": "feature_schema"}
        return AgentChoice(
            self.send,
            graph="g",
            feature_schema=lambda tenant: {
                **pin,
                "definition_digest": "sha256:" + "a" * 64,
            },
            principal=lambda: "arbora-process",
            workflows=workflows,
        )


def _abstained(code: str, detail: str) -> dict[str, Any]:
    reason = {"reason": "family", "family": "task_plan", "code": code, "detail": detail}
    return {"outcome": {"outcome": "abstained", "reasons": [reason]}}
