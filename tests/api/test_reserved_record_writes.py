"""No caller forges an approval record through a generic engine write (ARBORA-OPS-R070).

Receipts, confirmations, re-authentication, spent marks, playbook runs and approval rules
are ordinary graph nodes. A caller with general graph write must not create or change
them through any engine write, so the refusal is made where every engine write passes.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.invoke.executor import BoundOperationRuntime
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.reserved_writes import reserved_write_refusal

AGENT = SimpleNamespace(
    principal_kind="agent", delegated=False, credential_kind="bearer"
)
PERSON = SimpleNamespace(
    principal_kind="human", delegated=False, credential_kind="session"
)
DELEGATED = SimpleNamespace(
    principal_kind="human", delegated=True, credential_kind="session"
)


def _pack(label: str) -> list[int]:
    return list(msgpack.packb({"type": label, "node_type": label}))


FORGERIES = {
    "receipt-add": {"node_id": "n", "properties_msgpack": _pack("ApprovalReceipt")},
    "confirmation-by-id": {
        "node_id": "order-confirmation:t:p1",
        "properties_msgpack": _pack("Thing"),
    },
    "reauth": {"node_id": "x", "properties_msgpack": _pack("ApprovalReauth")},
    "spent": {"node_id": "approval-spent:lease-1", "properties_msgpack": _pack("X")},
    "playbook-run": {"node_id": "x", "properties_msgpack": _pack("PlaybookRun")},
    "batch": {
        "operations_msgpack": list(
            msgpack.packb(
                [{"op": "add_node", "properties": {"type": "ApprovalReceipt"}}]
            )
        )
    },
    "uql-text": {"query": "CREATE (n:approvalreceipt {status: 'ready'})"},
    "sparql-update": {"query": "INSERT DATA { <urn:x> a <urn:ns#OrderConfirmation> }"},
    "nested-bytes": {"payload": {"inner": [{"blob": bytes(_pack("PlaybookRun"))}]}},
}


@pytest.mark.spec("ARBORA-OPS-R070")
@pytest.mark.parametrize("name", sorted(FORGERIES))
@pytest.mark.parametrize("caller", [AGENT, PERSON], ids=["agent", "person"])
def test_no_caller_writes_a_receipt_or_run_record(name: str, caller: Any) -> None:
    assert reserved_write_refusal(FORGERIES[name], caller) is not None


RULE = {
    "node_id": "r",
    "properties_msgpack": _pack("ApprovalRule"),
}


@pytest.mark.spec("ARBORA-OPS-R070")
def test_an_approval_rule_is_written_by_an_undelegated_person_only() -> None:
    assert reserved_write_refusal(RULE, AGENT) is not None
    assert reserved_write_refusal(RULE, DELEGATED) is not None
    assert reserved_write_refusal(RULE, SimpleNamespace()) is not None
    assert reserved_write_refusal(RULE, PERSON) is None


@pytest.mark.spec("ARBORA-OPS-R070")
def test_an_ordinary_write_is_not_refused() -> None:
    ordinary = {"node_id": "n1", "properties_msgpack": _pack("Note")}
    assert reserved_write_refusal(ordinary, AGENT) is None


def _dispatch(effect: str, params: dict[str, Any], caller: Any) -> None:
    op = SimpleNamespace(effect=effect)
    BoundOperationRuntime._refuse_reserved_write(  # the chokepoint of every engine write
        op, params, SimpleNamespace(caller=caller)
    )


@pytest.mark.spec("ARBORA-OPS-R070")
def test_every_engine_write_is_checked_at_the_dispatch_chokepoint() -> None:
    for effect in ("write", "destructive", "admin"):
        with pytest.raises(OperationRefused) as refused:
            _dispatch(effect, FORGERIES["receipt-add"], AGENT)
        assert refused.value.code == "POLICY_DENIED"
    _dispatch("read", {"query": "MATCH (n:ApprovalReceipt) RETURN n"}, AGENT)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070")
async def test_a_forged_engine_write_never_reaches_the_engine() -> None:
    reached: list[Any] = []

    async def engine(binding: Any, params: Any, context: Any) -> str:
        reached.append(params)
        return "done"

    runtime = object.__new__(BoundOperationRuntime)
    runtime._eg_dispatch = engine  # type: ignore[misc]
    op = SimpleNamespace(
        id="eg.graph.AddNode", effect="write", binding=SimpleNamespace(kind="eg")
    )
    context = SimpleNamespace(caller=AGENT)
    with pytest.raises(OperationRefused):
        await runtime.dispatch(op, FORGERIES["receipt-add"], context)
    assert reached == []
    ordinary = {"node_id": "n1", "properties_msgpack": _pack("Note")}
    assert await runtime.dispatch(op, ordinary, context) == "done"
