"""Lifecycle evidence and the one lifecycle step (ARBORA-OPS-R959.5)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import medulla.engine as machine
import pytest

from arbora.inventory.build import build_machines
from arbora.inventory.facts import lifecycle_facts, lifecycle_step
from tests.inventory._world import (
    HOSTS_DIGEST,
    HOSTS_YAML,
    TENANT,
    UUID_A,
    bundle,
    membership_payload,
)

UP = {
    "reachable": True,
    "ready": True,
    "health_failing": False,
    "drain_requested": False,
    "workloads_evacuated": False,
    "retire_requested": False,
}


@pytest.mark.spec("ARBORA-OPS-R959.5")
def test_each_edge_fires_from_its_evidence() -> None:
    table = (
        ("commissioned", UP, "Ready", "active"),
        ("active", {**UP, "drain_requested": True}, "Drain", "draining"),
        ("draining", {**UP, "workloads_evacuated": True}, "Drained", "maintenance"),
        ("active", {**UP, "retire_requested": True}, "Retire", "retired"),
    )
    for prior, facts, event, state in table:
        step = lifecycle_step(prior, facts, ["sha256:" + "a" * 64])
        assert (step.event, step.state, step.previous) == (event, state, prior)
        assert (
            step.edge_id
            and step.evidence_digest
            and step.evidence_digest.startswith("sha256:")
        )
    quiet = lifecycle_step("active", UP)
    assert (quiet.event, quiet.state, quiet.edge_id) == (None, "active", None)


@pytest.mark.spec("ARBORA-OPS-R959.5")
def test_cordoned_node_drains_an_active_machine() -> None:
    snapshot = bundle(
        HOSTS_DIGEST,
        prior={"alpha": "active"},
        membership=membership_payload(availability="cordoned"),
    )
    host = json.loads(machine.normalize_hosts_file(HOSTS_YAML))["hosts"][0]
    assert host["name"] == "alpha"
    facts = lifecycle_facts(host, [{"kind": "uuid", "value": UUID_A}], snapshot)
    assert facts["drain_requested"] is True
    _, built = build_machines(TENANT, HOSTS_YAML, snapshot)
    alpha = next(m for m in built if m.name == "alpha")
    assert (alpha.state, alpha.edge_id is not None) == ("draining", True)


@pytest.mark.spec("ARBORA-OPS-R959.5")
def test_a_healthy_first_seen_machine_becomes_active_in_one_build() -> None:
    _, built = build_machines(TENANT, HOSTS_YAML, bundle(HOSTS_DIGEST))
    assert {m.name: m.state for m in built} == {"alpha": "active", "beta": "active"}


def _stores_the_state(node: ast.AST) -> bool:
    """Whether ``node`` stores the ``machineLifecycleState`` property itself."""
    if isinstance(node, ast.Dict):
        return any(
            isinstance(key, ast.Constant) and key.value == "machineLifecycleState"
            for key in node.keys
        )
    if not isinstance(node, (ast.Assign, ast.AnnAssign)):
        return False
    targets: list[ast.expr] = (
        list(node.targets) if isinstance(node, ast.Assign) else [node.target]
    )
    return any(
        isinstance(sub, ast.Subscript)
        and isinstance(sub.slice, ast.Constant)
        and sub.slice.value == "machineLifecycleState"
        for target in targets
        for sub in ast.walk(target)
    )


@pytest.mark.spec("ARBORA-OPS-R959.5")
def test_no_writer_sets_a_state_outside_lifecycle_step() -> None:
    root = Path(__file__).resolve().parents[2] / "arbora" / "inventory"
    writers = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(_stores_the_state(node) for node in ast.walk(tree)):
            writers.append(path.name)
    assert writers == []  # the engine function builds that property; no file stores it
