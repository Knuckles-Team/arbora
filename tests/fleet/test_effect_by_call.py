"""Who may judge its own calls, what is sent, and what ends the trust (ARBORA-OPS-R867.6)."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from mcp.shared.exceptions import MCPError
from scion_sdk.mcp import dispatch_effect

from arbora.api.domain.fleet.effect_by_call import (
    APPROVAL_STATE_META_KEY,
    CONSEQUENCES,
    EFFECT_META_KEY,
    UnapprovedCall,
    declares_effect_by_call,
    send_tool_call,
    unapproved_call,
)
from arbora.api.errors import FleetRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import Effect
from arbora.core.settings import RuntimeConfig
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.catalog_items import CatalogItem, items_from_eg_catalog
from arbora.fleet.catalog_sources import _merge_probed_item, _ServerPolicy
from arbora.fleet.gateway_ops import AdmittedTool, ConfirmingTools, FleetGateway
from arbora.fleet.server_admin import ServerAdmin, install_server_admin
from arbora.fleet.server_registry import (
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
    install_registry_view,
    registration_digest,
    registry_view,
)
from arbora.fleet.server_report import class_row
from arbora.observability.correlation import bind_carrier
from tests._stated_calls import stated_calls, stated_packs
from tests.api.test_connector_approval_forward import _mux
from tests.fleet.conftest import stdio_fleet_authority  # noqa: F401

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-OPS-R867.6")]

SERVER, TOOL = "notes", "notes_graphql"
#: A request that only its connector can judge.
LOOK = {"query": "{ notes { title } }"}
FLAGGED = {"effect_by_call": True, "consequences": ["outsiders"]}
NEEDS_APPROVAL = {
    "reason": "approval_required",
    "effect": "destructive",
    "stage": "before_effect",
    "because": "declared",
}
GATED = {"scion/effect_by_call": True}


def _reg(kind: str = "connector", name: str = SERVER) -> ServerRegistration:
    return ServerRegistration.model_validate(
        {
            "name": name,
            "url": "http://127.0.0.1:9/mcp",
            "allowed_private_hosts": ["127.0.0.1"],
            "kind": kind,
        }
    )


@pytest.fixture
def admin(registry: Any) -> Iterator[ServerAdmin]:
    """The registration service over the recorded engine, with one connector."""
    service: Any = ServerAdmin(registry, None, None)

    async def direct(fn: Any, *args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    service._write = direct
    registry.register(_reg(), actor="op")
    install_server_admin(service)
    yield service
    install_server_admin(None)


def _tool(**changes: Any) -> AdmittedTool:
    fields: dict[str, Any] = {
        "annotations": {"destructiveHint": True},
        "effect_override": None,
        "required_scopes": frozenset(),
        "credential_mode": "delegated",
        "effect_by_call": True,
    }
    return AdmittedTool(**{**fields, **changes})


def _result(
    effect: str | None = None, *, error: bool = False, code: str = "CHILD_REFUSED"
) -> Any:
    meta = {} if effect is None else {EFFECT_META_KEY: effect}
    return SimpleNamespace(meta=meta, is_error=error, code=code)


def _gateway(
    answer: Any = None, tool: AdmittedTool | None = None, live: Any = GATED
) -> Any:
    """A gateway whose child answers ``answer`` over the real send; ``sent`` holds the metadata."""
    sent: list[Any] = []

    async def tool_for(_server: str, _name: str, _caller: Any) -> AdmittedTool:
        return tool or _tool()

    async def allow(_server: str, _tool: str, _caller: Any) -> bool:
        return True

    async def call_tool(_name: str, _arguments: Any, meta: Any = None) -> Any:
        sent.append(meta)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    async def delegated(server: str, name: str, arguments: Any, _caller: Any) -> Any:
        try:
            result = await send_tool_call(call_tool, server, name, arguments, {}, live)
        except MCPError as exc:
            raise FleetRefusal("CHILD_REFUSED", server, name) from exc
        if result.is_error:
            raise FleetRefusal(result.code, server, name)
        return {"done": True}

    gateway = FleetGateway(
        tool_for=tool_for,
        policy_check=allow,
        delegated_call=delegated,
        confirming_tools=ConfirmingTools(),
        asked_calls=stated_calls((SERVER, TOOL), ("other", TOOL), ("unknown", TOOL)),
    )
    caller = SimpleNamespace(
        effective_scopes=frozenset({"mcp:delegate"}),
        session=object(),
        principal="alice",
        tenant="acme",
        request_id="request:1",
        direct=True,
    )

    async def judged(server: str = SERVER, arguments: Any = LOOK) -> bool:
        params = {"server": server, "tool": TOOL, "arguments": arguments}
        decision = await gateway.effect(None, params, caller)
        assert decision.effect is Effect.DESTRUCTIVE or not decision.effect_by_call
        return decision.effect_by_call

    async def call() -> Any:
        return await gateway.call_without_approval(caller, SERVER, TOOL, LOOK)

    return SimpleNamespace(judged=judged, call=call, sent=sent, gateway=gateway)


# -- the flag: accepted pack only -------------------------------------------


@pytest.mark.parametrize(
    ("body", "declared"),
    [
        (FLAGGED, True),
        ({"effect_by_call": True, "consequences": []}, True),
        ({"effect_by_call": True, "consequences": sorted(CONSEQUENCES)}, True),
        ({"effect_by_call": True}, False),
        ({"effect_by_call": True, "consequences": None}, False),
        ({"effect_by_call": True, "consequences": "outsiders"}, False),
        ({"effect_by_call": True, "consequences": ["outsiders", "teleport"]}, False),
        ({"effect_by_call": True, "consequences": ["money", "money"]}, False),
        ({"effect_by_call": True, "consequences": [["money"]]}, False),
        ({"effect_by_call": "true", "consequences": []}, False),
        ({"effect_by_call": 1, "consequences": []}, False),
        ({"consequences": []}, False),
    ],
)
async def test_the_flag_needs_a_known_declaration_of_consequences(
    body: Any, declared: bool
) -> None:
    assert declares_effect_by_call(body) is declared
    assert len(CONSEQUENCES) == 10


def _snapshot(body: Any, **digests: str) -> Any:
    entry = SimpleNamespace(
        kind="tool",
        server_name=SERVER,
        upstream_name=TOOL,
        summary="",
        tool_hints={"destructiveHint": True},
        entry_revision=1,
        **{"definition_digest": "d1", "content_digest": "c1", **digests},
    )
    content = SimpleNamespace(body=json.dumps(body).encode())
    provided = SimpleNamespace(entry=entry, content=content)
    component = SimpleNamespace(entry_revision=1, summary="")
    server = SimpleNamespace(component=component, provides=[provided])
    return SimpleNamespace(servers=[server])


async def test_the_flag_comes_from_the_recorded_pack_and_never_from_a_live_list() -> (
    None
):
    (item,) = items_from_eg_catalog(_snapshot(FLAGGED))
    assert item.effect_by_call and "effect_by_call" not in item.public()
    (undigested,) = items_from_eg_catalog(_snapshot(FLAGGED, content_digest=""))
    assert not undigested.effect_by_call

    policy = _ServerPolicy(frozenset(), frozenset(), "delegated", {})
    live = CatalogItem(
        id=item.id,
        kind="tool",
        name=TOOL,
        server=SERVER,
        details={"_meta": {"scion/effect_by_call": True, "scion/consequences": []}},
    )
    (plain,) = items_from_eg_catalog(_snapshot({"input_schema": {}}))
    for accepted in ({plain.id: plain}, {}):
        _merge_probed_item(accepted, live, policy=policy, subject_id=None)
        assert not accepted[item.id].effect_by_call


# -- who may judge ------------------------------------------------------------


async def test_only_a_registered_enabled_connector_judges_its_calls(
    admin: Any, registry: Any
) -> None:
    served = _gateway()
    assert await served.judged()
    registry.register(_reg("pending", "other"), actor="op")
    assert not await served.judged("other")
    registry.admit_external("other", approved={}, effects={}, unattended=(), actor="op")
    assert not await served.judged("other")
    assert not await served.judged("unknown")
    registry.set_desired(SERVER, "disabled", actor="op")
    assert not await served.judged()


async def test_without_a_loaded_registry_no_server_is_trusted(admin: Any) -> None:
    served = _gateway()
    view = registry_view()
    assert view is not None
    view.loaded = False
    assert not await served.judged()
    install_registry_view(None)  # every server then counts as a connector elsewhere
    assert not await served.judged()


@pytest.mark.parametrize(
    "changes",
    [
        {"effect_by_call": False},
        {"effect_override": "destructive"},
        {"attended_only": True},
        {"annotations": {"readOnlyHint": True}},
    ],
)
async def test_a_stricter_rule_of_the_tool_keeps_the_plan(
    admin: Any, changes: Any
) -> None:
    assert not await _gateway(tool=_tool(**changes)).judged()


# -- which calls ----------------------------------------------------------------


def _leaves(tool: str, arguments: Any, *, evidence: str = "") -> bool:
    calls = stated_calls((SERVER, tool))
    if evidence == "none":
        packs = stated_packs((SERVER, tool))
        calls = AskedCalls(lambda _server: "", packs)
    return calls.connector_may_judge(SERVER, tool, arguments)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("notes_sql", {"sql": "SELECT title FROM notes"}),
        ("notes_graphql", LOOK),
        ("notes_api_request", {"method": "GET", "path": "/notes"}),
    ],
)
async def test_statements_and_raw_requests_are_left_to_their_connector(
    tool: str, arguments: Any
) -> None:
    assert _leaves(tool, arguments)
    assert not _leaves(tool, arguments, evidence="none")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("notes_run_command", {"command": "ls"}),
        ("notes_execute", {"code": "print(1)"}),
        ("notes_api_request", {"method": "DELETE", "path": "/notes/1"}),
        ("notes_sql", {"sql": "SELECT 1", "script": "print(1)"}),
        ("notes_graphql", {"query": "{ a }", "extra": {"command": "ls"}}),
        ("notes_sql", {}),
        ("notes_create_command", {"method": "POST", "url": "/n"}),
        ("notes_call_tool", {"name": "add", "arguments": {}}),
        ("notes_add", {"title": "one"}),
    ],
    ids=[
        "command",
        "program",
        "destroying word",
        "statement with a program",
        "request with a command",
        "no statement",
        "a tool that keeps an address",
        "another tool",
        "ordinary tool",
    ],
)
async def test_every_other_call_keeps_its_plan(tool: str, arguments: Any) -> None:
    assert not _leaves(tool, arguments)


async def test_an_outside_server_never_judges_its_own_calls() -> None:
    calls = stated_calls((SERVER, TOOL))
    assert calls.connector_may_judge(SERVER, TOOL, LOOK)
    assert not calls.connector_may_judge("stranger", TOOL, LOOK)


async def test_a_call_whose_trust_ended_before_dispatch_is_not_sent(
    admin: Any, registry: Any
) -> None:
    served = _gateway(_result("read"))
    registry.set_by_call_hold(SERVER, f"{TOOL}: destructive", actor="arbora")
    with pytest.raises(OperationRefused, match="UNAVAILABLE") as refused:
        await served.call()
    assert "who judges the effect of a call" in str(refused.value.details)
    assert served.sent == []


# -- what is sent and what the answer means ------------------------------------


@pytest.mark.parametrize("effect", ["read", "write"])
async def test_a_call_states_that_no_approval_is_present(
    admin: Any, effect: str
) -> None:
    served = _gateway(_result(effect))
    assert await served.call() == {"done": True}
    assert served.sent == [{APPROVAL_STATE_META_KEY: "absent"}]
    assert await served.judged()


@pytest.mark.usefixtures("stdio_fleet_authority")
@pytest.mark.parametrize("oauth", [False, True], ids=["service", "oauth"])
async def test_both_child_sessions_carry_the_statement_for_this_call_only(
    tmp_path: Any, monkeypatch: Any, oauth: bool
) -> None:
    mux, session = _mux(tmp_path, monkeypatch, oauth=oauth)
    session.descriptor.meta.update(GATED)
    with unapproved_call("markets", "drop"):
        await mux.call_admitted_child_once("markets", "drop", {})
    with unapproved_call("markets", "another"):
        await mux.call_admitted_child_once("markets", "drop", {})
    await mux.call_admitted_child_once("markets", "drop", {})
    assert session.metas == [{APPROVAL_STATE_META_KEY: "absent"}, None, None]


@pytest.mark.usefixtures("stdio_fleet_authority")
@pytest.mark.parametrize("oauth", [False, True], ids=["service", "oauth"])
async def test_a_child_session_without_the_live_flag_carries_no_such_call(
    tmp_path: Any, monkeypatch: Any, oauth: bool
) -> None:
    mux, session = _mux(tmp_path, monkeypatch, oauth=oauth)
    with unapproved_call("markets", "drop") as sent:
        await mux.call_admitted_child_once("markets", "drop", {})
    assert (session.metas, sent.needs_approval) == ([], True)


async def test_a_refusal_before_any_effect_asks_for_an_approval(admin: Any) -> None:
    served = _gateway(MCPError(-32000, "approval_required", NEEDS_APPROVAL))
    with pytest.raises(FleetRefusal) as refused:
        await served.call()
    assert refused.value.code == "APPROVAL_REQUIRED"
    assert await served.judged()


@pytest.mark.parametrize("live", [None, {}, {"scion/effect_by_call": "true"}])
async def test_a_running_server_without_the_gate_gets_no_call(
    admin: Any, live: Any
) -> None:
    served = _gateway(_result("write"), live=live)
    with pytest.raises(FleetRefusal) as refused:
        await served.call()
    assert refused.value.code == "APPROVAL_REQUIRED"
    assert served.sent == []


@pytest.mark.parametrize(
    "data",
    [
        {"reason": "approval_required"},
        {"reason": "approval_required", "effect": "destructive", "because": "step"},
        {**NEEDS_APPROVAL, "stage": "after_effect"},
        {"stage": "before_effect"},
    ],
)
async def test_only_the_gate_of_the_connector_asks_for_an_approval(
    admin: Any, data: Any
) -> None:
    # Any other refusal can follow a step of the call, so it is not offered again.
    inner = MCPError(-32000, "approval_required", data)
    with pytest.raises(FleetRefusal) as refused:
        await _gateway(inner).call()
    assert refused.value.code == "CHILD_REFUSED"


async def test_an_error_after_an_effect_cannot_ask_for_a_second_run(admin: Any) -> None:
    late = _result("write", error=True, code="APPROVAL_REQUIRED")
    with pytest.raises(FleetRefusal) as refused:
        await _gateway(late).call()
    assert refused.value.code == "CHILD_REFUSED"


@pytest.mark.parametrize(
    "answer",
    [_result(error=True), _result("write", error=True), MCPError(-32602, "bad", None)],
    ids=["failed read", "failed write", "protocol error"],
)
async def test_an_ordinary_failure_ends_no_trust(admin: Any, answer: Any) -> None:
    served = _gateway(answer)
    with pytest.raises(FleetRefusal):
        await served.call()
    assert await served.judged()


# -- the trace ---------------------------------------------------------------


@pytest.fixture
def traced(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The arguments of each observer event that states an effect."""
    from arbora.observer import emit as observer

    seen: list[Any] = []

    def keep(kind: Any, subject: str, state: str, **rest: Any) -> bool:
        observer.validate(str(kind), subject, state, "", rest["attrs"], rest["tenant"])
        if state == "stated_effect":
            seen.append((str(kind), subject, rest["attrs"], rest["tenant"]))
        return True

    monkeypatch.setattr(observer, "emit", keep)
    return seen


@pytest.mark.parametrize(
    ("answer", "stated", "differs"),
    [
        (_result("write"), "write", "false"),
        (_result("read"), "read", "true"),
        (_result("destructive"), "destructive", "true"),
        (_result(), "unstated", "true"),
        (_result(error=True), "unstated", "true"),
        (MCPError(-32602, "bad", None), "unstated", "true"),
    ],
)
async def test_the_trace_shows_the_stated_effect_beside_the_decided_class(
    admin: Any, traced: list[Any], answer: Any, stated: str, differs: str
) -> None:
    with bind_carrier({"x-correlation-id": "run-1"}) as run_id:
        with contextlib.suppress(FleetRefusal):
            await _gateway(answer).call()
    ((kind, subject, attrs, tenant),) = traced
    assert (kind, subject) == ("decision", f"urn:arbora:fleet-server:{SERVER}")
    assert tenant == "acme"
    assert attrs == {
        "tool": TOOL,
        "stated_effect": stated,
        "decided_effect": "write",
        "differs": differs,
        "request_id": "request:1",
        "run_id": run_id,
    }


async def test_a_refusal_that_leads_to_a_plan_states_no_effect(
    admin: Any, traced: list[Any]
) -> None:
    with pytest.raises(FleetRefusal):
        await _gateway(MCPError(-32000, "approval_required", NEEDS_APPROVAL)).call()
    assert traced == []


# -- the hold ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "effect"),
    [
        (_result("destructive"), "destructive"),
        (_result("destructive", error=True), "destructive"),
        (_result(), "unstated"),
        (_result("harmless"), "unstated"),
    ],
)
async def test_an_effect_without_approval_ends_the_trust_until_a_person_releases_it(
    admin: Any, registry: Any, answer: Any, effect: str, caplog: Any
) -> None:
    served = _gateway(answer)
    try:
        await served.call()
    except FleetRefusal as refused:
        assert refused.code == "CHILD_REFUSED"
    assert f"effect {effect} of {TOOL}" in caplog.text
    assert not await served.judged()
    # Another process and a restart read it from the engine.
    registry.load()
    assert registry.get(SERVER).by_call_hold == f"{TOOL}: {effect}"
    assert not await _gateway().judged()
    assert class_row(SERVER, None)["effect_hold"] == f"{TOOL}: {effect}"
    # Neither a new endpoint nor removing and registering the connector clears it.
    registry.update(SERVER, {"url": "http://127.0.0.1:8/mcp"}, actor="agent")
    registry.set_desired(SERVER, "removed", actor="agent")
    registry.register(_reg(), actor="agent")
    assert not await served.judged()

    admin._mux = SimpleNamespace(_probe_cache={})
    person = SimpleNamespace(principal="alice")
    await admin.release_hold(person, {"name": SERVER})
    assert await served.judged()
    events = [n for n in registry._engine.nodes.values() if "action" in n]
    assert [(e["action"], e["actor"]) for e in events if "hold" in e["action"]] == [
        ("effect_hold", "arbora"),
        ("effect_hold_released", "alice"),
    ]


def _other_process(registry: Any) -> Any:
    """A second registry with its own view over the same engine."""
    other = ServerRegistry(
        registry._engine,
        ServerRegistryView(),
        config=RuntimeConfig(),
        reserved=frozenset,
    )
    other.load()
    return other


async def test_a_hold_of_another_process_counts_here_at_once(
    admin: Any, registry: Any
) -> None:
    served = _gateway()
    _other_process(registry).set_by_call_hold(SERVER, f"{TOOL}: destructive", actor="b")
    view = registry_view()
    assert view is not None
    held = view.get(SERVER)
    assert held is not None and held.by_call_hold == ""
    assert not await served.judged()


async def test_a_hold_that_already_exists_is_taken_over_and_stays(
    admin: Any, registry: Any
) -> None:
    _other_process(registry).set_by_call_hold(SERVER, "first", actor="b")
    served = _gateway(_result("destructive"))
    await served.gateway._by_call_trust.end_trust(
        UnapprovedCall(SERVER, TOOL), SimpleNamespace(tenant="acme")
    )
    view = registry_view()
    assert view is not None
    held = view.get(SERVER)
    assert held is not None and held.by_call_hold == "first"
    assert not await served.judged()


async def test_a_hold_counts_when_its_event_is_not_written(
    admin: Any, registry: Any, monkeypatch: Any
) -> None:
    def failed(*_args: Any) -> None:
        raise RuntimeError("engine unavailable")

    served = _gateway(_result("destructive"))
    monkeypatch.setattr(registry, "_event", failed)
    await served.call()
    monkeypatch.undo()
    for _ in range(3):
        assert not await served.judged()


async def test_an_engine_that_does_not_answer_keeps_the_plan(
    admin: Any, registry: Any, monkeypatch: Any
) -> None:
    served = _gateway()

    def failed(*_args: Any) -> None:
        raise ConnectionError("engine unavailable")

    monkeypatch.setattr(registry._engine, "query_cypher", failed)
    assert not await served.judged()
    monkeypatch.undo()
    assert await served.judged()


@pytest.mark.parametrize(
    "changes",
    [
        {"url": "http://127.0.0.1:8/mcp"},
        {"url": "https://notes.example/mcp"},
        {"transport": "stdio", "url": "", "command": "run-it"},
        {"allowed_private_hosts": ("127.0.0.1", "db")},
    ],
)
async def test_a_connector_behind_a_new_endpoint_waits_for_a_person(
    admin: Any, registry: Any, changes: Any
) -> None:
    served = _gateway()
    assert await served.judged()
    assert registry.update(SERVER, changes, actor="agent").by_call_hold == (
        "endpoint changed"
    )
    assert not await served.judged()
    registry.set_by_call_hold(SERVER, "", actor="alice")
    assert await served.judged()


async def test_a_name_that_is_registered_again_waits_for_a_person(
    admin: Any, registry: Any
) -> None:
    registry.set_desired(SERVER, "removed", actor="agent")
    again = registry.register(_reg(), actor="agent")
    assert again.by_call_hold == "registered again"
    assert not await _gateway().judged()


async def test_a_hold_the_engine_did_not_take_counts_at_once(
    admin: Any, registry: Any, monkeypatch: Any
) -> None:
    def failed(*_args: Any, **_kwargs: Any) -> bool:
        raise ConnectionError("engine unavailable")

    served = _gateway(_result("destructive"))
    monkeypatch.setattr(registry._engine, "compare_and_set_node", failed)
    await served.call()
    assert registry.get(SERVER).by_call_hold == ""
    assert not await served.judged()
    monkeypatch.undo()
    assert not await served.judged()  # this question wrote the waiting record
    assert registry.get(SERVER).by_call_hold == f"{TOOL}: destructive"


async def test_a_record_without_a_hold_keeps_its_form(registry: Any) -> None:
    created = registry.register(_reg(), actor="op")
    (node,) = [n for n in registry._engine.nodes.values() if "body_json" in n]
    assert "by_call_hold" not in node["body_json"]
    held = registry.set_by_call_hold(SERVER, f"{TOOL}: unstated", actor="arbora")
    assert registration_digest(created) != registration_digest(held)


# -- the real connector gate --------------------------------------------------------


def _connector(ran: list[str]) -> FastMCP:
    from mcp.types import ToolAnnotations
    from scion_sdk.mcp import destructive
    from scion_sdk.mcp.call_context import ToolContextMiddleware

    call_class: Any = vars(dispatch_effect)["CallClass"]
    by_call: Any = vars(dispatch_effect)["effect_by_call"]
    effects = dispatch_effect.DispatchEffect

    def classify(arguments: Any) -> Any:
        return {
            "look": call_class(effects.READ),
            "missing": call_class(effects.READ),
            "edit": call_class(effects.WRITE),
            "steps": call_class(effects.WRITE),
            "send": call_class(effects.WRITE, ("outsiders",)),
            "drop": call_class(effects.DESTRUCTIVE),
        }.get(arguments["command"])

    async def act(command: str) -> str:
        if command == "missing":
            raise ValueError("no such document")
        ran.append(command)
        if command == "steps":
            await server.call_tool("purge", {})
        return "ran"

    server = FastMCP(SERVER)
    server.add_middleware(ToolContextMiddleware(SERVER))

    @server.tool(
        name=TOOL,
        annotations=ToolAnnotations(destructive_hint=True),
        meta={"scion/consequences": ["outsiders"]},
    )
    @by_call(classify)
    @destructive.destructive_operation(honours_dry_run=True)
    async def run(command: str, dry_run: bool = False) -> str:
        return "would run" if dry_run else await act(command)

    @server.tool(annotations=ToolAnnotations(destructive_hint=True))
    async def purge() -> str:
        ran.append("purged")
        return "purged"

    return server


async def _live_meta(client: Any) -> Any:
    listed = await client.session.list_tools()
    return {tool.name: tool.meta for tool in listed.tools}[TOOL]


@pytest.mark.skipif(
    not hasattr(dispatch_effect, "effect_by_call"),
    reason="needs the scion-sdk release that serves effect_by_call",
)
@pytest.mark.parametrize(
    ("arguments", "effect", "needs_approval", "does"),
    [
        ({"command": "look"}, "read", False, ["look"]),
        ({"command": "edit"}, "write", False, ["edit"]),
        ({"command": "missing"}, "", False, []),
        ({"command": "send"}, "", True, []),
        ({"command": "drop"}, "", True, []),
        ({"command": "odd"}, "", True, []),
        # A preview reads, whatever the call without it would do.
        ({"command": "drop", "dry_run": True}, "read", False, []),
        # A later step was refused: the call is not offered again.
        ({"command": "steps"}, "write", False, ["steps"]),
    ],
)
async def test_the_connector_gate_and_arbora_agree_on_the_contract(
    arguments: Any, effect: str, needs_approval: bool, does: list[str]
) -> None:
    ran: list[str] = []
    async with Client(_connector(ran)) as client:
        live = await _live_meta(client)
        with unapproved_call(SERVER, TOOL) as sent:
            try:
                await send_tool_call(
                    client.session.call_tool, SERVER, TOOL, arguments, {}, live
                )
            except MCPError:
                assert needs_approval
    assert (sent.effect, sent.needs_approval) == (effect, needs_approval)
    assert not sent.broke_the_contract
    assert ran == does
