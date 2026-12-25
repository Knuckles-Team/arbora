"""Role template and instance operations (ARBORA-OPS-R917.1, R917.2)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import operator_surface as surface
from arbora.api.ops.template_view import template_row
from tests.api._engine_double import EngineDouble, context

_OPS = {op.id: op for op in surface.operations()}


@pytest.mark.spec("ARBORA-OPS-R917.1")
async def test_templates_list_reads_engine_library_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listed = _OPS["roles.templates.list"]
    assert listed.scopes == frozenset({"registry:read"})
    engine = EngineDouble(monkeypatch)
    engine.serve(
        "AgentTemplate",
        lambda p: (
            {"templates": [{"template_id": "t1"}], "next_cursor": "c2"}
            if p["op"]["op"] == "list"
            else {"entry": {"template_id": p["op"]["template_id"], "digest": "d"}}
            if p["op"]["template_id"] == "t1"
            else {}
        ),
        "AgentTemplateOpList",
    )
    engine.install(surface)
    page = await surface.handle_engine(context(), {"limit": 10, "cursor": None}, listed)
    [row] = page["templates"]
    assert row["template_id"] == "t1"
    assert page["next_cursor"] == "c2"
    assert engine.sent[0][1]["op"]["request"]["tenant_id"] == "tenant:one"
    got = await surface.handle_engine(
        context(), {"template_id": "t1"}, _OPS["roles.templates.get"]
    )
    assert got["value"]["digest"] == "d"
    with pytest.raises(OperationRefused) as unknown:
        await surface.handle_engine(
            context(), {"template_id": "nope"}, _OPS["roles.templates.get"]
        )
    assert unknown.value.code == "NOT_FOUND"


def _template(**changed: Any) -> dict[str, Any]:
    pins = [{"component_id": f"mcp:shop/tool/t{n}"} for n in range(1000)]
    broad = "call a write-capable tool without the operator's approval"
    rules = {"never": ["call t1", broad], "approval_required": ["call t2", "call gone"]}
    return {
        "template_id": "shop/clerk",
        "title": "Clerk",
        "goal": "Answers questions about orders.",
        "lifecycle": "published",
        "origin": {"source": "connector_pack", "connector": "shop"},
        "missing_tools": ["t_old"],
        "base": {
            "tools": pins,
            "skills": [],
            "runtime": {"conduct": {"guardrails": rules}},
        },
        **changed,
    }


@pytest.mark.spec("ARBORA-OPS-R917.1")
def test_a_row_says_whether_the_agent_starts_and_what_is_only_told() -> None:
    row = template_row(_template())
    assert "base" not in row
    assert (row["title"], row["missing_tools"]) == ("Clerk", ["t_old"])
    start = row["start"]
    assert (start["connector"], start["tools"]) == ("shop", 1000)
    assert (start["startable"], start["reason"], start["message"]) == (True, None, None)
    assert start["only_told"] == {
        "never": ["call a write-capable tool without the operator's approval"],
        "approval_required": ["call gone"],
    }


@pytest.mark.spec("ARBORA-OPS-R917.1")
@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"blocked": "no_tool"}, "agent_without_tools"),
        ({"blocked": "prompt_arguments"}, "agent_needs_arguments"),
        ({"blocked": "a_new_word"}, "agent_not_startable"),
        ({"lifecycle": "retired"}, "agent_removed"),
        ({"origin": {"source": "request"}}, "agent_connector_not_proven"),
        ({"base": None, "origin": 7}, "agent_connector_not_proven"),
    ],
)
def test_a_row_that_does_not_start_says_why(
    changed: dict[str, Any], reason: str
) -> None:
    start = template_row(_template(**changed))["start"]
    assert (start["startable"], start["reason"]) == (False, reason)
    assert start["message"].endswith(".")


@pytest.mark.spec("ARBORA-OPS-R917.1")
@pytest.mark.parametrize("odd", [None, "text", 7, [], {"base": {"tools": "x"}}])
def test_an_odd_row_never_fails_the_page(odd: Any) -> None:
    assert template_row(odd)["start"]["startable"] is False


@pytest.mark.spec("ARBORA-OPS-R917.2")
async def test_instance_binds_template_to_profile_and_refuses_widening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create = _OPS["roles.instances.create"]
    assert create.scopes == frozenset({"agent:component-write"})
    params: dict[str, Any] = {
        "template_id": "t1",
        "binding": {"instance_id": "role:one", "bindings": {}},
    }
    profiles: dict[str, Any] = {}
    engine = EngineDouble(monkeypatch)
    engine.serve(
        "KvGet",
        lambda p: (
            {"value": json.dumps(profiles[engine.tenant]).encode(), "version": 3}
            if engine.tenant in profiles
            else None
        ),
    )

    def template(p: dict[str, Any]) -> Any:
        request = p["op"]["request"]
        if request["bindings"] == {"widen": True}:
            raise EngineRefusal("BINDING_WIDENS_TEMPLATE")
        return {"entry": {"agent_id": request["agent_id"], "entry_revision": 1}}

    engine.serve("AgentTemplate", template)
    engine.install(surface)
    with pytest.raises(OperationRefused) as unset:
        await surface.handle_instance_bind(context(), params, create)
    assert unset.value.code == "PROFILE_UNSET"
    profiles["tenant:one"] = {"entity": "e"}
    kv = engine.sent[0]
    assert kv[0] == "KvGet" and kv[1] == {
        "namespace": "business.profile",
        "key": "profile",
    }
    # The other tenant still has no profile: its answer is the same refusal.
    with pytest.raises(OperationRefused) as other:
        await surface.handle_instance_bind(context("tenant:two"), params, create)
    assert other.value.code == "PROFILE_UNSET"
    bound = await surface.handle_instance_bind(context(), params, create)
    assert bound["value"]["agent_id"] == "role:one"
    sent = [s for s in engine.sent if s[0] == "AgentTemplate"][-1]
    assert sent[1]["op"]["request"]["tenant_id"] == "tenant:one" and sent[2] is True
    with pytest.raises(EngineRefusal) as widening:
        await surface.handle_instance_bind(
            context(),
            {
                "template_id": "t1",
                "binding": {"instance_id": "role:one", "bindings": {"widen": True}},
            },
            create,
        )
    assert widening.value.code == "BINDING_WIDENS_TEMPLATE"
    with pytest.raises(OperationRefused) as nameless:
        await surface.handle_instance_bind(
            context(), {"template_id": "t1", "binding": {}}, create
        )
    assert nameless.value.code == "INVALID_ARGUMENT"
