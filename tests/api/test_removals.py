"""What takes stored data away waits for a person (ARBORA-OPS-R867.13)."""

from __future__ import annotations

from typing import Any

import msgpack
import pytest

from arbora.api.invoke.approval_rules import default_rules
from arbora.api.invoke.personal_acts import content_refusal
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, OpSpec
from arbora.api.registry.removals import removes_data

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.13")

#: Named by hand, so the rule for the names can not lose one of them unseen.
KNOWN = {
    "eg.graph.DropNamedGraph",
    "eg.graph.EvictBelow",
    "eg.graph.RemoveEdge",
    "eg.graph.RemoveNode",
    "eg.graph.RemoveTriples",
    "eg.ingestion.DocumentDelete",
    "eg.query.StoredQueryRetire",
    "eg.storage.KvDelete",
    "eg.storage.MediaTombstone",
}


#: How a removal asks, by its effect.
ASKED = {Effect.DESTRUCTIVE: Confirm.PLAN, Effect.ADMIN: Confirm.CONSOLE}


def _removals() -> dict[str, OpSpec]:
    """Every offered operation that takes data away, by its name."""
    named = {
        op.id: op for op in get_registry() if removes_data(op.id.rpartition(".")[2])
    }
    return {key: op for key, op in named.items() if op.effect is not Effect.READ}


def test_every_offered_removal_needs_a_plan() -> None:
    removals = _removals()
    assert removals.keys() >= KNOWN
    unasked = [
        op.id for op in removals.values() if op.confirm is not ASKED.get(op.effect)
    ]
    assert unasked == []


def test_every_offered_removal_has_an_approver_from_the_first_start() -> None:
    rules = {
        rule["approvalActionKind"] for _, rule in default_rules("t", get_registry())
    }
    assert _removals().keys() <= rules


def test_a_removal_that_could_only_time_out_is_not_offered() -> None:
    offered = {op.id for op in get_registry()}
    assert "eg.transactions.TxnAddNode" in offered
    assert not offered & {
        "eg.transactions.TxnRemoveNode",
        "eg.transactions.TxnRemoveEdge",
    }


def test_a_mark_in_the_middle_of_a_word_is_no_removal() -> None:
    assert not removes_data("RdfStageChunk") and not removes_data("Droplet")
    assert removes_data("TsDeleteSeries") and removes_data("drop_binding")


def _batch(*operations: dict[str, Any]) -> dict[str, Any]:
    return {"operations_msgpack": list(msgpack.packb(list(operations)))}


ADD = {"op": "add_node", "id": "a", "properties": {"op": "remove_node"}}
GONE = {"op": "remove_node", "id": "a"}


@pytest.mark.parametrize(
    ("op_id", "params", "named"),
    [
        ("eg.query.EdgeIndex", {"op": {"op": "drop"}}, "drop"),
        ("eg.storage.AgentLibrary", {"op": {"op": "retire"}}, "retire"),
        ("eg.ingestion.DashboardAsset", {"op": {"op": "delete"}}, "delete"),
        ("eg.ingestion.SemanticIndex", {"op": {"op": "drop_binding"}}, "drop_binding"),
        ("eg.transactions.BatchUpdate", _batch(ADD, GONE), "remove_node"),
        ("eg.transactions.BatchUpdate", {"operations_msgpack": [193]}, "remove"),
        (
            "eg.transactions.MultiGraphBatchUpdate",
            {"batches_msgpack": list(msgpack.packb([["g", [ADD, GONE]]]))},
            "remove_node",
        ),
        (
            "eg.cluster.BranchWrite",
            {"mutation": {"method": "RemoveNode", "params": {"node_id": "a"}}},
            "RemoveNode",
        ),
    ],
)
def test_a_removal_inside_another_method_is_refused(
    op_id: str, params: dict[str, Any], named: str
) -> None:
    refused = content_refusal(op_id, params, get_registry())
    assert refused is not None and refused.code == "POLICY_DENIED"
    assert refused.details == {"reason": "direct_call_required", "method": named}


@pytest.mark.parametrize(
    ("op_id", "params"),
    [
        ("eg.query.EdgeIndex", {"op": {"op": "define"}}),
        ("eg.transactions.BatchUpdate", _batch(ADD)),
        ("eg.graph.RemoveNode", {"node_id": "a"}),
        ("memory.delete", {"key": "a"}),
    ],
)
def test_what_removes_nothing_unseen_runs_as_before(
    op_id: str, params: dict[str, Any]
) -> None:
    assert content_refusal(op_id, params, get_registry()) is None
