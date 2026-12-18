"""A first run records one ``agent_run`` delegation through the real path (ARBORA-A2A-R001.2.2).

The released engine's delegation record carries ``kind``, ``run_id`` and ``operations``;
admission records the one ``agent_run`` delegation the engine expects before the run
starts.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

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
from arbora.security.session import use_session
from tests.a2a._agent_run_delegation import (
    DelegationStore,
    LinkedPrincipals,
    ReclaimWorkItems,
)
from tests.a2a.test_operation_bridge import session
from tests.test_agents_run_end_to_end import FakeEngine

TASK = "a2a-" + "c" * 64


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
                {"a": 1}, engine, session=who, task_id=TASK, agent_name="helper"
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
    from arbora.core.agent_names import FLEET_TOOLS

    assert _delegated_tools(FLEET_TOOLS, None) == FLEET_TOOLS
    assert _delegated_tools(FLEET_TOOLS, ("kg:read", "mcp:discover")) == ("find",)
    assert _delegated_tools(FLEET_TOOLS, ("mcp:delegate", "mcp:discover")) == (
        "find",
        "act",
    )
    assert _delegated_tools(FLEET_TOOLS, ("kg:read",)) == ()
    # A tool with no declared requirement is never offered, and nothing is invented.
    assert _delegated_tools(("unlisted",), ("mcp:delegate", "mcp:discover")) == ()
    assert _delegated_tools(None, ("mcp:delegate",)) == ()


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
        scopes={"kg:read"},
        actor=SimpleNamespace(actor_id="subject-from-the-idp"),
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
        {}, object(), session=session, task_id=TASK, agent_name="arbora"
    )

    assert recorded[0]["principal"] == "usr:engine-1"
    acting = recorded[0]["acting_as"]
    assert isinstance(acting, dict)
    assert acting["principal"] == "usr:engine-1" == acting["agent_id"]
    assert acting["scopes"] == ["identity:self"] and acting["delegation"] == []
    assert metadata["a2a_principal_ref"] == owner_ref_of("acme", "usr:engine-1")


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
                {}, FakeEngine(), session=who, task_id=TASK, agent_name="helper"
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
            agent_name="helper",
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
            agent_name="helper",
        )
    )

    assert metadata == {} and store.sent == []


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
