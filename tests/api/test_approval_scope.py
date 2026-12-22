"""Which approval one connector call carries (ARBORA-FLEET-R103)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.approval_scope import PROOFS_BINDING, approval_scope
from arbora.api.invoke.plan import approval_id_for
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
