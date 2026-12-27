"""Which approval one connector call carries (ARBORA-FLEET-R103)."""

from __future__ import annotations

import contextlib
import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.approval_scope import (
    PROOFS_BINDING,
    VOUCHERS_BINDING,
    approval_scope,
)
from arbora.api.invoke.action_class import action_class, joint_of
from arbora.api.invoke.inner_calls import gate_key
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.ops import fleet
from arbora.api.registry import Effect
from tests.api.test_invoke_contract import operation, run, setup_services
from tests.fleet.test_approval_proof import ARGUMENTS, TENANT, Host

pytestmark = pytest.mark.spec("ARBORA-FLEET-R103")

PLAN_REF = "arbora_plan:" + "ab" * 24
REFERENCE = approval_id_for(PLAN_REF)
CALL = next(item for item in fleet.operations() if item.id == "fleet.call")


def _context(host: Host | None) -> Any:
    services = {} if host is None else {PROOFS_BINDING: host.proofs}
    return SimpleNamespace(
        services=services,
        caller=SimpleNamespace(
            tenant=TENANT,
            principal="usr:bob",
            effective_scopes=frozenset(),
            policy_revision="1",
            local_way="",
            session=SimpleNamespace(actor=None),
        ),
        idempotency_key=f"plan:{PLAN_REF}",
        registry_digest="d1",
    )


def _params(server: str) -> dict[str, Any]:
    return {"server": server, "tool": "delete_file", "arguments": ARGUMENTS}


async def test_a_connector_with_an_identity_gets_a_proof_of_this_call() -> None:
    host = Host()
    scope = approval_scope(_context(host), _params("files"), CALL, REFERENCE)
    async with scope(ARGUMENTS) as carried:
        proof = json.loads(carried)
        assert proof["approval_id"] == REFERENCE
        assert proof["caller"] == "usr:bob"
        assert (proof["connector"], proof["tool"]) == ("files", "delete_file")
        assert host.engine.proof()["grant"]["plan_ref"] == PLAN_REF


async def test_a_connector_without_an_identity_gets_the_used_up_reference() -> None:
    host = Host()
    for context, server in ((_context(host), "older"), (_context(None), "files")):
        scope = approval_scope(context, _params(server), CALL, REFERENCE)
        async with scope(ARGUMENTS) as carried:
            assert carried == REFERENCE
    assert host.engine.records == {}


class _Vouchers:
    """Signs for every connector; it notes for which it was asked."""

    def __init__(self) -> None:
        self.asked: list[Any] = []

    def covers(self, _tenant: str, connector: str) -> bool:
        return connector != "outside"

    @contextlib.asynccontextmanager
    async def opened(self, plan: Any, connector: str, *_call: Any, **_more: Any) -> Any:
        self.asked.append((connector, plan))
        yield plan.approval_id


@pytest.mark.spec("ARBORA-FLEET-R103.5")
async def test_an_identity_goes_before_a_voucher_and_an_outside_server_gets_none() -> (
    None
):
    context, vouchers = _context(Host()), _Vouchers()
    context.services[VOUCHERS_BINDING] = vouchers
    for server in ("files", "shared", "outside"):
        scope = approval_scope(context, _params(server), CALL, REFERENCE)
        async with scope(ARGUMENTS) as carried:
            assert (carried == REFERENCE) is (server != "files")
    ((connector, plan),) = vouchers.asked
    assert (connector, plan.plan_ref) == ("shared", PLAN_REF)
    assert not plan.by_local_person


@pytest.mark.parametrize("built_in", [True, False])
async def test_the_approval_is_judged_by_the_rule_that_gated_the_plan(
    built_in: bool,
) -> None:
    """A tool without a stored rule was approved under the built-in one."""
    context, vouchers = _context(None), _Vouchers()
    context.services[VOUCHERS_BINDING] = vouchers
    params = _params("shared")
    called = CALL.model_copy(update={"built_in_rule": built_in})
    async with approval_scope(context, params, called, REFERENCE)(ARGUMENTS):
        judged = vouchers.asked[0][1].action_class
    assert judged == gate_key(called, action_class(CALL.id, params), "")
    assert (joint_of(judged) is not None) is built_in


@pytest.mark.spec("ARBORA-FLEET-R103.5")
@pytest.mark.parametrize(
    ("way", "here"), [("page", True), ("secret", True), ("", False)]
)
async def test_only_the_person_at_the_machine_is_named_as_such(
    way: str, here: bool
) -> None:
    """A guest on the network and a run have no such way."""
    context, vouchers = _context(None), _Vouchers()
    context.services[VOUCHERS_BINDING] = vouchers
    context.caller.local_way = way
    async with approval_scope(context, _params("shared"), CALL, REFERENCE)(ARGUMENTS):
        assert vouchers.asked[0][1].by_local_person is here


async def test_a_call_without_an_approval_carries_none() -> None:
    scope = approval_scope(_context(Host()), _params("files"), CALL, "")
    async with scope(ARGUMENTS) as carried:
        assert carried == ""


def test_the_approval_is_used_up_before_the_call_leaves() -> None:
    """A connector that only sees the reference relies on arbora for "once"."""
    services, runtime, _, _, leases = setup_services(
        operation(effect=Effect.DESTRUCTIVE)
    )
    preview = run(services)
    assert preview.code == "CONFIRMATION_REQUIRED"
    states: list[str] = []

    async def leaves() -> Any:
        states.extend(row["status"] for row in leases.rows.values())
        return {"value": 1}

    runtime.on_dispatch = leaves
    done = run(services, plan_ref=preview.details["plan_ref"])
    assert done.code == "OK"
    assert states and set(states) == {"consumed"}


def test_an_approval_that_can_not_be_used_up_lets_no_call_leave() -> None:
    services, runtime, _, _, leases = setup_services(
        operation(effect=Effect.DESTRUCTIVE)
    )
    preview = run(services)

    async def lost(**_fields: Any) -> Any:
        raise ConnectionError("the engine did not answer")

    leases.transition = lost
    refused = run(services, plan_ref=preview.details["plan_ref"])
    assert refused.code != "OK"
    assert not runtime.calls
