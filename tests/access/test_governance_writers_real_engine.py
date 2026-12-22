"""Every governance record that a person's operation writes, against a real engine."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.access import approval_leases
from arbora.api.invoke.bootstrap import (
    build_operation_runtime,
    build_service_claims,
)
from arbora.api.invoke.executor import execution_context
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.mcp.caller import caller_from_session
from arbora.api.ops import (
    approval_receipts,
    approval_rule_admin,
    finance_orders,
    single_operator,
    step_admission,
)
from arbora.api.ops.registry_factory import get_registry
from arbora.core.settings import RuntimeConfig
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.epistemic import ClientContext
from arbora.fleet.server_admin import ServerAdmin
from arbora.fleet.server_registry import ServerRegistry, ServerRegistryView
from arbora.mcp_server.served_engine import ServedEngine
from arbora.mcp_server.served_finance import _with_finance_change_ports
from arbora.security.actor_context import ActorType
from arbora.security.request_identity import _resolve_authenticated_scopes
from arbora.security.session import (
    GraphSession,
    use_session,
)
from tests.a2a.test_tool_task_native import _session
from tests.access.test_approval_decision_real_engine import OWNER, Runtime, _prepare
from tests.fleet.test_run_pause_real_engine import _engine, _engine_process
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, TENANT, TENANT_GRAPH

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-OPS-R918.16"),
]

#: The kinds that the engine takes from its System identity only.
KINDS = {
    "ApprovalReceipt",
    "OrderConfirmation",
    "ApprovalReauth",
    "ApprovalSpend",
    "ApprovalRuleSeed",
    "ApprovalRule",
    "PlaybookRun",
    "FleetServerRegistration",
    "FleetServerRegistrationEvent",
    "WalletEffectReservation",
    "governance_rule",
}


class Host:
    """The process, one signed-in person and the engine they share."""

    def __init__(self, stack: dict[str, Any]) -> None:
        self.runtime = Runtime(stack)
        process: GraphSession = _session().with_graph(TENANT_GRAPH)
        roles = tuple(PROCESS_IDENTITY_ROLES)
        #: The process holds exactly the roles that a deployment gives it.
        self.process = replace(
            process,
            actor=replace(process.actor, roles=roles),
            scopes=_resolve_authenticated_scopes(replace(process.actor, roles=roles)),
        )
        actor = replace(
            self.process.actor,
            actor_id=OWNER,
            actor_type=ActorType.HUMAN,
            roles=("kg:read", "kg:write"),
        )
        self.person = replace(
            self.process, actor=actor, scopes=frozenset({"kg:read", "kg:write"})
        )
        _plain, self.pool = _engine(stack)
        self.engine = ServedEngine(self.pool, door_session=lambda: self.process)

    def _connect(self, tenant: str) -> ClientContext:
        return ClientContext.from_actor(
            self.process.actor,
            tenant=tenant,
            audience=self.process.audience,
            scopes=self.process.scopes,
            policy_version=self.process.policy_version,
        )

    async def handled(self, op_id: str, params: dict[str, Any], run: Any = None) -> Any:
        """Run one operation's handler as the served door does for the person."""
        op = get_registry().get(op_id)
        caller = caller_from_session(
            self.person,
            credential_kind="session",
            request_id=uuid.uuid4().hex,
            mfa_at_ms=int(time.time() * 1000),
        )
        runtime = build_operation_runtime(
            pool=self.pool,
            graph=TENANT_GRAPH,
            connect_context=self._connect,
            service_scopes=self.process.scopes,
            service_principal=self.process.actor.actor_id,
            service_claims=build_service_claims(
                lambda: self.process.actor,
                audience=self.process.audience,
                policy_version=self.process.policy_version,
            ),
            bindings={
                "playbook_approvals": _Playbooks(),
                "tool_declarations": _Playbooks(),
            },
        )
        services = SimpleNamespace(runtime=runtime)
        with use_session(self.person):
            async with execution_context(op, caller, runtime) as context:
                context = replace(context, operation_services=services)
                if run is not None:
                    return await run(context, params)
                return await runtime.dispatch(op, params, context)

    async def labels(self) -> set[str]:
        """The governance kinds that the store holds now."""
        held = set()
        for kind in KINDS:
            query = f"MATCH (n {{type: '{kind}'}}) RETURN n.id AS id LIMIT 1"
            if await asyncio.to_thread(self.engine.query_cypher, query):
                held.add(kind)
        return held


async def _registry(host: Host) -> None:
    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    registry = ServerRegistry(host.engine, ServerRegistryView(), config=RuntimeConfig())
    mux = SimpleNamespace(probe_server=nothing, _probe_cache={})
    admin = ServerAdmin(registry, mux, host.process)
    admin._apply = nothing  # type: ignore[method-assign]
    caller = SimpleNamespace(principal=OWNER)
    params = {"name": "files-mcp", "url": "http://files.example.test/mcp"}
    await admin.register(caller, params)
    await admin.update(caller, {**params, "url": "http://files.example.test/v2/mcp"})
    await admin.set_desired(caller, params, "disabled")
    with use_session(host.process):
        kept = await asyncio.to_thread(registry.get, "files-mcp")
    assert kept is not None and (kept.desired, kept.revision) == ("disabled", 3)


async def _spent(host: Host) -> None:
    now = int(time.time() * 1000)
    grant = {"kind": "config.set", "target": "X", "request_digest": "d" * 64}
    with use_session(host.process):
        lease = await asyncio.to_thread(
            approval_leases.file_approval, host.engine, grant, now_ms=now
        )
        await asyncio.to_thread(
            approval_leases.decide_approval,
            host.engine,
            lease,
            "approved",
            approver="usr:approver",
        )
    with use_session(host.process):
        assert await asyncio.to_thread(
            approval_leases.granted_approval, host.engine, "d" * 64, now_ms=now
        )
    with use_session(host.person):
        # The same request at the same millisecond, sent at once: one of them wins.
        spent = await asyncio.gather(
            *(
                asyncio.to_thread(
                    approval_leases._spend, host.engine, lease, "d" * 64, now
                )
                for _ in range(8)
            )
        )
    assert sorted(spent) == [False] * 7 + [True]


async def _receipt(host: Host) -> None:
    params = {"approval_id": "a1", "operation": "op", "proposal_digest": "a" * 64}
    issued = await host.handled("approvals.receipt.issue", params)
    digest = issued["value"]["receipt_digest"]
    spent = await host.handled(
        "approvals.receipt.spend", {**params, "receipt_digest": digest}
    )
    assert spent["value"]["state"] == "spent"


async def _rules(host: Host) -> None:
    params = {
        "action_kind": "files.remove",
        "required_role": "operator",
        "quorum": 1,
        "gate_class": "destructive",
        "expiry_ms": 60_000,
    }
    await host.handled("approvals.rules.set", params)
    await host.handled("approvals.rules.remove", {"action_kind": "files.remove"})
    await host.handled("approvals.rules.set", params)


class _Playbooks:
    """One playbook that a person approved for two runs."""

    async def approval(self, _context: Any, _playbook_id: str) -> dict[str, Any]:
        return {
            **dict.fromkeys(step_admission._FLAGS, True),
            "tenant_id": TENANT,
            "operations": ["files-mcp/restart"],
            "scope": ["node-1"],
            "run_limit": 2,
        }

    async def effect_class(self, *_args: Any) -> str:
        return step_admission.RECOVERABLE


async def _playbook(host: Host) -> None:
    run = {"playbook_id": "p1", "run_id": "r1"}
    step = {**run, "server": "files-mcp", "tool": "restart", "target": "node-1"}
    admitted = await host.handled("approvals.step.admit", step)
    assert admitted["value"]["run_number"] == 1
    await host.handled("approvals.step.report", {**run, "healthy": False})
    with pytest.raises(OperationRefused):
        await host.handled("approvals.step.admit", step)


async def _order(host: Host) -> None:
    params = {
        "proposal_id": "o1",
        "admission_digest": "b" * 64,
        "approver_set_digest": "c" * 64,
    }
    await host.handled("order.proposal.confirm", params)


async def _sign_in(host: Host) -> None:
    item = {"approval_id": "a1", "decision": "granted"}
    await host.handled("approvals.decide", item, single_operator.single_operator_reauth)


async def _wallet(host: Host) -> None:
    async def provider(_projection: Any, _key: str) -> dict[str, Any]:
        return {"paid": True}

    ports = _with_finance_change_ports(
        {}, host.pool, TENANT_GRAPH, host._connect, lambda: host.process
    )
    wallet = ports["wallet_operations"]
    wallet._provider = provider
    projection = {"tenant_id": TENANT, "plan_digest": "w" * 64}
    with use_session(host.person):
        first = await wallet.apply(projection, "k1")
        second = await wallet.apply(projection, "k1")
    assert (first["state"], second["state"]) == ("applied", "uncertain")
    await wallet.reconcile(projection, "k1")


async def _forged(host: Host) -> dict[str, str]:
    """What the engine answers to a person's own generic write of each kind."""
    from medulla import EngineResponseError
    from medulla.generated import send_by_id

    answers = {}
    async with host.runtime.as_principal(OWNER, "kg:write", "node:write") as client:
        for kind in sorted(KINDS):
            body = msgpack.packb({"type": kind, "node_type": kind})
            params = {"node_id": f"forged:{kind}", "properties_msgpack": body}
            try:
                await send_by_id(client, "CreateNodeIfAbsent", params, TENANT_GRAPH)
                answers[kind] = "written"
            except EngineResponseError as exc:
                answers[kind] = str(exc)
    return answers


async def _all_writers(stack: dict[str, Any]) -> None:
    host = Host(stack)
    await _prepare(host.runtime, stack["signer_key"])
    writers = {
        "server": _registry,
        "spent mark": _spent,
        "receipt": _receipt,
        "rules": _rules,
        "playbook": _playbook,
        "order": _order,
        "sign-in": _sign_in,
        "wallet": _wallet,
    }
    failed = {}
    for name, write in writers.items():
        # Every writer runs, so one refusal does not hide the next.
        (outcome,) = await asyncio.gather(write(host), return_exceptions=True)
        if isinstance(outcome, BaseException):
            failed[name] = repr(outcome)
    assert failed == {}
    with use_session(host.process):
        # The policy reads a `governance_rule`; no operation of arbora writes one.
        assert await host.labels() == KINDS - {"governance_rule"}
    refused = await _forged(host)
    assert {k: v for k, v in refused.items() if "POLICY_DENIED" not in v} == {}


def test_a_persons_operation_writes_each_record_as_the_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def one_person(_context: Any) -> frozenset[str]:
        return frozenset({OWNER})

    async def admission(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        receipt = {"proposer": "agent:other"}
        return {"receipt_id": "r", "receipt_digest": "b" * 64, "receipt": receipt}

    # What each operation checks before it writes has tests of its own.
    monkeypatch.setattr(approval_receipts, "_approved_item", nothing)
    monkeypatch.setattr(approval_rule_admin, "_require_rule_authority", nothing)
    monkeypatch.setattr(single_operator, "_human_principals", one_person)
    monkeypatch.setattr(finance_orders, "engine_send", admission)
    with _engine_process() as stack:
        asyncio.run(_all_writers(stack))
