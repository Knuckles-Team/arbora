"""An operator's rule holds a method also inside another one (ARBORA-OPS-R918.2)."""

from __future__ import annotations

from typing import Any

import pytest
from test_invoke_contract import caller, engine_gate, operation, run, setup_services

from arbora.api.errors import _policy_details
from arbora.api.invoke.gate_class import DefaultsMissing, no_engine_answer
from arbora.api.invoke.personal_acts import CARRIERS
from arbora.api.ops._common import Params
from arbora.api.ops.registry_factory import served_registry
from arbora.api.registry import Registry

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.2")
RULED = "eg.graph.AddEdge"
EDGE = {"method": "AddEdge", "params": {"source": "a", "target": "b"}}
NODE = {"method": "CreateNodeIfAbsent", "params": {"node_id": "n1"}}


class Given(Params):
    """The fields that lead to what a carrier holds."""

    mutation: dict[str, Any] | None = None
    envelope: dict[str, Any] | None = None
    envelopes: list[Any] | None = None
    draft: dict[str, Any] | None = None
    drafts: list[Any] | None = None


def _inside(carrier: str, method: Any) -> dict[str, Any]:
    """``method`` as the last thing that ``carrier`` holds."""
    field = CARRIERS[carrier]
    if field == "mutation":
        return {field: method}

    def one(*methods: Any) -> dict[str, Any]:
        return {"mutation": {"operations": [{"method": each} for each in methods]}}

    if field.endswith("s"):
        return {field: [one(NODE), one(NODE, method)]}
    return {field: one(NODE, method)}


def _sent(carrier: str, method: Any, rule: Any, **more: Any) -> tuple[Any, list[int]]:
    """The answer of the pipeline, and whether anything reached the engine."""
    names = (carrier, RULED, "eg.graph.CreateNodeIfAbsent")
    ops = [operation(id=name, params=Given) for name in names]

    async def allow(*_asked: Any) -> str:
        return "allow"

    services, runtime, *_rest = setup_services(
        registry=Registry(ops),
        autonomy=allow,
        gate_reader=rule,
        external_effect_operations=frozenset({carrier}),
    )
    done: list[int] = []

    async def goes() -> dict[str, Any]:
        done.append(1)
        return {}

    runtime.on_dispatch = goes
    params = _inside(carrier, method)
    asked = {"supplied": caller(principal_kind="human"), "idempotency_key": "k1"}
    return run(services, op_id=carrier, params=params, **asked, **more), done


async def _only_edges(name: str, tenant: str) -> Any:
    return await (engine_gate if name == RULED else no_engine_answer)(name, tenant)


def test_every_carrier_is_served() -> None:
    assert set(CARRIERS) <= {op.id for op in served_registry()}


@pytest.mark.parametrize("carrier", sorted(CARRIERS))
@pytest.mark.parametrize("more", [{}, {"require_plan": True}])
def test_a_rule_holds_the_method_inside_every_carrier(carrier: str, more: Any) -> None:
    answer, done = _sent(carrier, EDGE, _only_edges, **more)
    assert answer.code == "POLICY_DENIED" and not done
    told = {"reason": "direct_call_required", "method": "AddEdge"}
    assert dict(answer.details) == _policy_details(answer.details) == told


@pytest.mark.parametrize("carrier", sorted(CARRIERS))
def test_a_method_without_a_rule_goes_on_inside(carrier: str) -> None:
    async def not_seeded(name: str, _tenant: str) -> Any:
        raise DefaultsMissing(name)

    for rule in (_only_edges, not_seeded):
        answer, done = _sent(carrier, NODE, rule)
        assert done == [1], answer


@pytest.mark.parametrize("carrier", sorted(CARRIERS))
def test_an_unreadable_rule_holds_the_method_inside(carrier: str) -> None:
    async def broken(name: str, tenant: str) -> Any:
        if name == RULED:
            raise RuntimeError("the engine is away")
        return await no_engine_answer(name, tenant)

    answer, done = _sent(carrier, EDGE, broken)
    assert answer.code == "UNAVAILABLE" and not done
    assert answer.details["reason"] == "approval rule unavailable"


@pytest.mark.parametrize("carrier", sorted(CARRIERS))
@pytest.mark.parametrize("held", [None, {"params": {}}])
def test_a_method_that_nobody_can_read_is_not_sent(carrier: str, held: Any) -> None:
    answer, done = _sent(carrier, held, no_engine_answer)
    assert answer.code == "UNAVAILABLE" and not done
    assert answer.details["reason"] == "carried method unreadable"
