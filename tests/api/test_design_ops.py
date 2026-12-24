"""Design agent discovery and artifact reads (ARBORA-OPS-R985)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import design

OPS = {op.id: op for op in design.operations()}
ARTIFACT = {
    "artifact_ref": "blob:art-1",
    "manifest": {"files": ["index.html"], "network": []},
    "digest": "d" * 64,
    "execution_ref": "exec-1",
    "skill_revision": "s-4",
    "source_revision": "r-9",
}


class _Path:
    """The injected PATH read: only these executables exist."""

    def __init__(self, present: set[str]) -> None:
        self.present = present
        self.asked: list[list[str]] = []

    def find(self, names: list[str]) -> list[dict[str, Any]]:
        self.asked.append(names)
        return [
            {
                "executor_id": n,
                "capabilities": ["design"] if n in self.present else [],
                "available": n in self.present,
            }
            for n in names
        ]


def _context(executables: list[str], present: set[str]) -> Any:
    config = SimpleNamespace(design_executables=executables)
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant-a"),
        services={"config": config, "design_discovery": _Path(present)},
    )


@pytest.mark.spec("ARBORA-OPS-R985")
@pytest.mark.asyncio
async def test_agents_are_path_discovered_with_admitted_sequence_and_artifacts_are_caller_scoped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        sent.append((method, params))
        if method == design.SEQUENCE_METHOD:
            return {
                "skills": [f"skill:{params['request']['executor_id']}:1", "skill:b"]
            }
        return ARTIFACT if params["request"]["artifact_ref"] == "blob:art-1" else {}

    monkeypatch.setattr(design, "engine_send", send)
    context = _context(["zeta", "alpha", "beta"], {"alpha", "zeta"})
    first = (
        await design.handle_design_agents_list(
            context, {"limit": 2}, OPS["design.agents.list"]
        )
    )["value"]
    assert [a["executor_id"] for a in first["agents"]] == ["alpha", "beta"]
    assert first["next_cursor"] == "beta"
    alpha, beta = first["agents"]
    assert alpha["availability"] == "available" and alpha["capabilities"] == ["design"]
    assert beta["availability"] == "unavailable" and beta["capabilities"] == []
    assert alpha["admitted_skill_sequence"] == ["skill:alpha:1", "skill:b"]
    last = (
        await design.handle_design_agents_list(
            context, {"limit": 2, "cursor": "beta"}, OPS["design.agents.list"]
        )
    )["value"]
    assert [a["executor_id"] for a in last["agents"]] == ["zeta"]
    assert last["next_cursor"] is None
    # No configured executables means none is discovered and the engine is not asked.
    sent.clear()
    empty = (
        await design.handle_design_agents_list(
            _context([], set()), {"limit": 5}, OPS["design.agents.list"]
        )
    )["value"]
    assert empty == {"agents": [], "next_cursor": None} and sent == []

    got = (
        await design.handle_design_artifacts_get(
            context, {"artifact_ref": "blob:art-1"}, OPS["design.artifacts.get"]
        )
    )["value"]
    assert got == ARTIFACT
    assert sent[-1][1]["request"] == {"artifact_ref": "blob:art-1"}
    with pytest.raises(OperationRefused) as absent:
        await design.handle_design_artifacts_get(
            context, {"artifact_ref": "blob:other"}, OPS["design.artifacts.get"]
        )
    assert absent.value.code == "NOT_FOUND"
    assert {op.id: op.scopes for op in OPS.values()} == {
        "design.agents.list": {"fleet:read"},
        "design.artifacts.get": {"fleet:read", "source:read"},
    }
    assert all(op.effect.name == "READ" for op in OPS.values())
