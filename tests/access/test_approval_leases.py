"""Held actions are filed as engine ``action.approval`` leases and judged by the one check.

ARBORA-IDENTITY-R019.8 and R019.9: the action policy files a held action through the process
identity, a person decides it through ``approvals.decide``, and an approval allows exactly
one execution of exactly that action.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from arbora.access.action_policy import (
    DECISION_ALLOW,
    DECISION_QUEUE,
    DECISION_UNAVAILABLE,
    ActionPolicy,
    ActionPolicyPorts,
    ActionRequest,
)
from arbora.access.action_policy_group import decide_group
from arbora.access.approval_leases import APPROVAL_LIFETIME_MS
from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.action_approvals import ActionApprovals
from arbora.api.ops.approvals import handle_approvals_decide, handle_approvals_get
from tests.api.approval_support import EngineLeases, approval_check, person_context

TENANT = "tenant:one"
NOW = 1_800_000_000_000


class _Engine:
    """Audit rows only: no approval is ever a graph node."""

    def __init__(self) -> None:
        self.created: dict[str, str] = {}

    def create_node(self, node_id: str, label: str, properties: Any) -> bool:
        assert label == "ActionDecision"
        return self.created.setdefault(node_id, label) == label

    def query_cypher(self, query: str, params: Any = None) -> list[Any]:
        return []

    process_cypher = query_cypher


class _Keys:
    """The process identity's key space with the engine's compare-and-set."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], Any] = {}

    async def send(self, method: str, params: dict[str, Any], key: str = "") -> Any:
        address = (params["namespace"], params["key"])
        if method == "KvGet":
            return {"value": self.rows.get(address)}
        assert params["expected_version"] == 0
        applied = address not in self.rows
        self.rows.setdefault(address, params["new"])
        return {"applied": applied}


class _Host:
    """One host: a policy over the approval check, and people who can decide."""

    def __init__(
        self, *people: str, actor: str = "agent:a", kind: str = "ai_agent"
    ) -> None:
        self.now = NOW
        self.leases = EngineLeases(lambda: self.now)
        roles = {name: ("operator", "action-approvers") for name in people}
        self.check = approval_check(self.leases, roles, gate=self._no_gate)
        self.session = SimpleNamespace(
            tenant=TENANT,
            actor=SimpleNamespace(
                actor_id=actor,
                actor_type=kind,
                authenticated=True,
                delegated=False,
                verified_service=kind != "human",
            ),
        )
        self.keys = _Keys()
        self.port = ActionApprovals(
            self.check.host,
            leases=self.leases,
            spent=lambda _tenant: self.keys,
            session=lambda: self.session,
            clock_ms=lambda: self.now,
        )
        self.engine = _Engine()
        self.policy = ActionPolicy(
            engine=self.engine, ports=ActionPolicyPorts(approvals=self.port)
        )

    @staticmethod
    async def _no_gate(_op_id: str, _tenant: str) -> None:
        return None

    async def decide(self, approval_id: str, person: str, decision: str) -> Any:
        self.now += 10
        context = person_context(self.leases, self.check.host, person, "operator")
        params = {"approval_id": approval_id, "decision": decision, "reason": "ok"}
        digest = self.leases.rows[approval_id]["grant"]["request_digest"]
        params["plan_digest"] = digest
        return await handle_approvals_decide(context, params, None)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _shipped_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ACTION_POLICY_PATH", raising=False)


def _held(n: int = 1, actor_id: str = "") -> ActionRequest:
    # restart_service is an approval_required tier in the shipped default policy.
    return ActionRequest(
        kind="restart_service",
        target="svc-a",
        params={"n": n},
        source="test",
        actor_id=actor_id,
    )


@pytest.mark.spec("ARBORA-IDENTITY-R019.8")
def test_held_action_files_one_control_lease_and_no_graph_node() -> None:
    host = _Host("ann")
    first = host.policy.decide(_held())
    again = host.policy.decide(_held())

    assert first.decision == again.decision == DECISION_QUEUE
    assert again.approval_id == first.approval_id
    (lease,) = host.leases.rows.values()
    assert lease["lease_id"] == first.approval_id
    assert str(first.approval_id).startswith("action_approval:")
    assert (lease["kind"], lease["status"]) == ("action.approval", "active")
    grant = lease["grant"]
    assert grant["request_digest"] == _held().digest()
    assert (grant["kind"], grant["target"]) == ("restart_service", "svc-a")
    assert (grant["proposer"], grant["proposer_kind"]) == ("agent:a", "service")
    assert lease["hard_expires_at_ms"] - lease["issued_at_ms"] == APPROVAL_LIFETIME_MS
    # The process recorded the content on its own before the lease was issued.
    assert host.check.expected.rows == {first.approval_id: grant}


@pytest.mark.spec("ARBORA-IDENTITY-R019.8")
@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_one_approval_allows_one_execution_of_exactly_that_action() -> None:
    host = _Host("ann")
    held = str(host.policy.decide(_held()).approval_id)
    assert host.policy.granted_approval_id(_held()) is None
    await host.decide(held, "ann", "approved")
    assert host.policy.granted_approval_id(_held()) == held  # claims nothing
    assert host.policy.granted_approval_id(_held(2)) is None
    allowed = host.policy.decide(_held())
    assert (allowed.decision, allowed.approval_id) == (DECISION_ALLOW, held)
    replay = host.policy.decide(_held())
    assert replay.decision == DECISION_QUEUE
    assert replay.approval_id != held


@pytest.mark.spec("ARBORA-FLEET-R041.17.5")
@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_in_a_group_an_approval_also_allows_one_execution_of_one_action() -> None:
    host = _Host("ann", "bob")
    held = str(host.policy.decide(_held()).approval_id)
    denied = str(host.policy.decide(_held(2)).approval_id)
    pending = str(host.policy.decide(_held(3)).approval_id)
    await host.decide(held, "ann", "approved")
    await host.decide(denied, "bob", "denied")
    group = [_held(), _held(), _held(2), _held(3)]
    first, again, no, waits = decide_group(host.policy, group)
    assert (first.decision, first.approval_id) == (DECISION_ALLOW, held)
    assert [d.decision for d in (again, no, waits)] == [DECISION_QUEUE] * 3
    assert waits.approval_id == pending


@pytest.mark.spec("ARBORA-IDENTITY-R019.8")
async def test_an_approval_is_spent_once_even_when_callers_race() -> None:
    host = _Host("ann")
    held = str(host.policy.decide(_held()).approval_id)
    await host.decide(held, "ann", "approved")
    action = dict(host.leases.rows[held]["grant"])
    wins = [host.port.granted(action, spend=True) for _ in range(3)]
    assert wins == [held, None, None]


@pytest.mark.spec("ARBORA-IDENTITY-R019.8")
@pytest.mark.parametrize("other", ["somebody else's mark", None])
async def test_a_refused_mark_counts_as_used_only_when_another_mark_stands(
    other: str | None,
) -> None:
    """The engine may refuse a write because of another caller, or for its own reason."""
    host = _Host("ann")
    held = str(host.policy.decide(_held()).approval_id)
    await host.decide(held, "ann", "approved")
    action = dict(host.leases.rows[held]["grant"])
    sound = host.keys.send

    async def refused(method: str, params: dict[str, Any], key: str = "") -> Any:
        if method == "KvGet":
            return await sound(method, params, key)
        if other is not None:
            await sound(method, {**params, "new": other}, key)
        raise EngineRefusal("INTERNAL")

    host.keys.send = refused  # type: ignore[method-assign]
    if other is not None:
        assert host.port.granted(action, spend=True) is None
        return
    with pytest.raises(EngineRefusal):
        host.port.granted(action, spend=True)
    host.keys.send = sound  # type: ignore[method-assign]
    assert host.port.granted(action, spend=True) == held


@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_only_an_approval_that_counts_allows_the_action() -> None:
    host = _Host("ann")
    held = str(host.policy.decide(_held()).approval_id)
    # An item closed without a recorded decision, and an item this process never filed.
    await host.leases.by("ann").transition(
        tenant=TENANT, lease_id=held, expected_revision=1, to="consumed"
    )
    host.leases.rows["action_approval:planted"] = {
        **host.leases.rows[held],
        "lease_id": "action_approval:planted",
    }
    assert host.policy.granted_approval_id(_held()) is None
    assert host.policy.decide(_held()).decision == DECISION_QUEUE


@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_an_open_item_this_process_did_not_file_is_never_reused() -> None:
    host = _Host("ann")
    grant = {"request_digest": _held().digest(), "approver_roles": ["operator"]}
    await host.leases.issue(
        tenant=TENANT,
        lease_id="action_approval:planted",
        kind="action.approval",
        grant=grant,
        issued_at_ms=NOW,
        expires_at_ms=NOW + 1000,
        hard_expires_at_ms=NOW + 1000,
        idempotency_key="k",
    )
    filed = host.policy.decide(_held())
    assert filed.decision == DECISION_QUEUE
    assert filed.approval_id != "action_approval:planted"


@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_the_one_a_service_proposes_for_is_not_another_approver() -> None:
    host = _Host("ann", "bob", actor="ann")
    host.session.actor.delegated = True
    host.session.actor.verified_service = False
    held = str(host.policy.decide(_held()).approval_id)
    with pytest.raises(OperationRefused) as refused:
        await host.decide(held, "ann", "approved")
    assert refused.value.code == "SELF_APPROVAL"
    assert (await host.decide(held, "bob", "approved"))["changed"] is True


@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_a_name_inside_a_request_never_names_the_proposer() -> None:
    host = _Host("ann", actor="arbora", kind="automated_service")
    held = str(host.policy.decide(_held(actor_id="mallory")).approval_id)
    grant = host.leases.rows[held]["grant"]
    assert (grant["proposer"], grant["proposer_kind"]) == ("arbora", "service")
    assert grant["actor_id"] == "mallory"


@pytest.mark.spec("ARBORA-IDENTITY-R019.9")
async def test_the_inbox_shows_who_approved_what() -> None:
    host = _Host("ann")
    held = str(host.policy.decide(_held()).approval_id)
    await host.decide(held, "ann", "approved")
    context = person_context(host.leases, host.check.host, "ann", "operator")
    params = {"approval_id": held}
    item = (await handle_approvals_get(context, params, None))["item"]  # type: ignore[arg-type]
    assert (item["state"], item["decided_by"]) == ("approved", "ann")
    assert item["decided_at_ms"] == NOW + 10
    assert item["request"]["target"] == "svc-a"


@pytest.mark.spec("ARBORA-IDENTITY-R019.8")
@pytest.mark.parametrize("failure", ["refused", "unanswered", "unbound"])
def test_a_hold_that_cannot_be_filed_fails_closed(failure: str) -> None:
    host = _Host("ann")

    async def issue(**_request: Any) -> dict[str, Any]:
        if failure == "refused":
            raise RuntimeError("ACCESS_DENIED")
        return {"outcome": "unknown"}

    host.leases.issue = issue  # type: ignore[method-assign]
    policy = ActionPolicy(engine=host.engine) if failure == "unbound" else host.policy
    decision = policy.decide(_held())
    assert decision.decision == DECISION_UNAVAILABLE
    assert decision.approval_id is None
    expected = "cannot be requested here" if failure == "unbound" else "unavailable"
    assert expected in decision.reason


class _Application:
    """The gateway's application: records operations and answers or refuses them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []
        self.refusal: OperationRefused | None = None

    async def invoke_operation(
        self, op_id: str, params: Any, *, request: Any, idempotency_key: Any = None
    ) -> Any:
        self.calls.append((op_id, dict(params), idempotency_key))
        item = {"approval_id": "action_approval:7", "plan_digest": "d"}
        if op_id == "approvals.list":
            return {"items": [item]}
        if op_id == "approvals.get":
            return {"item": item}
        if self.refusal is not None:
            raise self.refusal
        return {"item": item, "changed": True}


@pytest.mark.spec("ARBORA-IDENTITY-R019.9")
async def test_the_fleet_routes_are_the_served_operations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.gateway import fleet

    application = _Application()
    gateway = SimpleNamespace(application=lambda: application)
    monkeypatch.setattr(fleet, "gateway_of", lambda _request: gateway)
    app = Starlette(
        routes=[
            Route("/approvals", fleet.fleet_approvals, methods=["GET"]),
            Route("/grant", fleet.fleet_grant_approval, methods=["POST"]),
        ]
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://h") as client:
        listed = (await client.get("/approvals")).json()
        body = {"job_id": "action_approval:7", "decision": "denied"}
        decided = await client.post("/grant", json=body)
        application.refusal = OperationRefused(
            "SELF_APPROVAL", {"reason": "another_approver_exists"}
        )
        own = await client.post("/grant", json={"approval_id": "action_approval:7"})
        application.refusal = OperationRefused("ALREADY_DECIDED", {})
        late = await client.post("/grant", json=body)
        empty = await client.post("/grant", json={})

    assert [row["id"] for row in listed["pending"]] == ["action_approval:7"]
    assert decided.json()["result"]["changed"] is True
    op_id, params, key = application.calls[2]
    assert (op_id, params["decision"], params["plan_digest"]) == (
        "approvals.decide",
        "denied",
        "d",
    )
    assert key == "fleet-approval:action_approval:7:denied"
    assert (own.status_code, own.json()["message"]) == (403, "SELF_APPROVAL")
    assert own.json()["details"] == {"reason": "another_approver_exists"}
    assert (late.status_code, empty.status_code) == (409, 400)


@pytest.mark.spec("ARBORA-OPS-R918.15")
def test_only_the_known_modules_read_an_approval_item() -> None:
    """A new reader of approval items goes through the one check, or is reviewed here."""
    import ast
    from pathlib import Path

    import arbora

    root = Path(arbora.__file__).parent
    readers = set()
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            named = isinstance(node, ast.Name) and node.id == "ACTION_APPROVAL_KIND"
            spelled = isinstance(node, ast.Constant) and node.value == "action.approval"
            if named or spelled:
                readers.add(str(path.relative_to(root)))
    assert readers == {
        "access/approval_decision.py",  # the check itself
        "access/approval_leases.py",  # the name of the kind
        "api/invoke/plan.py",  # files the item of a plan
        "api/ops/access_service.py",  # takes the request out of the list of leases
        "api/ops/action_approvals.py",  # lists candidates, the check judges each
        "api/ops/approval_host.py",  # files and judges for every other caller
        "api/ops/approvals.py",  # the inbox
    }


@pytest.mark.spec("ARBORA-OPS-R918.16")
async def test_a_used_approval_is_won_once_and_a_lost_answer_refuses() -> None:
    """The mark is a compare-and-set from version 0; each attempt has a key of its own."""
    host = _Host("ann")
    sent: list[str] = []
    answers = host.keys.send

    async def listened(method: str, params: dict[str, Any], key: str = "") -> Any:
        if method == "KvCas":
            sent.append(key)
        return await answers(method, params, key)

    host.keys.send = listened  # type: ignore[method-assign]
    wins = [await host.port._claim(TENANT, "action_approval:one") for _ in range(3)]
    assert wins == [True, False, False]
    assert len(set(sent)) == 3 and all("action_approval:one" in key for key in sent)

    async def lost(method: str, params: dict[str, Any], key: str = "") -> Any:
        await answers(method, params, key)
        raise TimeoutError("the answer is lost")

    action = _held(n=7)
    queued = host.policy.decide(action)
    await host.decide(str(queued.approval_id), "ann", "approved")
    host.keys.send = lost  # type: ignore[method-assign]
    assert host.policy.decide(action).decision != DECISION_ALLOW
    host.keys.send = answers  # type: ignore[method-assign]
    assert host.policy.decide(action).decision != DECISION_ALLOW
