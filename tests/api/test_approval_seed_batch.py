"""The approval seed writes every rule and marker in one engine batch (ARBORA-OPS-R918.8.1)."""

from __future__ import annotations

import asyncio
from typing import Any

import msgpack
import pytest

from arbora.api.invoke.approval_rules import default_rules, seed_default_rules
from arbora.api.ops.registry_factory import get_registry

_TENANT = "t1"


class _Store:
    """The engine methods the seed uses; every write is recorded as one engine call."""

    def __init__(self, *, refuse_batch: bool = False) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.writes: list[str] = []
        self.refuse_batch = refuse_batch

    async def send(self, method: str, params: dict[str, Any]) -> Any:
        if method == "GetNodePropertiesBatch":
            return [[i, self.nodes.get(i)] for i in params["node_ids"]]
        if method == "ApprovalGateResolve":
            return {"gate": "unresolved"}
        if method == "BatchUpdate":
            return self._batch(msgpack.unpackb(params["operations_msgpack"], raw=False))
        self.writes.append(method)
        raise AssertionError(method)

    def _batch(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        self.writes.append("BatchUpdate")
        if self.refuse_batch:
            raise RuntimeError("the engine refused the batch")
        for op in operations:
            self.nodes[op["id"]] = dict(op["properties"])
        return {"errors": []}


def _seed(store: _Store) -> dict[str, Any]:
    return asyncio.run(seed_default_rules(store.send, _TENANT, list(get_registry())))


@pytest.mark.spec("ARBORA-OPS-R918.8.1")
def test_a_fresh_store_seeds_every_rule_and_marker_in_one_batch() -> None:
    store = _Store()
    rules = default_rules(_TENANT, list(get_registry()))
    answer = _seed(store)
    assert answer == {
        "seeded": True,
        "written": len(rules),
        "kept": 0,
        "retry": False,
    }
    assert store.writes == ["BatchUpdate"]
    kinds = [n["type"] for n in store.nodes.values()]
    assert kinds.count("ApprovalRule") == kinds.count("ApprovalRuleSeed") == len(rules)


@pytest.mark.spec("ARBORA-OPS-R918.8.1")
def test_a_rerun_writes_nothing() -> None:
    store = _Store()
    _seed(store)
    store.writes.clear()
    again = _seed(store)
    assert again == {"seeded": True, "written": 0, "kept": 0, "retry": False}
    assert store.writes == []


@pytest.mark.spec("ARBORA-OPS-R918.8.1")
def test_a_failed_batch_leaves_no_rule_and_no_marker(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = _Store(refuse_batch=True)
    answer = _seed(store)
    assert answer == {"seeded": False, "written": 0, "kept": 0, "retry": True}
    assert store.nodes == {}
    assert any(r.levelname == "ERROR" for r in caplog.records)
    store.refuse_batch = False
    assert _seed(store)["seeded"] is True
    assert store.nodes
