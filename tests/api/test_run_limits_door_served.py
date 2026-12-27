"""A run is held to its limits at the one door that every call passes (ARBORA-A2A-R034)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from test_invoke_contract import operation, run, setup_services
from test_invoke_governance import fleet_decision

from arbora.api.ops.fleet import FleetCallParams
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet.client_toolsets import _asked_calls
from arbora.security.run_limits import (
    RUN_STEPS,
    RunLimitExceeded,
    RunLimits,
    bind_run_limits,
    run_limits,
)
from tests._stated_calls import stated_calls
from tests.test_native_run_scope import scope

FIND = "papers/find"


def _agent(**limits: Any) -> Any:
    """The scope of a run whose checked agent has these limits."""
    held = {name: frozenset(value) for name, value in limits.items()}
    return scope(definition=SimpleNamespace(limits=RunLimits(**held)))


def _fleet() -> tuple[Any, Any]:
    async def effect(op: Any, params: Any, supplied: Any) -> Any:
        return fleet_decision()

    services, runtime, *_ = setup_services(
        operation(id="fleet.call", params=FleetCallParams), fleet_effect=effect
    )

    async def answer() -> dict[str, int]:
        return {"value": 1}

    runtime.on_dispatch = answer
    return services, runtime


def _call(services: Any, name: str) -> Any:
    server, tool = name.split("/")
    params = {"server": server, "tool": tool}
    key = f"key:{name}"
    return run(services, op_id="fleet.call", params=params, idempotency_key=key)


@pytest.mark.spec("ARBORA-A2A-R034.2")
@pytest.mark.parametrize(
    ("limits", "allowed", "refused"),
    [
        ({"tools": [FIND]}, [FIND], ["papers/delete", "mail/find"]),
        ({"tools": []}, [], [FIND]),
        ({"never": [FIND]}, ["papers/delete"], [FIND]),
        ({"tools": [FIND], "never": [FIND]}, [], [FIND]),
        ({}, [FIND], []),
    ],
    ids=["named", "nothing", "never", "never before named", "no limit"],
)
def test_a_connector_call_is_held_to_the_limits_of_its_run(
    limits: dict[str, Any], allowed: list[str], refused: list[str]
) -> None:
    services, runtime = _fleet()
    with _agent(**limits):
        for name in allowed:
            assert _call(services, name).code == "OK"
        for name in refused:
            answer = _call(services, name)
            assert answer.code == "RUN_LIMIT_EXCEEDED"
            assert answer.details["field"] == name
    assert len(runtime.calls) == len(allowed)


@pytest.mark.spec("ARBORA-A2A-R034.2")
def test_an_operation_needs_its_own_entry_and_a_run_can_always_finish_itself() -> None:
    services, runtime, *_ = setup_services(operation(id="graph.read"))
    params = {"idempotency_key": "k"}
    with _agent(tools=[FIND]):
        assert run(services, op_id="graph.read", **params).code == "RUN_LIMIT_EXCEEDED"
        assert runtime.calls == []
        assert all(run_limits().allows(step) for step in RUN_STEPS)
    with _agent(tools=["graph.read"]):
        assert run(services, op_id="graph.read", **params).code != "RUN_LIMIT_EXCEEDED"


@pytest.mark.spec("ARBORA-A2A-R034.1")
def test_a_run_inside_a_run_never_gets_more() -> None:
    asks, never = frozenset({"papers/send"}), frozenset({"papers/delete"})
    around = RunLimits(frozenset({FIND, "papers/send"}), never, asks)
    with bind_run_limits(around):
        with bind_run_limits(RunLimits()):
            assert run_limits() == around
        with bind_run_limits(RunLimits(frozenset({FIND, "mail/send"}))):
            assert run_limits() == RunLimits(frozenset({FIND}), never, asks)
        assert run_limits() == around
    assert run_limits() == RunLimits()


@pytest.mark.spec("ARBORA-A2A-R034.1")
async def test_a_call_past_the_door_is_refused_in_a_run_with_limits() -> None:
    sent: list[str] = []

    async def call_tool(name: str, arguments: Any) -> str:
        sent.append(name)
        return "done"

    async def list_tools() -> list[Any]:
        return []

    toolset = SimpleNamespace(client=SimpleNamespace(list_tools=list_tools))
    judge: Any = SimpleNamespace(require=lambda *_call: None)
    asked = _asked_calls(toolset, judge)
    with bind_run_limits(RunLimits(frozenset({FIND}))):
        with pytest.raises(RunLimitExceeded, match="outside of arbora's door"):
            await asked(None, call_tool, "find", {})
    assert sent == []
    assert await asked(None, call_tool, "find", {}) == "done"


@pytest.mark.spec("ARBORA-BUILTIN-R096")
def test_a_guardrail_makes_a_call_ask_and_changes_nothing_about_who_may_answer() -> (
    None
):
    calls = stated_calls(("papers", "send"), ("mail", "send"))
    write = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)
    ways = [calls.judged("papers", "send", write)]
    who = [calls.only_a_person("papers", "send", False, {})]
    with bind_run_limits(RunLimits(asks=frozenset({"papers/send"}))):
        ways.append(calls.judged("papers", "send", write))
        who.append(calls.only_a_person("papers", "send", False, {}))
        assert calls.judged("mail", "send", write) == write
    assert ways == [write, (Effect.DESTRUCTIVE, Confirm.PLAN, PrincipalRule.ANY)]
    assert who[0] == who[1]


@pytest.mark.spec("ARBORA-A2A-R034.2")
async def test_a_limited_run_finds_only_the_tools_that_it_may_call() -> None:
    from arbora.fleet.catalog_items import CatalogItem, FleetCatalog

    async def offered() -> list[CatalogItem]:
        return [
            CatalogItem(id=f"{server}:{tool}", kind="tool", name=tool, server=server)
            for server, tool in (
                ("papers", "find"),
                ("papers", "delete"),
                ("m", "find"),
            )
        ]

    async def visible(_item: CatalogItem, _caller: Any) -> bool:
        return True

    catalog = FleetCatalog([offered], visible)
    caller = SimpleNamespace(tenant="t", effective_scopes=frozenset({"mcp:discover"}))
    assert len(await catalog.tool_counts()) == 2
    everything = await catalog.tool_names(caller)
    with bind_run_limits(RunLimits(tools=frozenset({FIND}))):
        assert await catalog.tool_names(caller) == {"papers": ["find"]}
        assert await catalog.get("papers:delete", caller) is None
    assert sum(map(len, everything.values())) == 3
