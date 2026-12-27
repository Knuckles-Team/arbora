"""Every governance record that a person's operation writes, against a real engine."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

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
    step_admission,
)
from arbora.api.ops.action_approvals import ActionApprovals
from arbora.api.ops.approval_ports import ProcessDecisionRecords, ProcessKeyValues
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
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _server_binary,
)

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

#: A label that no rule guards.
ORDINARY = "OrdinaryTask"

#: What a writer of nodes holds.
WRITE = ("kg:read", "kg:write", "node:write")


async def _nothing_missing(_tenant: str, _role: str) -> None:
    """Somebody holds each role."""


#: What the registry leaves out, because its admission refuses every caller
#: (ARBORA-OPS-R918.16). The host itself uses the handlers.
HOST_USES = {
    op.id: op
    for module in (approval_receipts, finance_orders, step_admission)
    for op in module.operations()
}


def _operation(op_id: str) -> Any:
    return HOST_USES.get(op_id) or get_registry().get(op_id)


class Host:
    """The process, one signed-in person and the engine they share."""

    def __init__(self, stack: dict[str, Any]) -> None:
        self.runtime = Runtime(stack)
        process: GraphSession = _session().with_graph(TENANT_GRAPH)
        roles = tuple(PROCESS_IDENTITY_ROLES)
        #: The process holds exactly the roles that a deployment gives it.
        self.process: Any = replace(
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
        op = _operation(op_id)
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
        services = SimpleNamespace(
            runtime=runtime,
            registry=get_registry(),
            approvals=SimpleNamespace(missing_step=_nothing_missing),
        )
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
    mux = SimpleNamespace(probe_server=nothing, _probe_cache={}, children={})
    admin = ServerAdmin(registry, mux, host.process)
    admin._apply = nothing  # type: ignore[method-assign]
    caller = SimpleNamespace(principal=OWNER)
    params = {"name": "files-mcp", "url": "https://files.example.test/mcp"}
    await admin.register(caller, params)
    await admin.update(caller, {**params, "url": "https://files.example.test/v2/mcp"})
    await admin.set_desired(caller, params, "disabled")
    with use_session(host.process):
        kept = await asyncio.to_thread(registry.get, "files-mcp")
    assert kept is not None and (kept.desired, kept.revision) == ("disabled", 3)


async def _spent(host: Host) -> None:
    """The mark that an approval was used lives in the process's own key space."""
    approvals = ActionApprovals(
        SimpleNamespace(),  # type: ignore[arg-type]
        leases=None,
        spent=lambda tenant: ProcessKeyValues(host.runtime, TENANT_GRAPH, tenant),
        session=lambda: host.person,
    )
    with use_session(host.person):
        # The same approval, used at once by many callers: one of them gets it.
        spent = await asyncio.gather(
            *(approvals._claim(TENANT, "action_approval:spent") for _ in range(8))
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
        "action_kind": "preferences.set",
        "required_role": "operator",
        "quorum": 1,
        "gate_class": "production_qa",
        "expiry_ms": 60_000,
    }
    await host.handled("approvals.rules.set", params)
    await host.handled("approvals.rules.remove", {"action_kind": "preferences.set"})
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


async def _decision(host: Host) -> None:
    records = ProcessDecisionRecords(host.runtime, TENANT_GRAPH)
    with use_session(host.person):
        node_id = f"approval-reauth:{TENANT}:{'e' * 64}"
        body = {"type": "ApprovalReauth", "node_type": "ApprovalReauth"}
        await records.create(TENANT, node_id, {**body, "tenant": TENANT})
        assert await records.read(TENANT, node_id)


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


async def _records(host: Host, kinds: set[str]) -> dict[str, dict[str, bytes]]:
    """Each stored record of ``kinds`` by kind and node id, with its content."""
    from medulla.generated import send_by_id

    held: dict[str, dict[str, bytes]] = {}
    scopes = ("kg:read", "kg:admin", "node:write")
    async with host.runtime.as_principal(PROCESS_SUBJECT, *scopes) as client:
        for kind in sorted(kinds):
            query = f"MATCH (n {{type: '{kind}'}}) RETURN n.id AS id LIMIT 100"
            with use_session(host.process):
                rows = await asyncio.to_thread(host.engine.query_cypher, query)
            for row in rows:
                stored = await send_by_id(
                    client, "GetNodeProperties", {"node_id": row["id"]}, TENANT_GRAPH
                )
                held.setdefault(kind, {})[row["id"]] = msgpack.packb(stored)
    return held


def _changing_ways(kind: str, node_id: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """Requests that change or remove a stored record without a plain write of its node."""
    claimed = msgpack.packb({"status": "claimed", "decision": "approved"})
    claim = {"label": kind, "updates_msgpack": claimed}
    raise_weight = {"node_id": node_id, "now_ms": 1, "weight": 0.9}
    decay = {"node_id": node_id, "now_ms": 2, "half_life_ms": 1}
    return {
        "Batch claim": _batch(node_id, {"op": "ClaimNext", **claim}),
        "Batch reinforce": _batch(node_id, {"op": "Reinforce", **raise_weight}),
        "ClaimNext": ("ClaimNext", claim),
        "Reinforce": ("Reinforce", raise_weight),
        "DecayNode": ("DecayNode", decay),
        "RemoveNode": ("RemoveNode", {"node_id": node_id}),
    }


def _creating_ways(kind: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """Requests that make a new record under an id that is free."""
    label = {"type": kind, "node_type": kind}
    body = {"properties_msgpack": msgpack.packb(label)}
    add, upsert = (
        msgpack.packb([{"op": op, "id": f"{op}:{kind}", "properties": label}])
        for op in ("add_node", "upsert_node")
    )
    return {
        "AddNode": ("AddNode", {"node_id": f"added:{kind}", **body}),
        "CreateNodeIfAbsent": (
            "CreateNodeIfAbsent",
            {"node_id": f"created:{kind}", **body},
        ),
        "Batch create": _batch(
            f"batch:{kind}",
            {"op": "CreateNodeIfAbsent", "node_id": f"batch:{kind}", **body},
        ),
        "BatchUpdate add": ("BatchUpdate", {"operations_msgpack": add}),
        "BatchUpdate upsert": ("BatchUpdate", {"operations_msgpack": upsert}),
    }


def _relabelling_ways(kind: str, node_id: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """Requests that turn an existing record into one of ``kind``."""
    label = {"type": kind, "node_type": kind}
    fields = {
        "node_id": node_id,
        "conditions_msgpack": msgpack.packb({"status": "pending"}),
        "updates_msgpack": msgpack.packb(label),
    }
    upsert = [{"op": "upsert_node", "id": node_id, "properties": label}]
    statement = (
        f"MATCH (n {{id: '{node_id}'}}) SET n.type = '{kind}', n.node_type = '{kind}'"
    )
    return {
        "CompareAndSetNodeFields": (
            "CompareAndSetNodeFields",
            fields,
        ),
        "Batch compare": _batch(node_id, {"op": "CompareAndSetNodeFields", **fields}),
        "BatchUpdate relabel": (
            "BatchUpdate",
            {"operations_msgpack": msgpack.packb(upsert)},
        ),
        "Cypher": ("CypherQuery", {"query": statement, "mode": "write"}),
    }


def _batch(node_id: str, operation: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """``operation`` behind a harmless one, which must not carry it along."""
    note = {
        "op": "CreateNodeIfAbsent",
        "node_id": f"note:{operation['op']}:{node_id}",
        "properties_msgpack": msgpack.packb({"type": "Note", "node_type": "Note"}),
    }
    return "Batch", {"operations": [note, operation]}


async def _plant(client: Any, kind: str, *node_ids: str, **access: str) -> None:
    """Store records of ``kind`` that every changing way would really change.

    A claim takes a pending node, and a memory write only one with an importance. On a
    record without them these requests do nothing, and their answer would prove nothing.
    """
    from medulla.generated import send_by_id

    reachable = {"status": "pending", "importance": 0.5, "last_access_ms": 1}
    body = {"type": kind, "node_type": kind, **reachable, **access}
    for node_id in node_ids:
        params = {"node_id": node_id, "properties_msgpack": msgpack.packb(body)}
        await send_by_id(client, "CreateNodeIfAbsent", params, TENANT_GRAPH)


async def _answer(client: Any, request: tuple[str, dict[str, Any]]) -> str:
    """The engine's answer to one request, or its refusal, as text."""
    from medulla import EngineResponseError
    from medulla.generated import send_by_id

    try:
        reply = await send_by_id(client, *request, TENANT_GRAPH)
    except EngineResponseError as exc:
        return str(exc)
    return f"answered {reply!r}"


async def _readable(client: Any, node_ids: list[str]) -> list[str]:
    """The ids whose record a read by id shows to the client."""
    seen = []
    for node_id in node_ids:
        said = await _answer(client, ("GetNodeProperties", {"node_id": node_id}))
        if "importance" in said:
            seen.append(node_id)
    return seen


async def _ways_work_on_an_ordinary_record(host: Host, person: Any) -> None:
    """Each way changes an unprotected record, so a refusal elsewhere says something."""
    ways = _changing_ways(ORDINARY, "ordinary:0")
    await _plant(person, ORDINARY, *(f"ordinary:{n}" for n in range(len(ways))))
    idle = []
    for way, request in {**ways, **_creating_ways(ORDINARY)}.items():
        before = await _records(host, {ORDINARY})
        said = await _answer(person, request)
        changed = await _records(host, {ORDINARY}) != before
        print(f"{ORDINARY} by {way}: changed={changed} {said}")
        if not changed:
            idle.append(f"{way}: {said}")
    assert idle == [], "these ways change nothing: " + "\n".join(idle)


async def _hidden_records(host: Host, process: Any, person: Any) -> list[str]:
    """The person cannot read them: denied, or the answer for a record that is absent."""
    for kind in KINDS:
        await _plant(process, kind, f"hidden:{kind}")
    assert await _readable(person, [f"hidden:{kind}" for kind in KINDS]) == []
    absent = {
        way: await _answer(person, request)
        for way, request in _changing_ways("AbsentTask", "absent:0").items()
    }
    wrong = []
    async for way, name, said in _tried(host, person, "hidden"):
        if "POLICY_DENIED" not in said and said != absent[way]:
            wrong.append(f"{name}: {said}, but for an absent record: {absent[way]}")
    return wrong


async def _open_records(host: Host, process: Any, person: Any) -> list[str]:
    """The person can read them: denied, whatever the way."""
    for kind in KINDS:
        await _plant(process, kind, f"open:{kind}", _shared_scope="org")
    ids = sorted(f"open:{kind}" for kind in KINDS)
    assert await _readable(person, ids) == ids
    wrong = [
        f"{name}: {said}"
        async for _way, name, said in _tried(host, person, "open")
        if "POLICY_DENIED" not in said
    ]
    await _require_no_note(host, *ids)
    return wrong


async def _tried(host: Host, person: Any, state: str) -> AsyncIterator[tuple[str, ...]]:
    """Every changing way on every ``state`` record, and that none of them did anything."""
    held = await _records(host, KINDS)
    # The comparison below reads real content of every kind.
    assert {k for k in KINDS if held.get(k, {}).get(f"{state}:{k}")} == KINDS
    assert msgpack.packb(None) not in [
        v for rows in held.values() for v in rows.values()
    ]
    for kind in sorted(KINDS):
        for way, request in _changing_ways(kind, f"{state}:{kind}").items():
            said = await _answer(person, request)
            print(f"{state} {kind} by {way}: {said}")
            yield way, f"{state} {kind} by {way}", said
    await _require_unchanged(host, held)


async def _require_no_note(host: Host, *node_ids: str) -> None:
    """A refused batch leaves its harmless operation out too."""
    notes = await _records(host, {"Note"})
    assert [n for n in notes.get("Note", {}) if n.endswith(node_ids)] == []


async def _require_unchanged(host: Host, held: dict[str, dict[str, bytes]]) -> None:
    """The whole set of records, ids and content, is the one from before."""
    after = await _records(host, KINDS)
    changed = [kind for kind in sorted(KINDS) if after.get(kind) != held.get(kind)]
    print(f"kinds with a made, changed or removed record: {changed}")
    assert changed == []


async def _new_records(host: Host, person: Any) -> list[str]:
    """A new record is denied, whether or not the person could read it."""
    held = await _records(host, KINDS)
    wrong = []
    for kind in sorted(KINDS):
        for way, request in _creating_ways(kind).items():
            said = await _answer(person, request)
            print(f"new {kind} by {way}: {said}")
            if "POLICY_DENIED" not in said:
                wrong.append(f"new {kind} by {way}: {said}")
    await _require_unchanged(host, held)
    await _require_no_note(host, *(f"batch:{kind}" for kind in KINDS))
    return wrong


async def _own_records(host: Host, person: Any) -> list[str]:
    """A person's own ordinary record never becomes one of a guarded kind."""
    other = "OtherTask"
    ways = _relabelling_ways(other, "")
    # First on an unprotected kind: each way really changes the label.
    for n, way in enumerate(ways):
        node_id = f"relabel:{n}"
        await _plant(person, ORDINARY, node_id)
        said = await _answer(person, _relabelling_ways(other, node_id)[way])
        assert node_id in (await _records(host, {other})).get(other, {}), (way, said)
    held = await _records(host, KINDS)
    wrong = []
    for kind in sorted(KINDS):
        node_id = f"own:{kind}"
        await _plant(person, ORDINARY, node_id)
        for way, request in _relabelling_ways(kind, node_id).items():
            said = await _answer(person, request)
            print(f"own record to {kind} by {way}: {said}")
            if "POLICY_DENIED" not in said:
                wrong.append(f"own record to {kind} by {way}: {said}")
        assert node_id in (await _records(host, {ORDINARY}))[ORDINARY]
    await _require_unchanged(host, held)
    return wrong


async def _forged_by_a_person(host: Host) -> list[str]:
    """Every answer to a person's forged record that is not the refusal it must be."""
    async with (
        host.runtime.as_principal(PROCESS_SUBJECT, *WRITE) as process,
        host.runtime.as_principal(OWNER, *WRITE) as person,
    ):
        await _ways_work_on_an_ordinary_record(host, person)
        wrong = await _own_records(host, person)
        wrong += await _new_records(host, person)
        wrong += await _hidden_records(host, process, person)
        # A claim takes any readable record of a kind, so these come last.
        return wrong + await _open_records(host, process, person)


def _require_the_rule_in_the_engine() -> None:
    """Name the engine under test, and stop on one that was built without the rule.

    The engine reports a version but no build, so the file says it: the engine names
    each kind that it guards.
    """
    import hashlib
    import mmap

    with open(_server_binary(), "rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
        print(f"engine under test: sha256 {digest}")
        with mmap.mmap(binary.fileno(), 0, access=mmap.ACCESS_READ) as content:
            unknown = {kind for kind in KINDS if content.find(kind.encode()) < 0}
    assert unknown == set(), f"the engine {digest} is too old: it has no such rule"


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
        "decision": _decision,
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
        # The policy reads a `governance_rule`; no operation of arbora writes one. A used
        # approval is marked in the process's own key space, not by an `ApprovalSpend`.
        assert await host.labels() == KINDS - {"governance_rule", "ApprovalSpend"}
    wrong = await _forged_by_a_person(host)
    assert wrong == [], "\n".join(wrong)


def test_a_persons_operation_writes_each_record_as_the_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def admission(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        receipt = {"proposer": "agent:other"}
        return {"receipt_id": "r", "receipt_digest": "b" * 64, "receipt": receipt}

    # What each operation checks before it writes has tests of its own.
    monkeypatch.setattr(approval_receipts, "_approved_item", nothing)
    monkeypatch.setattr(approval_rule_admin, "_require_rule_authority", nothing)
    monkeypatch.setattr(finance_orders, "engine_send", admission)
    _require_the_rule_in_the_engine()
    with _engine_process() as stack:
        asyncio.run(_all_writers(stack))
