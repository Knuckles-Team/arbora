"""The host's native toolset serves the harness's flag and friction tools (ARBORA-HOST-R040.5)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from meristem.harness.knowledge_tools import (
    FLAG_TOOL,
    FRICTION_TOOL,
    FlagToolUnbound,
    require_knowledge_tools,
)

from arbora.mcp_server import harness_host
from arbora.mcp_server.harness_host import KnowledgeToolRefused

pytestmark = pytest.mark.spec("ARBORA-HOST-R040.5")


class _Write:
    """The served ``write`` verb: records each call and answers with one envelope."""

    def __init__(self, envelope: dict[str, Any]) -> None:
        self.envelope = envelope
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.envelope


def _tools(write: Any | None) -> Any:
    verbs = {"write": write} if write is not None else {}
    return SimpleNamespace(keys=lambda: frozenset({"find"}), verbs=verbs)


def test_a_host_serving_the_write_verb_offers_both_tools() -> None:
    names = harness_host.available_tools(_tools(_Write({})))
    require_knowledge_tools(names)
    assert {FLAG_TOOL, FRICTION_TOOL} <= set(names)


def test_a_host_without_the_write_verb_offers_neither_so_the_plan_refuses() -> None:
    names = harness_host.available_tools(_tools(None))
    assert FLAG_TOOL not in names and FRICTION_TOOL not in names
    with pytest.raises(FlagToolUnbound):
        require_knowledge_tools(names)


async def test_the_flag_tool_raises_through_the_write_verb_with_the_run_key() -> None:
    write = _Write({"ok": True, "result": {"value": {"flag_id": "flag-1"}}})
    toolset = harness_host.build_toolset(
        _tools(write), [FLAG_TOOL, FRICTION_TOOL], "run-r1", lambda _event: None
    )
    assert set(toolset.tools) == {FLAG_TOOL, FRICTION_TOOL}

    flag_id = await toolset.tools[FLAG_TOOL].function(
        target="skill:triage", kind="wrong", observation="gave a stale answer"
    )

    assert flag_id == "flag-1"
    (call,) = write.calls
    assert call["op"] == "knowledge.flag.raise"
    assert "op" not in call["params"]  # the engine envelope field is not a param
    assert "trace_node_id" not in call["params"]  # an empty trace node is omitted
    assert call["params"]["run_id"] == "r1"
    assert call["params"]["knowledge_kind"] == "skill"
    assert call["idempotency_key"].startswith("r1:")


async def test_the_friction_tool_sends_the_flat_report_without_caller_fields() -> None:
    write = _Write({"ok": True, "result": {"value": {"report_id": "r1:friction:1"}}})
    toolset = harness_host.build_toolset(
        _tools(write), [FRICTION_TOOL], "run-r1", lambda _event: None
    )

    report_id = await toolset.tools[FRICTION_TOOL].function(
        skill_ref="skill:triage",
        skill_version="1.0.0",
        tried="a",
        expected="b",
        happened="c",
    )

    assert report_id == "r1:friction:1"
    (call,) = write.calls
    assert call["op"] == "skills.friction.report"
    assert "report" not in call["params"]
    assert not {"tenant_id", "reported_by"} & set(call["params"])
    assert call["params"]["skill_ref"] == "skill:triage"


async def test_a_refused_call_surfaces_the_stable_code() -> None:
    write = _Write({"ok": False, "error": {"code": "POLICY_DENIED"}})
    toolset = harness_host.build_toolset(
        _tools(write), [FLAG_TOOL], "run-r1", lambda _event: None
    )

    with pytest.raises(KnowledgeToolRefused) as refused:
        await toolset.tools[FLAG_TOOL].function(
            target="term:x", kind="missing", observation="absent"
        )

    assert refused.value.code == "POLICY_DENIED"
