"""A served arbora refuses each change of an approval rule, and the rule stays as it was.

Two signed-in people and a service call a booted arbora over HTTP; arbora works with
exactly the roles that a deployment gives its process. The operations that write a
governance record on the caller's tenant stay refused until their own check of the
approval is complete.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import msgpack
import pytest

from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.test_real_boot import (
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    pytestmark,
)

__all__ = ["pytestmark"]

PERSON_ROLES = (
    *ROLES, "operator", "approvals:decide", "approvals:read", "kg:write", "kv:write",
    "registry:read",
)  # fmt: skip
READS_MONEY = "finance:read"
IMPORTS = ("administrator", "fleet:control", "owl:read", "security:admin")
RULE: dict[str, Any] = {
    "action_kind": "approvals.rules.remove",
    "required_role": "operator",
    "quorum": 1,
    "gate_class": "production_qa",
    "expiry_ms": 60_000,
}


class Door:
    """One signed-in caller at the HTTP door."""

    def __init__(self, stack: dict[str, Any], token: Any) -> None:
        self._stack, self._token = stack, token

    def post(self, op_id: str, params: dict[str, Any], **headers: str) -> Any:
        return httpx.post(
            f"{self._stack['base_url']}/api/v1/ops/{op_id}",
            json=params,
            headers={"Authorization": f"Bearer {self._token()}", **headers},
            timeout=120,
        )

    def answer(self, op_id: str, params: dict[str, Any], **headers: str) -> Any:
        response = self.post(op_id, params, **headers)
        assert response.status_code == 200, (
            f"{op_id} answered {response.status_code}: {response.text}\n"
            f"{self._stack['logs']()}"
        )
        return response.json()["result"]


@pytest.fixture(scope="module")
def doors() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def two_people(value: dict[str, Any]) -> None:
        held["issuer"], held["runtime"] = value["issuer"], Runtime(value)
        asyncio.run(_prepare(held["runtime"], value["signer_key"]))
        asyncio.run(enter_people(held["runtime"], OWNER, AGENT))

    with _booted_stack(
        before_serve=two_people, signer_grants=(f"tenant:{TENANT}",)
    ) as stack:
        issuer = held["issuer"]

        def person(name: str) -> Door:
            return Door(stack, lambda: issuer.token(name, roles=PERSON_ROLES))

        def assistant() -> str:
            # An agent under the login of an operator, over a client of its own.
            return str(issuer.token(OWNER, roles=PERSON_ROLES, client="assistant"))

        service = (*ROLES, "agent:decision-write")
        yield {
            "runtime": held["runtime"],
            "receipts": lambda name, *more: Door(
                stack,
                lambda: issuer.token(name, roles=(*PERSON_ROLES, READS_MONEY, *more)),
            ),
            "ann": person(OWNER),
            "bob": person(AGENT),
            "writer": Door(
                stack,
                lambda: issuer.token(
                    OWNER, roles=(*PERSON_ROLES, "graph:write", "ingest:write")
                ),
            ),
            "agent": Door(stack, assistant),
            "administrator": Door(
                stack, lambda: issuer.token(OWNER, roles=(*PERSON_ROLES, *IMPORTS))
            ),
            "worker": Door(
                stack,
                lambda: issuer.token(
                    PROCESS_SUBJECT, email=False, roles=service, client=PROCESS_SUBJECT
                ),
            ),
        }


REFUSED: dict[str, tuple[str, dict[str, Any]]] = {
    "approvals.receipt.issue": (
        "ann",
        {"approval_id": "a1", "operation": "o1", "proposal_digest": "b" * 64},
    ),
    "approvals.step.report": (
        "worker",
        {"playbook_id": "p1", "run_id": "r1", "healthy": True},
    ),
}


def rule_of(runtime: Runtime, kind: str) -> dict[str, Any]:
    """The rule that the engine applies to one operation, asked of the engine itself."""
    from medulla.generated import send_by_id

    async def ask() -> Any:
        async with runtime.as_principal(PROCESS_SUBJECT, "kg:read") as client:
            question = {"request": {"operation": kind}}
            return await send_by_id(
                client, "ApprovalGateResolve", question, TENANT_GRAPH
            )

    return dict(asyncio.run(ask()))


@pytest.mark.parametrize("op_id", sorted(REFUSED))
@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_a_served_arbora_offers_no_operation_of_the_host_and_changes_no_rule(
    doors: dict[str, Any], op_id: str
) -> None:
    who, params = REFUSED[op_id]
    before = rule_of(doors["runtime"], RULE["action_kind"])
    assert before["gate"] not in (None, "unresolved"), before
    for plan in ({}, {"require_plan": True}):
        key = {"Idempotency-Key": uuid.uuid4().hex}
        refused = doors[who].post(op_id, {**params, **plan}, **key)
        # There is no such address: only the page answers here, and it takes no request.
        assert refused.status_code == 405, refused.text
    assert rule_of(doors["runtime"], RULE["action_kind"]) == before


def _details(response: Any) -> dict[str, Any]:
    return dict(response.json().get("error", {}).get("details", {}))


def _planned(door: Door, op_id: str, params: dict[str, Any], held: Any) -> Any:
    """The parameters and the answer after the plan that ``held`` asks for, if it does."""
    if _details(held).get("hint") != "preview_with_require_plan":
        return params, held
    asked = {**params, "require_plan": True}
    return asked, door.post(op_id, asked)


def carried_out(door: Door, op_id: str, params: dict[str, Any], **key: str) -> Any:
    """The answer to a call and, when it answers with a plan, to that plan sent back.

    An operation that plans only when it is asked to says so in its hint.
    """
    params, response = _planned(door, op_id, params, door.post(op_id, params, **key))
    details = _details(response)
    if "plan_ref" not in details:
        return response
    return door.post(op_id, params, **{"Arbora-Plan-Ref": details["plan_ref"]}, **key)


async def _write_rule(runtime: Runtime, op_id: str, quorum: int) -> None:
    """An operator's own rule for one operation, as the engine reads it."""
    from arbora.api.invoke.approval_rules import rule_properties
    from arbora.api.invoke.rule_origin import rule_node_id

    body = rule_properties(
        TENANT,
        op_id,
        role="operator",
        quorum=quorum,
        gate_class="production_qa",
        expiry_ms=600_000,
    )
    async with runtime.as_principal(PROCESS_SUBJECT, "kg:write", "node:write") as held:
        await held.nodes.add(rule_node_id(TENANT, op_id), body)


async def _write_damaged_rule(runtime: Runtime, rule_id: str) -> None:
    from medulla.generated import send_by_id

    label = {"type": "governance_rule", "node_type": "governance_rule"}
    place = {"scope": "action_policy", "kind": "restart", "target": "host-1"}
    body = msgpack.packb({**label, **place, "tier": "forbiden"})
    params = {"node_id": rule_id, "properties_msgpack": body}
    async with runtime.as_principal(PROCESS_SUBJECT, "kg:write", "node:write") as held:
        await send_by_id(held, "AddNode", params, TENANT_GRAPH)


def _stored_rules(door: Door) -> dict[str, dict[str, Any]]:
    found = door.answer("policy.action_rules.list", {"after": ""})
    return {rule["rule_id"]: rule for rule in found["value"]["rules"]}


@pytest.mark.spec("ARBORA-OPS-R918.34")
def test_an_operator_lists_and_removes_a_stored_action_rule(
    doors: dict[str, Any],
) -> None:
    """Asked for on the page by one operator, approved there by another, removed once."""
    asyncio.run(_write_damaged_rule(doors["runtime"], "rule:served"))
    rule = _stored_rules(doors["ann"])["rule:served"]
    assert rule["state"] == "damaged"

    params = {"rule_id": "rule:served", "effect": rule["effect"], "require_plan": True}

    def ask(**plan: str) -> dict[str, Any]:
        key = {"Idempotency-Key": uuid.uuid4().hex}
        response = doors["ann"].post(
            "policy.action_rules.remove", params, **plan, **key
        )
        return dict(response.json())

    plan = {"Arbora-Plan-Ref": ask()["error"]["details"]["plan_ref"]}
    waiting = ask(**plan)["error"]
    assert waiting["code"] == "APPROVAL_REQUIRED", waiting
    wanted = {"approval_id": waiting["details"]["approval_id"]}
    item = doors["bob"].answer("approvals.get", wanted)["item"]
    assert item["state"] == "pending", json.dumps(item)
    assert json.loads(item["request"]["arguments"])["effect"] == rule["effect"]
    decision = {"decision": "approved", "reason": "read"}
    decision["plan_digest"] = item["plan_digest"]
    key = {"Idempotency-Key": uuid.uuid4().hex}
    doors["bob"].answer("approvals.decide", {**wanted, **decision}, **key)

    done = ask(**plan)
    assert done["result"]["value"]["removed"] == "rule:served", done
    assert "rule:served" not in _stored_rules(doors["bob"])


@pytest.mark.parametrize("other", ["agent", "worker"])
@pytest.mark.spec("ARBORA-OPS-R918.34")
def test_no_agent_removes_a_stored_action_rule(
    doors: dict[str, Any], other: str
) -> None:
    """Also under the login of an operator: the removal is a person's own act."""
    asyncio.run(_write_damaged_rule(doors["runtime"], f"rule:{other}"))
    rule = _stored_rules(doors["bob"])[f"rule:{other}"]
    params = {"rule_id": rule["rule_id"], "effect": rule["effect"]}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    refused = carried_out(doors[other], "policy.action_rules.remove", params, **key)
    assert refused.status_code == 403, refused.text
    assert rule["rule_id"] in _stored_rules(doors["bob"])


@pytest.mark.spec("ARBORA-OPS-R918.2")
def test_a_stored_rule_holds_an_ordinary_write_also_inside_another_operation(
    doors: dict[str, Any],
) -> None:
    """The call at the door waits for its rule, and a command is no way around it."""
    wish = {"value": {"theme": "dark"}}
    command = {"command": "preferences.set", "args": wish}

    def answers() -> list[tuple[int, dict[str, Any]]]:
        calls = (("preferences.set", wish), ("commands.execute", command))
        found = []
        for op_id, params in calls:
            key = {"Idempotency-Key": uuid.uuid4().hex}
            response = carried_out(doors["ann"], op_id, params, **key)
            found.append((response.status_code, response.json()))
        return found

    free = answers()
    assert [status for status, _ in free] == [200, 428], json.dumps(free)
    # The plan of a command never covers the call inside it. The process asked the engine
    # there as well, and an engine without experience holds such a write.
    inner = free[1][1]["error"]
    assert inner["code"] == "CONFIRMATION_REQUIRED", inner
    assert inner["details"]["cause"] == "uncalibrated", inner
    asyncio.run(_write_rule(doors["runtime"], "preferences.set", 1))
    held = answers()
    assert [body["error"]["code"] for _, body in held if "error" in body] == [
        "APPROVAL_REQUIRED",
        "CONFIRMATION_REQUIRED",
    ], json.dumps(held)


@pytest.mark.spec("ARBORA-OPS-R918.2")
def test_a_stored_rule_holds_an_engine_method_also_inside_another_one(
    doors: dict[str, Any],
) -> None:
    """Under the rule of the real engine the method has to be called itself."""
    node = {"node_id": f"carried-{uuid.uuid4().hex}", "properties": {}}
    method = {"method": "CreateNodeIfAbsent", "params": node}
    inside: dict[str, dict[str, Any]] = {
        "eg.cluster.BranchWrite": {"branch": "main", "mutation": method},
        "eg.transactions.ApplyChangeEnvelope": {
            "envelope": {"mutation": {"operations": [{"method": method}]}}
        },
    }

    def answer(op_id: str, params: dict[str, Any]) -> dict[str, Any]:
        key = {"Idempotency-Key": uuid.uuid4().hex}
        return doors["writer"].post(op_id, params, **key).json().get("error") or {}

    free = [answer(*call) for call in inside.items()]
    assert "direct_call_required" not in json.dumps(free), free
    asyncio.run(_write_rule(doors["runtime"], "eg.graph.CreateNodeIfAbsent", 1))
    held = [answer(*call) for call in inside.items()]
    told = {"reason": "direct_call_required", "method": "CreateNodeIfAbsent"}
    assert [one.get("details") for one in held] == [told, told], json.dumps(held)
    directly = answer("eg.graph.CreateNodeIfAbsent", node)
    assert directly["code"] in ("CONFIRMATION_REQUIRED", "APPROVAL_REQUIRED"), directly


@pytest.mark.spec("ARBORA-DEPLOY-R009.3", "ARBORA-OPS-R931.3")
def test_no_person_is_led_through_a_plan_to_import_an_ontology(
    doors: dict[str, Any],
) -> None:
    """The engine asks for its administration right, which no signed-in person has."""
    text = "<urn:shop> a <http://www.w3.org/2002/07/owl#Ontology> .\n"
    digest = f"sha256:{hashlib.sha256(text.encode()).hexdigest()}"
    wish = {"connector": "shop", "ontology_iri": "urn:shop", "version": "1.0.0"}
    wish |= {"ontology_ttl": text, "sha256": digest}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    who = doors["administrator"]
    refused = carried_out(who, "deploy.ontology.import", wish, **key)
    assert refused.json()["error"]["code"] == "PRINCIPAL_NOT_ALLOWED", refused.text


#: The ids that the directory gave the two people of ``enter_people``.
ANN, BOB = "usr:person-0", "usr:person-1"


def _receipt(tenant: str, owner: str, event: str) -> dict[str, Any]:
    said = {"receiptKind": "alert_delivery", "receiptState": "due", "receiptAttempt": 1}
    said |= {"idempotencyKey": event, "receiptEventId": event, "owner": owner}
    said |= {"receiptMode": "paper", "receiptChannel": "none", "tenantKey": tenant}
    return {"type": "FinanceReceipt", "recordedAt": "2026-12-01T00:00:00Z", **said}


async def _write_receipts(runtime: Runtime) -> None:
    """Arbora writes one for each person, and one person writes one for the other."""
    from medulla.generated import send_by_id

    written = ((PROCESS_SUBJECT, ANN), (PROCESS_SUBJECT, BOB), (BOB, ANN))
    for writer, owner in written:
        event = f"from-{writer}-for-{owner}"
        body = msgpack.packb(_receipt(TENANT, owner, event))
        params = {"node_id": f"receipt:{event}", "properties_msgpack": body}
        async with runtime.as_principal(writer, "kg:write", "node:write") as held:
            await send_by_id(held, "CreateNodeIfAbsent", params, TENANT_GRAPH)


@pytest.mark.spec("ARBORA-DATA-MARKET-R009.4")
def test_each_person_reads_their_own_receipts_and_an_administrator_all(
    doors: dict[str, Any],
) -> None:
    """The engine shows what arbora wrote to nobody else, so arbora reads it for them."""
    asyncio.run(_write_receipts(doors["runtime"]))
    for_ann = f"from-{PROCESS_SUBJECT}-for-{ANN}"
    of_bob = {f"from-{PROCESS_SUBJECT}-for-{BOB}", f"from-{BOB}-for-{ANN}"}

    ann, bob = doors["receipts"](OWNER), doors["receipts"](AGENT)
    administrator = doors["receipts"](OWNER, "ops:admin")

    def events(door: Door, **params: bool) -> set[str]:
        items = door.answer("finance.receipts.list", params)["items"]
        return {item["event_id"] for item in items}

    assert events(ann) == {for_ann}
    assert events(bob) == of_bob
    assert events(administrator) == {for_ann}
    assert events(administrator, everybody=True) == {for_ann, *of_bob}
    refused = ann.post("finance.receipts.list", {"everybody": True})
    assert refused.json()["error"]["code"] == "SCOPE_REQUIRED", refused.text
