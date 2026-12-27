"""The approval check against a real engine: its directory, its records, its decider."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import msgpack
import pytest

from arbora.access.approval_decision import ApprovalRefusal, Gate, Way
from arbora.access.bypass import Allowance
from arbora.access.bypass_approvals import BypassApprovals
from arbora.access.bypass_switch import BypassSwitch
from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.open_calls import OpenCalls
from arbora.api.invoke.plan import EgPlanStore, PlanBinding
from arbora.api.ops.approval_ports import (
    ExpectedGrants,
    ProcessDecisionRecords,
    ProcessKeyValues,
    ProcessSwitches,
    compose_approval_authority,
)
from arbora.identity.engine_admin import EngineIdentityAdmin
from arbora.security.actor_context import SessionUse
from arbora.semantic_provisioning import ensure_tenant_graph
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import (
    AUDIENCE,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    IDP_ID,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-OPS-R918.15"),
]

OWNER = "owner-subject"
AGENT = "agent:ordinary"
GATE = Gate(frozenset({"operator"}))


class Runtime:
    """Engine clients by principal and exact scopes, as the served runtime opens them."""

    def __init__(self, stack: dict[str, Any]) -> None:
        self._stack = stack

    @staticmethod
    def claims(who: str, scopes: Any, roles: Any = ()) -> dict[str, Any]:
        return {
            "principal": who,
            "agent_id": who,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "policy_version": POLICY_VERSION,
            "roles": list(roles),
            "scopes": sorted(scopes),
            "delegation": [],
        }

    @contextlib.asynccontextmanager
    async def as_principal(
        self, who: str, *scopes: str, roles: tuple[str, ...] = ()
    ) -> AsyncIterator[Any]:
        from medulla import MedullaClient

        client = await MedullaClient.connect(
            socket_path=self._stack["socket_path"],
            auth_secret=self._stack["secret"],
            graph_name=TENANT_GRAPH,
            verified_context=self.claims(who, scopes, roles),
        )
        try:
            yield client
        finally:
            await client.close()

    @contextlib.asynccontextmanager
    async def as_service(
        self, tenant: str, *, required_scopes: frozenset[str]
    ) -> AsyncIterator[Any]:
        assert tenant == TENANT
        async with self.as_principal(PROCESS_SUBJECT, *required_scopes) as client:
            yield client

    async def service_claims(self, _tenant: str, scopes: frozenset[str]) -> Any:
        return self.claims(PROCESS_SUBJECT, scopes)


async def _prepare(runtime: Runtime, signer_key: str) -> None:
    """The graph, and read and write access to it for two ordinary principals."""
    async with runtime.as_principal(PROCESS_SUBJECT, "kg:admin", "kg:write") as client:
        await ensure_tenant_graph(client, TENANT_GRAPH)
        for access in ("Read", "Write"):
            await client.rbac.add_grant(
                f"tenant:{TENANT}", {"Graph": TENANT_GRAPH}, access
            )
    async with runtime.as_principal(PROCESS_SUBJECT, "security:admin") as client:
        for who in (OWNER, AGENT):
            await client.consensus.register_identity(
                who,
                "Agent",
                [],
                [f"tenant:{TENANT}"],
                signer_id=PROCESS_SUBJECT,
                signer_key=signer_key,
            )


async def _make_an_approver(runtime: Runtime, subject: str = OWNER) -> None:
    admin = EngineIdentityAdmin(graph=TENANT_GRAPH)
    claims = runtime.claims(PROCESS_SUBJECT, ["identity:admin"])

    async with runtime.as_principal(PROCESS_SUBJECT, "identity:admin") as client:

        async def send(family: str, op: str, request: dict[str, Any]) -> None:
            await admin.identity(client, claims, family, op, request, expect="done")

        roles = {
            "operator": [],
            "action-approvers": ["approvals:decide", "approvals:read"],
        }
        for role, scopes in roles.items():
            request = {"role_id": role, "name": role, "graph_grants": []}
            await send("access", "upsert_role", {**request, "scopes": scopes})
        group = {"group_id": "action-approvers", "name": "action-approvers"}
        await send("access", "upsert_group", {**group, "roles": sorted(roles)})
        person = {"principal_id": "usr:bootstrap"}
        await send("idp", "link", {**person, "idp_id": IDP_ID, "subject": subject})
        member = {**person, "group_id": "action-approvers", "change": "add"}
        await send("access", "change_membership", member)


#: What the directory lets each of the entered people do. A right to approve comes only
#: from the group of the approvers.
COLLEAGUE = (
    "kg:read", "kg:write", "kv:write", "mcp:delegate", "mcp:discover",
    "registry:read", "work:write",
)  # fmt: skip


async def enter_people(
    runtime: Runtime, *subjects: str, rights: Iterable[str] = COLLEAGUE
) -> None:
    """One directory entry for each subject, all of them operators who may approve."""
    admin = EngineIdentityAdmin(graph=TENANT_GRAPH)
    claims = runtime.claims(PROCESS_SUBJECT, ["identity:admin"])
    await _make_an_approver(runtime, "nobody-signs-in-as-this")
    async with runtime.as_principal(PROCESS_SUBJECT, "identity:admin") as client:

        async def send(
            family: str, op: str, request: dict[str, Any], expect: str = "done"
        ) -> None:
            await admin.identity(client, claims, family, op, request, expect=expect)

        # A token narrows what the directory gives a person, and never adds to it.
        role = {"role_id": "colleague", "name": "colleague", "graph_grants": []}
        await send("access", "upsert_role", {**role, "scopes": list(rights)})
        for number, subject in enumerate(subjects):
            person = {"principal_id": f"usr:person-{number}"}
            entry = {**person, "username": f"person-{number}", "kind": "human"}
            await send("user", "create", entry, "principal")
            await send("idp", "link", {**person, "idp_id": IDP_ID, "subject": subject})
            member = {**person, "group_id": "action-approvers", "change": "add"}
            await send("access", "change_membership", member)
            given = {**person, "role_id": "colleague", "change": "add"}
            await send("access", "change_user_role", given)


async def restore_operators(runtime: Runtime) -> None:
    """Give the role of an operator back what the booted stack gave it."""
    from arbora.identity.installation import ROLE_GRANTS
    from tests.test_real_boot import _rights_of_an_operator

    admin = EngineIdentityAdmin(graph=TENANT_GRAPH)
    claims = runtime.claims(PROCESS_SUBJECT, ["identity:admin"])
    grants = [dict(grant) for grant in ROLE_GRANTS["administrator"]]
    role = {"role_id": "operator", "name": "operator", "graph_grants": grants}
    request = {**role, "scopes": _rights_of_an_operator()}
    async with runtime.as_principal(PROCESS_SUBJECT, "identity:admin") as client:
        await admin.identity(
            client, claims, "access", "upsert_role", request, expect="done"
        )


async def _item(runtime: Runtime) -> tuple[str, dict[str, Any]]:
    now = int(time.time() * 1000)
    lease_id = f"action_approval:{uuid.uuid4().hex}"
    grant = {"op_id": "host.remove", "proposer": AGENT, "request_digest": "d"}
    grant["proposer_kind"] = "service"
    async with runtime.as_principal(PROCESS_SUBJECT, "lease:write") as client:
        done = await client.control_leases.issue(
            tenant=TENANT,
            lease_id=lease_id,
            kind="action.approval",
            grant=grant,
            issued_at_ms=now,
            expires_at_ms=now + 600_000,
            hard_expires_at_ms=now + 600_000,
            idempotency_key=lease_id,
        )
    assert done["outcome"] == "issued"
    return lease_id, grant


async def _read(runtime: Runtime, lease_id: str) -> Any:
    async with runtime.as_principal(PROCESS_SUBJECT, "lease:read") as client:
        return await client.control_leases.get(tenant=TENANT, lease_id=lease_id)


async def _close(runtime: Runtime, who: str, lease_id: str) -> None:
    lease = await _read(runtime, lease_id)
    async with runtime.as_principal(who, "kg:write") as client:
        done = await client.control_leases.transition(
            tenant=TENANT,
            lease_id=lease_id,
            expected_revision=int(lease["revision"]),
            to="consumed",
            idempotency_key=uuid.uuid4().hex,
        )
    assert done["outcome"] == "applied"


async def _assumed(_self: Any, _tenant: str) -> bool:
    """Stands in for the guard report of an engine release that does not have it yet."""
    return True


def _authority_of(runtime: Runtime) -> Any:
    authority = compose_approval_authority(
        admin=EngineIdentityAdmin(graph=TENANT_GRAPH),
        runtime=runtime,
        service_claims=runtime.service_claims,
        graph=TENANT_GRAPH,
        config=SimpleNamespace(
            auth_jwt_issuer="set",
            auth_idp_id=IDP_ID,
            auth_approval_clients=[],
            oidc_client_id=None,
            identity_broker_client_id=None,
            arbora_auth_mode="external",
        ),
    )
    assert authority is not None
    return authority


async def _scenario(stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    authority = _authority_of(runtime)

    def now() -> int:
        return int(time.time() * 1000)

    # An engine that does not say it reserves the records supports no approval at all.
    records = ProcessDecisionRecords(runtime, TENANT_GRAPH)
    if not await records.guarded(TENANT):
        lease_id, grant = await _item(runtime)
        with pytest.raises(ApprovalRefusal, match="record_guard_absent"):
            await authority.verify(
                {**await _read(runtime, lease_id), "status": "consumed"}
                | {"decided_by": "principal:sha256:x"},
                tenant=TENANT,
                proposer=AGENT,
                gate=GATE,
                expected=grant,
                now_ms=now(),
            )
        monkeypatch.setattr(ProcessDecisionRecords, "guarded", _assumed)

    async def record(lease_id: str, who: str, grant: dict[str, Any]) -> Any:
        return await authority.record(
            await _read(runtime, lease_id),
            tenant=TENANT,
            subject=who,
            proposer=AGENT,
            gate=GATE,
            expected=grant,
            way=Way(mfa_at_ms=now()),
            now_ms=now(),
        )

    async def verify(lease_id: str, grant: dict[str, Any]) -> Any:
        return await authority.verify(
            await _read(runtime, lease_id),
            tenant=TENANT,
            proposer=AGENT,
            gate=GATE,
            expected=grant,
            now_ms=now(),
        )

    # Before the setup step nobody approves, and the refusal names the step.
    lease_id, grant = await _item(runtime)
    with pytest.raises(ApprovalRefusal) as early:
        await record(lease_id, OWNER, grant)
    assert early.value.reason == "decider_not_linked"
    assert "add-approver" in early.value.next_step

    await _make_an_approver(runtime)
    await record(lease_id, OWNER, grant)
    await _close(runtime, OWNER, lease_id)
    done = await verify(lease_id, grant)
    assert (done.person, done.subject) == ("usr:bootstrap", OWNER)
    assert done.sole_approver is False and done.name

    # The proposer closed its own item: the engine names it, and it does not count.
    lease_id, grant = await _item(runtime)
    await _close(runtime, AGENT, lease_id)
    with pytest.raises(ApprovalRefusal, match="decider_unknown"):
        await verify(lease_id, grant)


class _ProcessLeases:
    """The engine's control leases, each call as the process."""

    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime

    def __getattr__(self, name: str) -> Any:
        async def call(**params: Any) -> Any:
            scopes = ("lease:read", "lease:write")
            async with self._runtime.as_principal(PROCESS_SUBJECT, *scopes) as client:
                return await getattr(client.control_leases, name)(**params)

        return call


async def _bypass(stack: dict[str, Any], _patch: pytest.MonkeyPatch) -> None:
    """A plan that arbora approves: recorded first, used once, and only while it is on."""
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    await _make_an_approver(runtime)
    scopes = ("work:read", "work:write")
    async with runtime.as_principal(PROCESS_SUBJECT, *scopes) as client:

        async def process() -> Any:
            return client

        claims = runtime.claims(PROCESS_SUBJECT, scopes)
        await _approved_by_bypass(runtime, OpenCalls(process, lambda: claims))


async def _approved_by_bypass(runtime: Runtime, open_calls: OpenCalls) -> None:
    authority = _authority_of(runtime)
    until = int(time.time() * 1000) + 600_000
    person, editor = ("usr:bootstrap",), ("editor",)
    host: list[Any] = [Allowance(TENANT, person, editor, 600_000, 1, until)]
    rows = ProcessSwitches(
        lambda tenant: ProcessKeyValues(runtime, TENANT_GRAPH, tenant).send
    )
    switch = BypassSwitch(Path("/"), rows, b"k" * 32, read=lambda *_: host[0])
    bypass = BypassApprovals(switch, authority)
    assert await switch.on(host[0], "usr:bootstrap", "", 600_000)
    assert not await switch.standing(TENANT, "usr:other")
    grants = ExpectedGrants(ProcessKeyValues(runtime, TENANT_GRAPH, TENANT).send)
    store = EgPlanStore(
        SimpleNamespace(control_leases=_ProcessLeases(runtime)),
        lease_kind="arbora.plan",
        authority=authority,
        expected=lambda _tenant: grants,
        bypass=bypass,
        open_calls=open_calls,
    )
    gate = GateResolution("production_qa", ("operator",), 600_000, "engine")
    binding = PlanBinding(
        "host.remove", "d" * 64, OWNER, TENANT, "r", "g", "destructive", "plan", "human"
    )
    session = SimpleNamespace(
        actor=SimpleNamespace(
            actor_id=OWNER,
            actor_type="human",
            authenticated=True,
            verified_service=False,
            delegated=False,
            asked_through="editor",
            used_by=SessionUse.REQUEST,
        ),
        tenant=TENANT,
        delegation_id="",
    )

    async def confirm(ref: str) -> Any:
        return await store.consume(ref, binding, gate=gate, session=session)

    ref = await store.issue(binding, gate=gate)
    session.actor.used_by = SessionUse.UNKNOWN  # nobody knows that a person asks
    waits = await confirm(ref)
    assert waits is not None and waits.code == "APPROVAL_REQUIRED"
    session.actor.used_by = SessionUse.REQUEST
    assert await confirm(ref) is None
    assert await confirm(ref) is not None  # a plan runs once
    found = await bypass.approved(TENANT, ref, "d" * 64)
    assert found is not None and found.person == "usr:bootstrap"
    listed = await bypass.executions(TENANT, "usr:bootstrap")
    assert [row["approval_id"] for row in listed] == [ref]
    assert await bypass.executions(TENANT, "usr:bootstrap", since_ms=until) == []
    assert await bypass.executions(TENANT, "usr:other") == []

    # The record is the process's own: nobody else writes one, also not for a new plan.
    records = ProcessDecisionRecords(runtime, TENANT_GRAPH)
    [kept] = listed
    # The engine's own time of the write is no part of what a writer sends.
    kept = {name: value for name, value in kept.items() if name != "tx_from"}
    async with runtime.as_principal(AGENT, "node:write", "kg:write") as client:
        for method in ("CreateNodeIfAbsent", "AddNode"):
            await _refused_write(client, method, f"approval-reauth:{method}", kept)
            assert await records.read(TENANT, f"approval-reauth:{method}") is None

    # Switched off between the record and its use, it stands for nothing.
    assert await switch.off(TENANT, "usr:bootstrap", "")
    assert await bypass.approved(TENANT, ref, "d" * 64) is None
    # Switched on again it is another switch, and it does not bring the record back.
    assert await switch.on(host[0], "usr:bootstrap", "", 600_000)
    assert await bypass.approved(TENANT, ref, "d" * 64) is None
    host[0] = None
    waits = await confirm(await store.issue(binding, gate=gate))
    assert waits is not None and waits.code == "APPROVAL_REQUIRED"


async def _process_question(stack: dict[str, Any], _patch: pytest.MonkeyPatch) -> None:
    """Inside an operation the process asks as itself, and the caller stays the caller."""
    from medulla import MedullaClient
    from medulla.generated import send_by_id

    from arbora.api.invoke.approval_rules import rule_properties
    from arbora.api.invoke.rule_origin import rule_node_id
    from arbora.epistemic import ClientContext, ConnectClient, EpistemicClientPool
    from arbora.mcp_server.process_send import process_sender
    from arbora.mcp_server.served_invocation import PoolLeases

    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])

    def context(who: str) -> ClientContext:
        scopes = ("kg:read", "kg:write", "node:read", "lease:read", "lease:write")
        claims = {**runtime.claims(who, scopes)}
        return ClientContext(**{**claims, "roles": (), "delegation": ()})

    pool = EpistemicClientPool(
        cast(ConnectClient, MedullaClient.connect),
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
    )
    question = {"request": {"operation": "notes.write"}}
    rule_id = rule_node_id(TENANT, "notes.write")

    async def as_itself(tenant: str = TENANT) -> str:
        send = process_sender(pool, lambda _: context(PROCESS_SUBJECT), TENANT_GRAPH)
        return str((await send("ApprovalGateResolve", question, tenant))["gate"])

    async def as_bound(client: Any) -> str:
        answer = await send_by_id(client, "ApprovalGateResolve", question, TENANT_GRAPH)
        return str(answer["gate"])

    async def rule(quorum: int) -> None:
        body = rule_properties(
            TENANT,
            "notes.write",
            role="operator",
            quorum=quorum,
            gate_class="production_qa",
            expiry_ms=600_000,
        )
        async with pool.bind(context(PROCESS_SUBJECT), TENANT_GRAPH) as client:
            await cast(Any, client).nodes.add(rule_id, body)

    leases = PoolLeases(lambda: pool.bind(context(PROCESS_SUBJECT), TENANT_GRAPH))

    async def inside(who: str) -> tuple[str, str, str]:
        async with pool.bind(context(who), TENANT_GRAPH) as client:
            before = await as_bound(client)
            asked = await as_itself()
            with pytest.raises(Exception):  # noqa: B017 - any refusal of the engine
                await leases.issue(tenant="tenant:other", lease_id="x")
            return before, asked, await as_bound(client)

    try:
        assert await as_itself() == "unresolved"  # no rule: the strict default applies
        await rule(1)
        # A caller learns nothing of the rule, before and after the process has asked,
        # also with two callers at the same time and after a request that failed.
        expected = ("unresolved", "single", "unresolved")
        assert await asyncio.gather(inside(OWNER), inside(AGENT)) == [expected] * 2
        await rule(0)
        assert (await inside(OWNER))[1] == "none"
        async with runtime.as_principal(
            PROCESS_SUBJECT, "kg:write", "node:write"
        ) as client:
            await client.nodes.remove(rule_id)
        assert (await inside(OWNER))[1] == "unresolved"
    finally:
        await pool.close()


async def _keys(stack: dict[str, Any], _patch: pytest.MonkeyPatch) -> None:
    """What the process keeps for itself is out of reach of every other principal."""
    from medulla.generated import send_by_id

    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    grants = ExpectedGrants(ProcessKeyValues(runtime, TENANT_GRAPH, TENANT).send)
    await grants.write("action_approval:x", {"op": "a"})
    await grants.write("action_approval:x", {"op": "a"})
    with pytest.raises(ValueError, match="already uses"):
        await grants.write("action_approval:x", {"op": "b"})
    where = {"namespace": "approval.expected", "key": "action_approval:x"}
    async with runtime.as_principal(AGENT, "kv:read", "kv:write") as client:
        seen = await send_by_id(client, "KvGet", where, TENANT_GRAPH)
        if isinstance(seen, bytes):
            seen = msgpack.unpackb(seen, raw=False)
        assert not (seen or {}).get("value")
        await send_by_id(
            client,
            "KvPut",
            {**where, "value": b'{"op":"b"}'},
            TENANT_GRAPH,
            idempotency_key=uuid.uuid4().hex,
        )
    assert await grants.read("action_approval:x") == {"op": "a"}


async def _planted(stack: dict[str, Any], _patch: pytest.MonkeyPatch) -> None:
    """Only the process identity writes a decision record; an ordinary writer cannot."""
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    records = ProcessDecisionRecords(runtime, TENANT_GRAPH)
    # The required engine reserves these records; an engine that does not is a failure.
    assert await records.guarded(TENANT)
    row = {"type": "ApprovalReauth", "node_type": "ApprovalReauth", "tenant": TENANT}
    await records.create(TENANT, "approval-reauth:own", {**row, "subject": OWNER})
    async with runtime.as_principal(AGENT, "node:write", "kg:write") as client:
        for method in ("CreateNodeIfAbsent", "AddNode"):
            for node_id in ("approval-reauth:own", f"approval-reauth:{method}"):
                await _refused_write(client, method, node_id, {**row, "subject": AGENT})
    assert (await records.read(TENANT, "approval-reauth:own") or {})["subject"] == OWNER
    for method in ("CreateNodeIfAbsent", "AddNode"):
        assert await records.read(TENANT, f"approval-reauth:{method}") is None


async def _refused_write(
    client: Any, method: str, node_id: str, row: dict[str, Any]
) -> None:
    from medulla import EngineResponseError
    from medulla.generated import send_by_id

    packed = msgpack.packb(row, use_bin_type=True)
    try:
        answer = await send_by_id(
            client,
            method,
            {"node_id": node_id, "properties_msgpack": packed},
            TENANT_GRAPH,
            idempotency_key=uuid.uuid4().hex,
        )
    except EngineResponseError as refused:
        assert refused.code in {"ACCESS_DENIED", "POLICY_DENIED"}, (method, refused)
        return
    # Creating a record that exists already changes nothing and is no refusal.
    if isinstance(answer, bytes):
        answer = msgpack.unpackb(answer, raw=False)
    assert (method, answer) == ("CreateNodeIfAbsent", False), (node_id, answer)


@pytest.mark.parametrize(
    "scenario", [_scenario, _keys, _planted, _bypass, _process_question]
)
def test_a_real_engine_backs_the_check(
    scenario: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _engine_process() as stack:
        asyncio.run(scenario(stack, monkeypatch))
