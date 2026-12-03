"""Served inventory operations (ARBORA-OPS-R959.11)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import inventory
from arbora.api.ops.registry_factory import get_registry
from arbora.inventory.describe import MACHINE_FACTS_QUERY
from tests.api._lane_double import EngineDouble, context
from tests.fixtures.inventory.alpha_rows import CORE, MACHINE, alpha_rows

OP = inventory.operations()[0]
GOLDEN = "tests/fixtures/inventory/golden/describe-alpha.md"


def _term(value: Any, *, predicate: bool = False) -> str:
    if isinstance(value, int):
        return f'"{value}"^^<http://www.w3.org/2001/XMLSchema#integer>'
    if predicate or str(value).startswith("urn:"):
        return f"<{value}>"
    return f'"{value}"'


def _answer() -> dict[str, Any]:
    rows = [[_term(s), _term(p, predicate=True), _term(o)] for s, p, o in alpha_rows()]
    return {"vars": ["s", "p", "o"], "rows": rows, "proofs": []}


def _sparql_serves(monkeypatch: pytest.MonkeyPatch) -> None:
    import medulla.generated as generated

    monkeypatch.setattr(
        generated, "METHOD_IDS", frozenset(generated.METHOD_IDS) | {"Sparql"}
    )

    async def send(client: Any, method: str, params: Any, graph: str, **keywords: Any):
        return await client._send(method, params, graph, **keywords)

    monkeypatch.setattr(generated, "send_by_id", send)


@pytest.mark.spec("ARBORA-OPS-R959.11")
@pytest.mark.asyncio
async def test_describe_sends_one_validated_query_and_renders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sparql_serves(monkeypatch)
    client = EngineDouble(Sparql=_answer())
    ctx = context(client, monkeypatch)
    by_name = await inventory.handle_inventory_describe(ctx, {"machine": "alpha"}, OP)
    assert len(client.sent) == 1
    method, sent, graph, _ = client.sent[0]
    assert method == "Sparql" and graph == "tenant-content"
    assert sent["query"] == MACHINE_FACTS_QUERY.format(
        selector='?m core:machineName "alpha"'
    )
    assert f"<{CORE}>" in sent["query"] and "core:observes" in sent["query"]
    assert by_name["machine_iri"] == MACHINE and by_name["name"] == "alpha"
    with open(GOLDEN, encoding="utf-8") as golden:
        assert by_name["markdown"] == golden.read()
    assert by_name["facts_digest"].startswith("sha256:")
    assert len(by_name["facts_digest"]) == len("sha256:") + 64
    # An IRI selects by IRI; the same rows give the same digest.
    by_iri = await inventory.handle_inventory_describe(ctx, {"machine": MACHINE}, OP)
    assert client.sent[1][1]["query"] == MACHINE_FACTS_QUERY.format(
        selector=f"FILTER(?m = <{MACHINE}>)"
    )
    assert by_iri["facts_digest"] == by_name["facts_digest"]


@pytest.mark.spec("ARBORA-OPS-R959.11")
@pytest.mark.asyncio
async def test_describe_refuses_unknown_machine_and_bad_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sparql_serves(monkeypatch)
    client = EngineDouble(Sparql={"vars": ["s", "p", "o"], "rows": [], "proofs": []})
    ctx = context(client, monkeypatch)
    with pytest.raises(OperationRefused) as unknown:
        await inventory.handle_inventory_describe(ctx, {"machine": "ghost"}, OP)
    assert unknown.value.code == "MACHINE_NOT_FOUND"
    assert len(client.sent) == 1
    for bad in (
        'alpha" } UNION { ?s ?p ?o',
        "Alpha",
        "-alpha",
        "a" * 64,
        "urn:machine:uuid:XYZ",
        "urn:machine:vm:" + "0" * 32,
        "",
    ):
        with pytest.raises(OperationRefused) as refused:
            await inventory.handle_inventory_describe(ctx, {"machine": bad}, OP)
        assert refused.value.code == "INVALID_ARGUMENT"
        with pytest.raises(ValueError):
            inventory.InventoryDescribeParams.model_validate({"machine": bad})
    assert len(client.sent) == 1  # no refused value reached the engine
    malformed = EngineDouble(Sparql={"vars": [], "rows": [["a"]]})
    with pytest.raises(OperationRefused) as unavailable:
        await inventory.handle_inventory_describe(
            context(malformed, monkeypatch), {"machine": "alpha"}, OP
        )
    assert unavailable.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R959.11")
def test_registry_lists_the_describe_operation_with_its_scope() -> None:
    op = next(o for o in get_registry() if o.id == "inventory.describe")
    assert op.scopes == {"sparql:read"} and op.effect.name == "READ"
    assert op.verb.name == "ASK"
