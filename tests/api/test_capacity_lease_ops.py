"""The six served build-slot lease operations, over the served app (ARBORA-CAPACITY-R754.1, .2).

The engine is a recorded double. Its replies and refusals are the vectors the engine side
asserts (``tests/api/vectors/capacity_lease_wire.json``, recorded from the engine's own
wire vectors with the holder text replaced). Arbora holds no lease state: every answer is
the engine's, and every engine request is built from the verified caller.
"""

# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from arbora.api.contracts.provisioning import opaque_principal
from arbora.api.errors import EngineRefusal
from arbora.api.ops import capacity_lease
from arbora.api.ops.engine_calls import refusal_code
from arbora.api.registry import Confirm, Registry
from arbora.security.actor_context import ActorType
from tests.api._loopback_engine import Loopback, loopback  # noqa: E402,F401
from tests.test_served_operation_api import served  # noqa: E402,F401

VECTORS = json.loads(
    (Path(__file__).parent / "vectors" / "capacity_lease_wire.json").read_text()
)
HOLDER = "principal:sha256:HOLDER"
WORKER_SCOPES = ("capacity:lease", "work:read")
ADMINISTRATOR_SCOPES = ("work:read", "ops:read", "ops:admin")
PROCESS_SCOPES = {"CapacityStatus": "capacity:read", "RevokeCapacity": "capacity:admin"}
OPS = {
    "AcquireCapacity": "capacity.lease.request",
    "StartCapacity": "capacity.lease.start",
    "RenewCapacity": "capacity.lease.renew",
    "ReleaseCapacity": "capacity.lease.release",
    "RevokeCapacity": "capacity.lease.revoke",
    "CapacityStatus": "capacity.lease.get",
}


def _params(vector: dict[str, Any]) -> dict[str, Any]:
    """The served params a recorded engine request corresponds to."""
    sent = vector["request"]["params"]["request"]
    name = vector["name"]
    if name == "AcquireCapacity":
        return {
            "cell_id": sent["demands"][0]["cell_id"],
            "priority": sent["priority"],
            "work_item_id": sent["work_item_id"],
            "ttl_ms": sent["ttl_ms"],
        }
    if name in {"StartCapacity", "RenewCapacity", "ReleaseCapacity"}:
        return {**sent["leases"][0], "ttl_ms": sent["ttl_ms"]}
    if name == "RevokeCapacity":
        return {"lease_id": sent["lease_id"], "reason": sent["reason"]}
    return {"lease_id": sent["lease_id"]}


def _serve(loopback: Loopback, answers: dict[str, Any]) -> None:
    """Serve the engine methods: a value is the recorded reply, an error is a refusal."""

    def answer(method: str) -> Any:
        def handler(params: dict[str, Any], _principal: str) -> Any:
            reply = answers[method]
            if isinstance(reply, EngineRefusal):
                raise reply
            return reply

        return handler

    loopback.serve_unreleased({m: answer(m) for m in answers})
    _as_worker(loopback)


def _as_worker(loopback: Loopback) -> None:
    loopback.caller_type = ActorType.AUTOMATED_SERVICE
    loopback.serve({}, *WORKER_SCOPES)


def _as_administrator(loopback: Loopback) -> None:
    loopback.caller_type = ActorType.HUMAN
    loopback.serve({}, *ADMINISTRATOR_SCOPES)


def _sign_in_for(loopback: Loopback, method: str) -> None:
    """The methods that arbora sends as itself need an administrator before it."""
    if method in PROCESS_SCOPES:
        _as_administrator(loopback)


def _call(loopback: Loopback, vector: dict[str, Any]) -> Any:
    op = OPS[vector["name"]]
    params, key = _params(vector), "key-" + vector["name"].lower()
    if vector["name"] == "RevokeCapacity":
        return loopback.confirmed(op, params, key)
    return loopback.call(op, params, key)


def _replay_methods(loopback: Loopback, answers: dict[str, Any]) -> None:
    """Each recorded reply reaches the caller with the engine's lease unchanged."""
    _serve(loopback, answers)
    for vector in VECTORS["methods"]:
        if vector["reply"] is not answers[vector["name"]]:
            continue  # the queued acquire is replayed separately
        loopback.engine_calls.clear()
        _sign_in_for(loopback, vector["name"])
        reply = _call(loopback, vector)
        assert reply.status_code == 200, reply.text
        value = Loopback.value(reply)
        engine_method, sent, _ = loopback.engine_calls[-1]
        assert engine_method == vector["name"]
        # The wire shape the engine's own vector records: no field added or dropped.
        assert set(sent["request"]) == set(vector["request"]["params"]["request"])
        assert value["lease"]["lease_id"] == "lease-lane-1"
        if vector["name"] != "CapacityStatus":
            expected = answers[vector["name"]]["leases"][0]["state"]
            assert value["lease"]["state"] == expected


def _replay_refusals(loopback: Loopback) -> None:
    """Each emitted engine refusal reaches the caller with its own code."""
    for refusal in VECTORS["refusals"]:
        if refusal.get("emitted") is False or refusal["code"] == "ACCESS_DENIED":
            continue  # not emitted, or refused before the engine (R754.2)
        method = refusal["method"]
        vector = next(v for v in VECTORS["methods"] if v["name"] == method)
        code = refusal_code(refusal["code"], refusal["error"])
        _serve(loopback, {method: EngineRefusal(code)})
        _sign_in_for(loopback, vector["name"])
        reply = _call(loopback, vector)
        assert reply.json()["error"]["code"] == refusal["code"], reply.text


@pytest.mark.spec("ARBORA-CAPACITY-R754.1")
def test_six_lease_operations_are_registered_and_pass_engine_refusals_through(
    loopback: Loopback,
) -> None:
    registry = Registry(capacity_lease.operations())
    assert sorted(op.id for op in registry) == sorted(OPS.values())
    assert registry["capacity.lease.request"].scopes == {"capacity:lease"}
    assert registry["capacity.lease.get"].scopes == {"work:read"}
    assert registry["capacity.lease.revoke"].scopes == {"ops:admin"}
    assert registry["capacity.lease.revoke"].confirm is Confirm.PLAN
    from arbora.api.ops.registry_factory import get_registry

    assert set(OPS.values()) <= {op.id for op in get_registry()}

    answers = {v["name"]: v["reply"] for v in VECTORS["methods"][::-1]}
    _replay_methods(loopback, answers)
    queued = VECTORS["methods"][1]
    _serve(loopback, {"AcquireCapacity": queued["reply"]})
    value = Loopback.value(_call(loopback, queued))
    assert (value["lease"]["state"], value["queue_position"]) == ("queued", 1)
    _replay_refusals(loopback)


@pytest.mark.spec("ARBORA-CAPACITY-R754.2")
def test_holder_digest_comes_from_the_verified_caller(loopback: Loopback) -> None:
    renew = next(v for v in VECTORS["methods"] if v["name"] == "RenewCapacity")
    _serve(loopback, {"RenewCapacity": renew["reply"]})
    served_params = _params(renew)

    # A request that names a holder, a tenant or a digest is refused as an unknown field.
    for field in ("actor_digest", "owner_digest", "tenant_ref"):
        forged = loopback.call(
            "capacity.lease.renew", {**served_params, field: HOLDER}, "key-forged"
        )
        assert forged.status_code == 400, forged.text
    assert loopback.engine_calls == []

    # The engine request carries the digest of the verified caller and its tenant.
    ok = loopback.call("capacity.lease.renew", served_params, "key-owner")
    assert ok.status_code == 200, ok.text
    _, sent, principal = loopback.engine_calls[-1]
    assert sent["request"]["owner_digest"] == opaque_principal(principal)
    assert sent["request"]["tenant_ref"]

    # Renewing another holder's lease is the engine's own refusal, passed through.
    refused = next(r for r in VECTORS["refusals"] if r.get("reason") == "guard_failed")
    _serve(loopback, {"ReleaseCapacity": EngineRefusal(refused["code"])})
    release = next(v for v in VECTORS["methods"] if v["name"] == "ReleaseCapacity")
    reply = _call(loopback, release)
    assert reply.json()["error"]["code"] == "TRANSITION_REFUSED"

    # A caller without the scope is refused before any engine call.
    loopback.engine_calls.clear()
    _as_worker(loopback)
    loopback.serve({})
    denied = loopback.call("capacity.lease.renew", served_params, "key-denied")
    assert denied.status_code in {401, 403}, denied.text
    assert loopback.engine_calls == []


@pytest.mark.spec("ARBORA-CAPACITY-R754.2")
def test_a_step_on_a_lease_that_does_not_exist_says_so(loopback: Loopback) -> None:
    """The engine has no name for it; a lease of somebody else answers the same."""
    release = next(v for v in VECTORS["methods"] if v["name"] == "ReleaseCapacity")
    status = next(v for v in VECTORS["methods"] if v["name"] == "CapacityStatus")
    fault = EngineRefusal("INTERNAL")
    for found in ({**status["reply"], "leases": []}, status["reply"]):
        _serve(loopback, {"ReleaseCapacity": fault, "CapacityStatus": found})
        reply = _call(loopback, release)
        assert reply.json()["error"]["code"] == "NOT_FOUND", reply.text


@pytest.mark.spec("ARBORA-CAPACITY-R754.2")
def test_a_request_for_a_cell_that_does_not_exist_says_so(loopback: Loopback) -> None:
    acquire = next(v for v in VECTORS["methods"] if v["name"] == "AcquireCapacity")
    fault = EngineRefusal("INTERNAL")
    for cells, code in (([], "NOT_FOUND"), ([{"cell_id": "a"}], "INTERNAL")):
        _serve(loopback, {"AcquireCapacity": fault, "CapacityStatus": {"cells": cells}})
        reply = _call(loopback, acquire)
        assert reply.json()["error"]["code"] == code, reply.text


def _lease_of(principal: str) -> dict[str, Any]:
    status = next(v for v in VECTORS["methods"] if v["name"] == "CapacityStatus")
    reply = json.loads(json.dumps(status["reply"]))
    reply["leases"][0]["actor_digest"] = opaque_principal(principal)
    return reply


@pytest.mark.spec("ARBORA-CAPACITY-R754.2")
def test_a_holder_reads_its_own_lease_and_an_administrator_every_lease(
    loopback: Loopback,
) -> None:
    params = {"lease_id": "lease-lane-1"}
    _serve(loopback, {"CapacityStatus": _lease_of("person:one")})
    own = loopback.call("capacity.lease.get", params, "key-own")
    assert own.status_code == 200, own.text
    assert loopback.process_scopes == [("CapacityStatus", "capacity:read")]

    # Another holder's lease answers like an absent one, except to an administrator.
    _serve(loopback, {"CapacityStatus": _lease_of("person:two")})
    foreign = loopback.call("capacity.lease.get", params, "key-foreign")
    assert foreign.json()["error"]["code"] == "NOT_FOUND", foreign.text
    _as_administrator(loopback)
    seen = loopback.call("capacity.lease.get", params, "key-administrator")
    assert seen.status_code == 200, seen.text


@pytest.mark.spec("ARBORA-CAPACITY-R754.2")
def test_arbora_uses_its_own_right_only_after_the_callers_was_checked(
    loopback: Loopback,
) -> None:
    revoke = next(v for v in VECTORS["methods"] if v["name"] == "RevokeCapacity")
    params = _params(revoke)

    def refused(key: str) -> str:
        return loopback.call("capacity.lease.revoke", params, key).json()["error"][
            "code"
        ]

    _serve(loopback, {"RevokeCapacity": revoke["reply"]})
    # A person without the administrator's right, and a service that holds it.
    loopback.caller_type = ActorType.HUMAN
    loopback.serve({}, "capacity:admin", "ops:read")
    assert refused("key-person") == "SCOPE_REQUIRED"
    loopback.caller_type = ActorType.AUTOMATED_SERVICE
    loopback.serve({}, *ADMINISTRATOR_SCOPES)
    assert refused("key-service") == "PRINCIPAL_NOT_ALLOWED"
    assert (loopback.engine_calls, loopback.process_scopes) == ([], [])

    _sign_in_for(loopback, revoke["name"])
    reply = _call(loopback, revoke)
    assert reply.status_code == 200, reply.text
    assert loopback.process_scopes == [("RevokeCapacity", "capacity:admin")]


@pytest.mark.spec("ARBORA-CAPACITY-R754.2")
def test_the_steps_of_a_worker_are_not_offered_to_a_person(loopback: Loopback) -> None:
    renew = next(v for v in VECTORS["methods"] if v["name"] == "RenewCapacity")
    _serve(loopback, {"RenewCapacity": renew["reply"]})
    loopback.caller_type = ActorType.HUMAN
    loopback.serve({}, *WORKER_SCOPES)
    reply = _call(loopback, renew)
    assert reply.json()["error"]["code"] == "PRINCIPAL_NOT_ALLOWED"
    assert loopback.engine_calls == []


@pytest.mark.spec("ARBORA-OPS-R931")
def test_the_offered_priorities_are_those_of_the_engine() -> None:
    from typing import get_args

    from medulla.generated._shared import LeasePriority

    from arbora.api.contracts import capacity_lease as contract

    assert set(get_args(contract.LeasePriority)) == {p.value for p in LeasePriority}
