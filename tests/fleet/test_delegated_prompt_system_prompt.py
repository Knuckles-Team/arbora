"""A delegated task runs inside its admitting connector's served prompt (ARBORA-FLEET-R040.4)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from meristem.graph import RunRequest, default_run_plan

from arbora import agent_runs, work_items
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.core.settings import RuntimeConfig
from arbora.fleet.connector_prompt import connector_system_prompt
from arbora.mcp_server.harness_ports import shaped_run_plan
from arbora.run_origin import RunOriginRegistry
from tests.a2a.test_operation_bridge import session as Session
from tests.test_current_plan_publication import claim, engine

PROMPT_META = {"team.knuckles/prompt": {"systemPromptFor": ["triage"]}}
HOST_DEFAULT = "host default instructions"


def _ok(value: Any) -> Any:
    return SimpleNamespace(code="OK", value=value)


class Relay:
    """The served relay: the connector's prompt list and the render of one prompt."""

    def __init__(self, rows: list[dict[str, Any]], refuse: bool = False) -> None:
        self.rows, self.refuse = rows, refuse
        self.calls: list[tuple[str, Any]] = []

    async def __call__(self, op_id, params, caller, surface, *, services):
        self.calls.append((op_id, params))
        if self.refuse:
            return SimpleNamespace(code="NOT_FOUND", details={})
        if op_id == "fleet.prompts.list":
            return _ok({"items": self.rows})
        assert op_id == "fleet.prompts.get"
        return _ok(
            {
                "name": params["name"],
                "messages": [
                    {"role": "user", "text": "Guidance one.\n"},
                    {"role": "user", "content": {"type": "image"}},
                    {"role": "user", "text": "Guidance two. "},
                ],
            }
        )


async def _run(monkeypatch, relay: Relay) -> tuple[Any, Any]:
    monkeypatch.setattr(work_items, "get_work_item", lambda engine, key: {})
    monkeypatch.setattr("arbora.fleet.connector_prompt.invoke", relay)
    monkeypatch.setattr(
        "arbora.api.mcp.caller.caller_from_session", lambda session, **kw: "caller"
    )
    seen: dict[str, Any] = {}

    class Executor:
        async def execute_agent(self, request, *, session):
            owner = agent_runs.current_native_run(
                SimpleNamespace(run_id=request.run_id, metadata={"session": session})
            )
            plan = default_run_plan(
                RunRequest(task="t", agent_name="triage"),
                {"agent_model": "m", "system_prompt": HOST_DEFAULT},
            )
            seen["owner"] = owner
            seen["instructions"] = shaped_run_plan(plan, owner).instructions
            return "done"

    work_engine = engine()
    work_engine.work_item_graph = "__control__"
    authority = WorkItemA2AAuthority(
        lambda: work_engine,
        executor=Executor(),
        origins=RunOriginRegistry(),
        config=RuntimeConfig(),
    )
    authority.hosted_invocation = SimpleNamespace(services=object())
    authority.connector_prompt = connector_system_prompt
    await authority.runs._execute_claimed_run(
        work_engine,
        item_id="work-item:one",
        session=Session(),
        claim=claim(),
        agent_name="triage",
        task="inspect",
        task_id="task",
        context_id="context",
        run_id="run",
    )
    return seen["owner"], seen["instructions"]


@pytest.mark.spec("ARBORA-FLEET-R040.4")
async def test_a_delegated_task_runs_with_the_connector_prompt_as_system_prompt(
    monkeypatch,
) -> None:
    rows: list[dict[str, Any]] = [
        {"name": "z-other", "server": "triage", "_meta": {}},
        {"name": "b-system", "server": "triage", "_meta": PROMPT_META},
        {
            "name": "a-needs-arg",
            "server": "triage",
            "_meta": PROMPT_META,
            "arguments": [{"name": "x", "required": True}],
        },
    ]
    relay = Relay(rows)
    owner, instructions = await _run(monkeypatch, relay)
    assert instructions == owner.system_prompt == "Guidance one.\nGuidance two. "
    assert relay.calls == [
        ("fleet.prompts.list", {"servers": ["triage"], "limit": 100}),
        ("fleet.prompts.get", {"server": "triage", "name": "b-system"}),
    ]


@pytest.mark.spec("ARBORA-FLEET-R040.4")
async def test_a_prompt_less_or_refused_connector_keeps_the_host_default(
    monkeypatch,
) -> None:
    from arbora.observability import gateway_metrics as gm

    def gaps() -> float:
        return gm.DELEGATED_PROMPT_GAPS.labels(server="triage")._value.get()

    for relay in (
        Relay([{"name": "p", "server": "triage", "_meta": {}}]),
        Relay([], refuse=True),
    ):
        before = gaps()
        owner, instructions = await _run(monkeypatch, relay)
        assert gaps() == before + 1  # the surface_gap: prompts count is recorded
        assert owner.system_prompt is None
        assert instructions == HOST_DEFAULT
        assert all(op == "fleet.prompts.list" for op, _ in relay.calls)


@pytest.mark.spec("ARBORA-FLEET-R040.4")
def test_the_host_composes_the_connector_prompt_reader_into_the_a2a_authority() -> None:
    from arbora.a2a.composition import build_a2a_service
    from arbora.mcp_server import host_context

    service = build_a2a_service(
        engine_provider=lambda: None,
        origins=RunOriginRegistry(),
        config=RuntimeConfig(),
        connector_prompt=connector_system_prompt,
    )
    authority: Any = service.authority
    assert authority.connector_prompt is connector_system_prompt
    # The served host passes the same reader (the real production composition).
    assert host_context.connector_system_prompt is connector_system_prompt
