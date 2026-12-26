"""The engine's own client can read every request body that arbora builds (ARBORA-OPS-R931.2)."""

from __future__ import annotations

import contextlib
import importlib
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest
from medulla.client import _canonical_method_body

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import engine_calls, lifecycle
from arbora.api.ops.registry_factory import get_registry
from tests._engine_bodies import require_body

pytestmark = pytest.mark.spec("ARBORA-OPS-R931.2")

DIGEST = "0" * 64


class _Sent(Exception):
    """The body reached the engine client and the client could read it."""


@pytest.fixture(autouse=True)
def _codec(monkeypatch: pytest.MonkeyPatch) -> None:
    """Encode each request as the installed client does, and stop there."""

    async def send(_client: Any, method: str, params: Any, *_a: Any, **_k: Any) -> Any:
        require_body(_canonical_method_body, method, params)
        raise _Sent(method)

    async def graph(_context: Any) -> str:
        return "graph"

    monkeypatch.setattr("medulla.generated.send_by_id", send)
    monkeypatch.setattr(engine_calls, "caller_graph", graph)
    monkeypatch.setattr(lifecycle, "caller_dispatch_graph", graph)


def _context() -> Any:
    caller = SimpleNamespace(
        tenant="acme",
        principal="person:one",
        engine_claims=MappingProxyType({}),
        effective_scopes=frozenset(),
    )
    return SimpleNamespace(
        caller=caller,
        client=SimpleNamespace(
            use_verified_context=lambda _claims: contextlib.nullcontext()
        ),
        services={},
        idempotency_key="key",
        service_identity=False,
    )


async def _run(op_id: str, params: dict[str, Any]) -> None:
    op: Any = get_registry().get(op_id)
    module, _, name = op.binding.handler.rpartition(".")
    handler = getattr(importlib.import_module(module), name)
    checked = op.params.model_validate(params).model_dump(mode="json")
    await handler(_context(), checked, op)


@pytest.mark.parametrize(
    ("op_id", "params"),
    [
        (
            "code.explanations.get",
            {"query_digest": DIGEST, "repository_revision": "abc"},
        ),
        ("code.explanations.notes", {"query_digest": DIGEST}),
        ("config.layers.get", {}),
        ("design.artifacts.get", {"artifact_ref": "artifact:1"}),
        ("spec.status", {"repo": "shop", "rev": "abc"}),
        (
            "source.revert",
            {"repository": "shop", "branch": "main", "changeset": DIGEST},
        ),
        (
            "evolution.proposals.decide",
            {
                "proposal_id": "revision:1",
                "proposal_digest": DIGEST,
                "decision": "approve",
                "reason": "measured",
            },
        ),
        (
            "defect.file",
            {
                "repo": "shop",
                "intake": "incident",
                "title": "slow",
                "source_record_id": "r1",
                "observed_at": 1,
                "text": "slow",
            },
        ),
        (
            "defect.transition",
            {"repo": "shop", "defect_id": "defect:1", "to": "fixing"},
        ),
        ("report.supply_chain_impact", {"class_roots": ["Supplier"]}),
    ],
)
async def test_the_client_reads_the_body(op_id: str, params: dict[str, Any]) -> None:
    with pytest.raises(_Sent):
        await _run(op_id, params)


async def test_the_operator_audit_read_names_a_chain_of_the_engine() -> None:
    from arbora.api.invoke.eg_audit import ProcessAudit
    from arbora.api.ops.operator_audit import EngineOperatorAudit

    def never(*_: Any) -> Any:
        raise AssertionError("a read goes as its caller, not as the process")

    audit = EngineOperatorAudit(ProcessAudit(client_factory=never, claims=never))
    with pytest.raises(_Sent):
        await audit.read(_context(), request_id="request-1")


@pytest.mark.parametrize(
    ("op_id", "params"),
    [
        ("skills.canary.decide", {"request": {}}),
        ("skills.tier.promote", {"request": {}}),
        ("skills.ablation.record", {"record": {}}),
        ("skills.eval.calibrate", {"skill_ref": "skill:1", "calibration": {}}),
        ("agents.certify", {"request": {"unknown": 1}}),
    ],
)
async def test_a_body_of_the_caller_that_cannot_be_read_is_the_callers_mistake(
    op_id: str, params: dict[str, Any]
) -> None:
    with pytest.raises(OperationRefused) as refused:
        await _run(op_id, params)
    assert refused.value.code == "INVALID_ARGUMENT"
    assert "field" in refused.value.details["reason"]


async def test_another_fault_is_not_the_callers_mistake() -> None:
    with pytest.raises(ValueError, match="answer"), engine_calls.caller_body():
        raise ValueError("the engine answer is no JSON")


def test_an_operation_that_the_engine_cannot_serve_yet_is_not_offered() -> None:
    offered = {op.id for op in get_registry()}
    waiting = {"loops.status", "loops.run", "loops.pause", "defect.triage"}
    assert not offered & (waiting | {"revision.promote", "revision.rollback"})
