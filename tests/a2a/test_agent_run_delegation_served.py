"""A first run records one ``agent_run`` delegation through the real path (ARBORA-A2A-R001.2.2).

The released engine's delegation record carries ``kind``, ``run_id`` and ``operations``;
admission records the one ``agent_run`` delegation the engine expects before the run
starts.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.run_delegation import (
    EngineRunDelegations,
    owner_ref_of,
    run_delegation_id,
)
from arbora.a2a.run_lifecycle import _RUN_LEASE_SECONDS
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.actor_context import ActorType
from arbora.security.session import use_session
from tests.a2a._agent_run_delegation import (
    DelegationStore,
    LinkedPrincipals,
    ReclaimWorkItems,
)
from tests.a2a.test_operation_bridge import session
from tests.test_agents_run_end_to_end import FakeEngine

TASK = "a2a-" + "c" * 64
#: The tools of the checked agent whose run is delegated.
RUN = ("find", "act")


@pytest.mark.spec("ARBORA-FLEET-R133")
@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_a_first_run_records_one_agent_run_delegation() -> None:
    store = DelegationStore()
    engine = FakeEngine()
    engine.work_items = ReclaimWorkItems(store)
    now = 1_000.0
    authority = WorkItemA2AAuthority(
        lambda: engine,
        origins=RunOriginRegistry(),
        delegations=EngineRunDelegations(
            store.send, clock=lambda: now, lease_s=_RUN_LEASE_SECONDS
        ),
        principals=LinkedPrincipals(),
        config=RuntimeConfig(),
    )

    async def admit() -> dict[str, object]:
        who = session(frozenset({"kg:read", "kg:write"}))
        with use_session(who):
            return await authority._with_delegation(
                {"a": 1}, engine, session=who, task_id=TASK, tools=RUN
            )

    metadata = asyncio.run(admit())
    delegation_id = run_delegation_id(TASK)
    assert metadata == {
        "a": 1,
        "delegation_id": delegation_id,
        "a2a_principal_ref": owner_ref_of("tenant:one", "person:one"),
    }
    [sent] = store.sent
    assert sent["family"] == "delegation" and sent["op"] == "record"
    assert sent["request"]["work_item_id"] == delegation_id
    record = sent["request"]["record"]
    assert record["kind"] == "agent_run" and record["run_id"] == TASK
    assert record["operations"] == ["kg:read", "kg:write"] and record["tool"] == ""
    assert record["tenant"] == "tenant:one" and record["principal"] == "person:one"
    assert record["expires_at"] == int(now * 1000) + int(_RUN_LEASE_SECONDS * 3000)


class _Refusal(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
@pytest.mark.parametrize(
    "code",
    [
        "IDENTITY_NOT_AUTHORIZED",
        "IDENTITY_NOT_INITIALIZED",
        "IDENTITY_INVALID",
        "ACCESS_DENIED",
        "IDENTITY_DELEGATION_EXCEEDS_GRANTS",
        "IDENTITY_DELEGATION_NOT_SELF",
        "IDENTITY_DELEGATION_TENANT_MISMATCH",
        "IDENTITY_DELEGATION_TOO_LONG",
    ],
)
def test_an_engine_refusal_to_record_is_a_coded_refusal_not_a_server_error(
    code: str,
) -> None:
    from arbora.a2a.application import _application_error
    from arbora.core.a2a_errors import A2ADelegationUnavailable

    async def send(_op: object) -> object:
        raise _Refusal(code)

    recorder = EngineRunDelegations(
        send, clock=lambda: 1_000.0, lease_s=_RUN_LEASE_SECONDS
    )
    with pytest.raises(A2ADelegationUnavailable) as raised:
        asyncio.run(
            recorder.record(
                tenant="t",
                principal="p",
                task_id=TASK,
                run_id=TASK,
                operations=("agent:helper",),
            )
        )
    assert raised.value.reason == code
    response = _application_error("1", raised.value)
    assert response.status_code == 403
    assert b"DELEGATION_UNAVAILABLE" in response.body
    assert code.encode() in response.body


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_any_other_failure_to_record_still_raises() -> None:
    async def send(_op: object) -> object:
        raise RuntimeError("engine down")

    recorder = EngineRunDelegations(
        send, clock=lambda: 1_000.0, lease_s=_RUN_LEASE_SECONDS
    )
    with pytest.raises(RuntimeError):
        asyncio.run(
            recorder.record(
                tenant="t",
                principal="p",
                task_id=TASK,
                run_id=TASK,
                operations=("agent:helper",),
            )
        )


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_a_declared_tool_outside_the_delegated_scopes_is_not_offered() -> None:
    """A run's tools are the agent's tools whose required scopes the delegation holds."""
    from arbora.a2a.run_lifecycle import _delegated_tools

    assert _delegated_tools(RUN, None) == RUN
    assert _delegated_tools(RUN, ("kg:read", "mcp:discover")) == ("find",)
    assert _delegated_tools(RUN, ("mcp:delegate", "mcp:discover")) == (
        "find",
        "act",
    )
    assert _delegated_tools(RUN, ("kg:read",)) == ()
    # A tool with no declared requirement is never offered, and nothing is invented.
    assert _delegated_tools(("unlisted",), ("mcp:delegate", "mcp:discover")) == ()


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_the_delegation_names_the_engine_principal_never_the_subject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Admission delegates under the id the broker answers and records it on the item."""

    class _Principals:
        async def resolve(self, session: object) -> str:
            return "usr:engine-1"

    recorded: list[dict[str, object]] = []

    class _Recorder:
        async def record(self, **fields: object) -> str:
            recorded.append(fields)
            return "a2a-run:t1"

    authority = WorkItemA2AAuthority(
        lambda: None,
        origins=RunOriginRegistry(),
        delegations=_Recorder(),
        principals=_Principals(),
        config=RuntimeConfig(),
    )
    session = SimpleNamespace(
        tenant="acme",
        scopes={"kg:read", "kg:write"},
        require_scope=lambda _scope: None,
        actor=SimpleNamespace(
            actor_id="subject-from-the-idp", actor_type=ActorType.HUMAN
        ),
        engine_verified_context=lambda: {
            "principal": "subject-from-the-idp",
            "agent_id": "subject-from-the-idp",
            "tenant": "acme",
            "audience": "a",
            "roles": ["r"],
            "scopes": ["kg:read"],
            "policy_version": "p",
            "delegation": [],
        },
    )
    from arbora import work_items

    monkeypatch.setattr(work_items, "get_work_item", lambda *_a, **_k: None)
    metadata = await authority._with_delegation(
        {}, object(), session=session, task_id=TASK, tools=RUN
    )

    assert recorded[0]["principal"] == "usr:engine-1"
    acting = recorded[0]["acting_as"]
    assert isinstance(acting, dict)
    assert acting["principal"] == "usr:engine-1" == acting["agent_id"]
    assert acting["scopes"] == ["identity:self"] and acting["delegation"] == []
    assert metadata["a2a_principal_ref"] == owner_ref_of("acme", "usr:engine-1")


def _admit(role: set[str], token: set[str]) -> list[tuple[str, ...]]:
    """Admit one run for a user of engine role ``role``; the scope sets the engine saw."""
    asked: list[tuple[str, ...]] = []

    async def engine(op: Any) -> object:
        asked.append(tuple(op["request"]["record"]["operations"]))
        if not set(asked[-1]) <= role:
            raise _Refusal("IDENTITY_DELEGATION_EXCEEDS_GRANTS")
        return {"changed": True}

    authority = WorkItemA2AAuthority(
        lambda: None,
        origins=RunOriginRegistry(),
        delegations=EngineRunDelegations(
            engine, clock=lambda: 1_000.0, lease_s=_RUN_LEASE_SECONDS
        ),
        principals=LinkedPrincipals(),
        config=RuntimeConfig(),
    )
    who = session(frozenset(token))
    with use_session(who):
        asyncio.run(
            authority._with_delegation(
                {}, FakeEngine(), session=who, task_id=TASK, tools=RUN
            )
        )
    return asked


NEEDED = {"kg:read", "kg:write"}
OWN = {"kg:read", "work:write", "work:submit"}
TOOLS = {"mcp:discover", "mcp:delegate"}


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
@pytest.mark.parametrize(
    ("role", "token", "delegated"),
    [
        # A scope of the token that the run does not need is neither asked nor refused.
        (NEEDED | TOOLS, NEEDED | TOOLS | {"security:admin"}, NEEDED | TOOLS),
        # The engine role bounds the tools, and the token does.
        (NEEDED | {"mcp:discover"}, NEEDED | TOOLS, NEEDED | {"mcp:discover"}),
        (NEEDED | TOOLS, NEEDED | {"mcp:delegate"}, NEEDED | {"mcp:delegate"}),
        (NEEDED, NEEDED | TOOLS, NEEDED),
        # An administrator's token covers the coarse graph scopes.
        (NEEDED, {"kg:admin"}, NEEDED),
        # Somebody who may not change shared data gives the run no such right.
        (OWN | TOOLS, OWN | TOOLS, OWN | TOOLS),
    ],
)
def test_a_run_delegates_what_it_needs_within_both_the_token_and_the_role(
    role: set[str], token: set[str], delegated: set[str]
) -> None:
    assert set(_admit(role, token)[-1]) == delegated


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
@pytest.mark.parametrize(
    ("role", "token", "named"),
    [
        (NEEDED, {"kg:read"}, ["work:submit", "work:write"]),
        # The engine does not say which scope its role lacks: the needed ones are named.
        ({"kg:read"} | TOOLS, NEEDED | TOOLS, ["kg:read", "kg:write"]),
    ],
)
def test_a_missing_needed_scope_refuses_and_is_named(
    role: set[str], token: set[str], named: list[str]
) -> None:
    from arbora.a2a.application import _application_error
    from arbora.core.a2a_errors import A2ADelegationUnavailable

    with pytest.raises(A2ADelegationUnavailable) as refused:
        _admit(role, token)

    response = _application_error("1", refused.value)
    assert response is not None and response.status_code == 403
    assert json.loads(bytes(response.body))["error"]["data"] == {
        "reason": "IDENTITY_DELEGATION_EXCEEDS_GRANTS",
        "required_scopes": named,
    }


def _unconfigured_authority(store: DelegationStore) -> WorkItemA2AAuthority:
    return WorkItemA2AAuthority(
        lambda: None,
        origins=RunOriginRegistry(),
        delegations=EngineRunDelegations(
            store.send, clock=lambda: 1_000.0, lease_s=_RUN_LEASE_SECONDS
        ),
        config=RuntimeConfig(),
    )


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
def test_no_idp_refuses_a_run_and_never_delegates_as_the_subject() -> None:
    """With no IdP configured the verified subject maps to no engine principal."""
    from arbora.core.a2a_errors import A2ADelegationUnavailable

    store = DelegationStore()
    authority = _unconfigured_authority(store)
    who = session(frozenset({"kg:read"}))

    with pytest.raises(A2ADelegationUnavailable) as refused:
        asyncio.run(
            authority._with_delegation(
                {}, FakeEngine(), session=who, task_id=TASK, tools=RUN
            )
        )

    assert refused.value.reason == "PRINCIPAL_UNKNOWN"
    assert store.sent == []


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
def test_the_no_auth_sandbox_skips_delegation_entirely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = DelegationStore()
    authority = _unconfigured_authority(store)
    who = session(frozenset({"kg:read"}))
    monkeypatch.setattr("arbora.security.anonymous.admitted_actor", lambda _a: True)

    metadata = asyncio.run(
        authority._with_delegation(
            {"a": 1},
            FakeEngine(),
            session=who,
            task_id=TASK,
            tools=RUN,
        )
    )

    assert metadata == {"a": 1}
    assert store.sent == []


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
def test_the_no_auth_sandbox_skips_delegation_even_with_an_idp_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = DelegationStore()
    authority = _unconfigured_authority(store)
    authority.principals = LinkedPrincipals()
    who = session(frozenset({"kg:read"}))
    monkeypatch.setattr("arbora.security.anonymous.admitted_actor", lambda _a: True)

    metadata = asyncio.run(
        authority._with_delegation(
            {},
            FakeEngine(),
            session=who,
            task_id=TASK,
            tools=RUN,
        )
    )

    assert metadata == {} and store.sent == []


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_the_served_client_sends_a_brokered_login_under_the_broker_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The host's routed client is no transport: the claims reach the pooled one."""
    from contextlib import contextmanager

    import medulla.generated.security as security

    from arbora.a2a import run_delegation
    from arbora.mcp_server.served_engine import SessionRoutedClient

    claims: dict[str, object] = {
        "principal": "svc:broker",
        "tenant": "t",
        "audience": "a",
        "agent_id": "svc:broker",
        "roles": (),
        "scopes": ("identity:authenticate",),
        "policy_version": "p",
        "delegation": (),
    }
    bound: list[dict[str, object]] = []
    sent: list[object] = []

    class _Transport:
        @contextmanager
        def use_verified_context(self, context: dict[str, object]):
            bound.append(context)
            yield self
            bound.pop()

        async def _send(self, method: str, *_: object, **__: object) -> object:
            sent.append((method, bound[-1]["principal"], bound[-1]["scopes"]))
            return SimpleNamespace(payload={"value": "ok"})

    class _Pool:
        async def connected_client(self, context: object, graph: str) -> object:
            return _Transport()

    async def broker() -> dict[str, object]:
        return claims

    async def send_identity(client: Any, body: object, graph: str) -> object:
        return await client._send("Identity", body, graph)

    monkeypatch.setattr(security, "send_identity", send_identity)
    monkeypatch.setattr(security, "decode_identity", lambda answer: answer.payload)
    routed = SessionRoutedClient(_Pool(), "g")
    monkeypatch.setattr(run_delegation, "_client_and_graph", lambda _p: (routed, "g"))

    login = run_delegation.engine_broker_sender(lambda: object(), broker)
    assert await login({"op": "external_login"}) == "ok"
    token = run_delegation.ACTING_USER.set(
        {**claims, "principal": "u", "agent_id": "u"}
    )
    try:
        await run_delegation.engine_identity_sender(lambda: object())({"op": "record"})
    finally:
        run_delegation.ACTING_USER.reset(token)

    scopes = ["identity:authenticate"]
    assert sent == [("Identity", "svc:broker", scopes), ("Identity", "u", scopes)]


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_the_record_is_sent_as_the_engine_user_and_never_as_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delegator of a recorded delegation is the engine user's own session."""
    from contextlib import contextmanager

    from arbora.a2a import run_delegation

    seen: list[object] = []

    class _Client:
        @contextmanager
        def use_verified_context(self, context: dict[str, object]):
            seen.append(("bound", context["principal"]))
            yield self
            seen.append(("released", context["principal"]))

    async def fake_send(client: object, body: object, graph: str) -> object:
        seen.append(("sent", None))
        return object()

    import medulla.generated.security as security

    monkeypatch.setattr(security, "send_identity", fake_send)
    monkeypatch.setattr(security, "decode_identity", lambda answer: {"ok": True})
    monkeypatch.setattr(
        run_delegation, "_client_and_graph", lambda _p: (_Client(), "g")
    )
    sender = run_delegation.engine_identity_sender(lambda: object())
    delegations = run_delegation.EngineRunDelegations(
        sender, clock=lambda: 1.0, lease_s=1.0
    )
    await delegations.record(
        tenant="t",
        principal="usr:u",
        task_id=TASK,
        run_id=TASK,
        operations=("kg:read",),
        acting_as={"principal": "usr:u"},
    )
    await delegations.record(
        tenant="t",
        principal="usr:u",
        task_id=TASK,
        run_id=TASK,
        operations=("kg:read",),
    )
    assert seen[:3] == [("bound", "usr:u"), ("sent", None), ("released", "usr:u")]
    assert seen[3:] == [("sent", None)]


class _Engine:
    """The engine's delegation rules that a second try of one admission meets."""

    def __init__(self, record: dict[str, Any], standing: str = "active") -> None:
        self.state = {"record": record, "standing": standing}
        self.reads: list[str] = []

    async def send(self, _op: object) -> object:
        raise _Refusal("IDENTITY_COLLISION")

    async def read(self, delegation_id: str) -> dict[str, Any]:
        self.reads.append(delegation_id)
        return self.state


RECORDED = {
    "tenant": "tenant:one",
    "principal": "person:one",
    "run_id": TASK,
    "kind": "agent_run",
    "operations": ["kg:read", "kg:write"],
    "revoked_at": None,
}


def _second_try(engine: _Engine, token: set[str]) -> dict[str, object]:
    authority = WorkItemA2AAuthority(
        lambda: None,
        origins=RunOriginRegistry(),
        delegations=EngineRunDelegations(
            engine.send,
            clock=lambda: 1_000.0,
            lease_s=_RUN_LEASE_SECONDS,
            read=engine.read,
        ),
        principals=LinkedPrincipals(),
        config=RuntimeConfig(),
    )
    who = session(frozenset(token))
    with use_session(who):
        return asyncio.run(
            authority._with_delegation(
                {}, FakeEngine(), session=who, task_id=TASK, tools=RUN
            )
        )


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
@pytest.mark.parametrize("token", [NEEDED, {"kg:admin"}])
def test_a_second_try_runs_under_the_delegation_of_the_first(token: set[str]) -> None:
    engine = _Engine(RECORDED)
    assert _second_try(engine, token)["delegation_id"] == run_delegation_id(TASK)
    assert engine.reads == [run_delegation_id(TASK)]


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_a_second_try_reads_the_record_as_the_process_of_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """From the admission to the transport: the host's own session reads the record."""
    from contextlib import contextmanager

    import medulla.generated.security as security

    from arbora.a2a import run_delegation
    from arbora.identity.broker_credential import IdentityBroker
    from arbora.mcp_server.served_engine import SessionRoutedClient
    from arbora.security.key_cache import JwksCache

    bound: list[str] = []
    reads: list[tuple[str, str]] = []

    class _Transport:
        @contextmanager
        def use_verified_context(self, context: dict[str, Any]):
            bound.append(context["principal"])
            yield self
            bound.pop()

        async def _send(self, _method: str, body: Any, *_: Any, **__: Any) -> object:
            reads.append((bound[-1], body["work_item_id"]))
            return {"record": RECORDED, "standing": "active"}

    class _Pool:
        async def connected_client(self, context: object, graph: str) -> object:
            return _Transport()

    async def send_read(client: Any, body: dict[str, str], graph: str) -> object:
        return await client._send("GetDelegationRecord", body, graph)

    monkeypatch.setattr(security, "send_get_delegation_record", send_read)
    monkeypatch.setattr(security, "decode_get_delegation_record", lambda answer: answer)
    routed = SessionRoutedClient(_Pool(), "g")
    monkeypatch.setattr(run_delegation, "_client_and_graph", lambda _p: (routed, "g"))
    process = session(frozenset({"identity:delegate"}))
    host = replace(process, actor=replace(process.actor, actor_id="svc:host"))

    async def unused() -> str:
        raise AssertionError("the read needs no sign-in token")

    unused_token: Any = unused
    broker = IdentityBroker(
        unused_token,
        audience="arbora",
        keys=JwksCache(RuntimeConfig()),
        session=lambda: host,
    )
    engine: Any = _Engine(RECORDED)
    engine.read = run_delegation.engine_process_reader(lambda: object(), broker)
    answer = _second_try(engine, NEEDED)
    assert answer["delegation_id"] == run_delegation_id(TASK)
    assert reads == [("svc:host", run_delegation_id(TASK))]


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
@pytest.mark.parametrize(
    ("change", "standing"),
    [
        ({"principal": "person:two"}, "active"),
        ({"tenant": "tenant:two"}, "active"),
        ({"run_id": "a2a-" + "d" * 64}, "active"),
        ({"kind": "tool_task"}, "active"),
        ({"revoked_at": 1}, "revoked"),
        ({}, "expired"),
        # The first token held more than the present one.
        ({"operations": ["kg:read", "kg:write", "mcp:delegate"]}, "active"),
        ({"operations": []}, "active"),
    ],
)
def test_a_delegation_that_does_not_fit_the_second_try_is_refused(
    change: dict[str, Any], standing: str
) -> None:
    from arbora.core.a2a_errors import A2ADelegationUnavailable

    with pytest.raises(A2ADelegationUnavailable) as refused:
        _second_try(_Engine({**RECORDED, **change}, standing), NEEDED)
    assert refused.value.reason == "IDENTITY_COLLISION"


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_a_delegation_that_can_not_be_read_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.core.a2a_errors import A2ADelegationUnavailable

    engine = _Engine(RECORDED)

    async def unreadable(_delegation_id: str) -> dict[str, Any]:
        raise _Refusal("ACCESS_DENIED")

    monkeypatch.setattr(engine, "read", unreadable)
    with pytest.raises(A2ADelegationUnavailable):
        _second_try(engine, NEEDED)


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_a_native_item_is_found_by_its_run_and_not_recorded_again() -> None:
    """The engine names a native item itself, so arbora can not guess its id."""
    asked: list[dict[str, Any]] = []

    class _Items:
        def list(self, **request: Any) -> dict[str, Any]:
            asked.append(request)
            return {"items": [{"work_item_id": "work-item:" + "e" * 64}]}

    async def never(_op: object) -> object:
        raise AssertionError("a found item records nothing")

    authority = WorkItemA2AAuthority(
        lambda: None,
        origins=RunOriginRegistry(),
        delegations=EngineRunDelegations(
            never, clock=lambda: 1_000.0, lease_s=_RUN_LEASE_SECONDS
        ),
        principals=LinkedPrincipals(),
        task_plan_config=object(),
        config=RuntimeConfig(),
    )
    who = session(frozenset(NEEDED))
    with use_session(who):
        asyncio.run(
            authority._with_delegation(
                {},
                SimpleNamespace(work_items=_Items()),
                session=who,
                task_id=TASK,
                tools=RUN,
            )
        )
    assert asked[0]["metadata_match"]["a2a_run_id"] == TASK
    assert asked[0]["tenant"] == "tenant:one"


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_the_tools_add_at_most_three_scopes() -> None:
    """Admission asks the engine for each subset, so one more scope doubles the calls."""
    from arbora.core.agent_names import TOOL_REQUIRED_SCOPES

    assert len(frozenset().union(*TOOL_REQUIRED_SCOPES.values())) <= 3


@pytest.mark.spec("ARBORA-A2A-R001.2.2")
def test_the_log_of_a_refused_message_never_carries_its_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from pydantic import ValidationError

    from arbora.a2a.application import _application_error
    from arbora.api.domain.a2a.models import A2AMessage

    private = "a-private-word"
    message = {"role": private, "parts": private, private: private}
    with pytest.raises(ValidationError) as invalid:
        A2AMessage.model_validate(message)
    for error in (invalid.value, ValueError(private), TypeError(private)):
        assert _application_error("1", error).status_code == 400
    assert "ValidationError" in caplog.text and "role" in caplog.text
    assert private not in caplog.text
