"""Knowledge flag operations (ARBORA-OPS-R950)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops import knowledge
from tests.api._knowledge_support import NO_OP, caller_context, record_engine
from tests.test_served_operation_api import _call, served  # noqa: F401


@pytest.mark.spec("ARBORA-OPS-R950")
async def test_raise_resolve_get_list_forward_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = record_engine(monkeypatch, knowledge, {"flag_id": "f1"})
    context = caller_context()
    raised = await knowledge.handle_flag_raise(
        context,
        {
            "knowledge_kind": "skill",
            "flag_kind": "wrong",
            "target_ref": "skill:x@1",
            "what_observed": "it failed",
            "run_id": "r1",
            "at_ms": 5,
            "suggested_correction": None,
        },
        NO_OP,
    )
    assert raised == {"value": {"flag_id": "f1"}}
    await knowledge.handle_flag_resolve(
        context, {"flag_id": "f1", "resolution": "adopt"}, NO_OP
    )
    await knowledge.handle_flag_get(context, {"flag_id": "f1"}, NO_OP)
    await knowledge.handle_flag_list(context, {"state": "open", "limit": None}, NO_OP)
    assert sent == [
        (
            "KnowledgeFlag",
            {
                "op": "raise",
                "knowledge_kind": "skill",
                "flag_kind": "wrong",
                "target_ref": "skill:x@1",
                "what_observed": "it failed",
                "run_id": "r1",
                "at_ms": 5,
            },
            True,
        ),
        (
            "KnowledgeFlag",
            {"op": "resolve", "flag_id": "f1", "resolution": "adopt"},
            True,
        ),
        ("KnowledgeFlag", {"op": "get", "flag_id": "f1"}, False),
        ("KnowledgeFlag", {"op": "list", "state": "open"}, False),
    ]
    # No body field can name the tenant or the actor.
    assert not {"tenant", "graph", "actor"} & set(
        knowledge.FlagRaiseParams.model_fields
    )


@pytest.mark.spec("ARBORA-OPS-R950")
def test_flag_operations_refuse_a_caller_without_the_scope(
    served: Any,  # noqa: F811
) -> None:
    app, _client = served
    for op_id, params in (
        ("knowledge.flag.get", {"flag_id": "f1"}),
        ("knowledge.flag.list", {}),
    ):
        reply = _call(app, op_id, params)
        assert reply.status_code == 403, reply.text
        assert reply.json()["error"]["code"] == "SCOPE_REQUIRED"


@pytest.mark.spec("ARBORA-OPS-R950")
def test_flag_reads_are_served_to_a_caller_with_the_scope(
    served: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    from tests.api._served_support import RecordingEngine, person

    app, client = served
    caller = person("one")
    engine = RecordingEngine().route(
        client,
        monkeypatch,
        {"KnowledgeFlag": {"flags": []}},
        {"fixture-verified": replace(caller, roles=(*caller.roles, "knowledge:flag"))},
    )
    for op_id, params in (
        ("knowledge.flag.get", {"flag_id": "f1"}),
        ("knowledge.flag.list", {}),
    ):
        reply = _call(app, op_id, params)
        assert reply.status_code == 200, reply.text
    assert engine.names() == ["KnowledgeFlag", "KnowledgeFlag"]
