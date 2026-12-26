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
        #: Who takes a part of a split question, by the text of the part.
        self.takes: dict[str, str] = {}
        self.fault: Exception | None = None
        self.asked: list[str] = []

    async def send(self, method: str, params: dict[str, Any], tenant: str) -> Any:
        assert (method, tenant) == ("Decide", "tenant:one")
        if self.fault is not None:
            raise self.fault
        asked = params["request"]
        [name] = {item["name"] for item in asked["params"]} - {"graph"}
        self.asked.append(name)
        parts = _parts_of(asked)
        answer = self._doers(parts) if parts else self._workflow()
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

    def _doers(self, parts: list[dict[str, Any]]) -> dict[str, Any]:
        return self._agent() if len(parts) == 1 else self._parts(parts)

    def _found(self, parts: list[dict[str, Any]]) -> dict[str, str]:
        asked = (part for part in parts if part.get("agent") is None)
        return {part["id"]: self.takes.get(part["text"], "") for part in asked}

    def _parts(self, parts: list[dict[str, Any]]) -> dict[str, Any]:
        """The engine names the parts without an agent first, then the tied ones."""
        self.parts = parts
        found = self._found(parts)
        none = [name for name, agents in found.items() if not agents]
        tied = [f"{name}: {to}" for name, to in found.items() if "," in to]
        if none or tied:
            code = "NO_AGENT_FOR_STEP" if none else "AGENT_TIE"
            return _abstained(code, _named(none or tied))
        return {
            "answer": {"type": "task_plan", "value": {"agent_choices": _rows(found)}}
        }

    def choice(self, workflows: Any = None, propose: Any = None) -> AgentChoice:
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
            propose=propose,
        )


def _parts_of(asked: dict[str, Any]) -> list[dict[str, Any]]:
    """The parts of a question for agents; none of one for workflows."""
    values = {item["name"]: item["value"]["value"] for item in asked["params"]}
    return list(values.get("agent_query", {}).get("parts", ()))


def _rows(found: dict[str, str]) -> list[dict[str, Any]]:
    row = {"relevance_q32": _q32(0.6), "words": ["one"]}
    return [{"task_id": name, "agent_id": to, **row} for name, to in found.items()]


def _named(parts: list[str]) -> str:
    """The engine names 16 parts and counts the others."""
    more = [f"and {len(parts) - 16} more"] if len(parts) > 16 else []
    return "; ".join([*parts[:16], *more])


def _abstained(code: str, detail: str) -> dict[str, Any]:
    reason = {"reason": "family", "family": "task_plan", "code": code, "detail": detail}
    return {"outcome": {"outcome": "abstained", "reasons": [reason]}}
