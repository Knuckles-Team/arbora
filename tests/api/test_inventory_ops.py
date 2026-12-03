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


# ----------------------------------------------------------------- inventory.build

BUILD = next(o for o in inventory.operations() if o.id == "inventory.build")


class RecordingWriter:
    def __init__(self, refuse: str | None = None) -> None:
        self.batches: list[Any] = []
        self.observations: list[Any] = []
        self.refuse = refuse

    async def write(self, records: Any) -> dict[str, int]:
        from arbora.inventory.refusal import InventoryRefused

        if self.refuse:
            raise InventoryRefused(self.refuse, {"engine_code": "SHAPE_VIOLATION"})
        self.batches.append(records.canonical_json())
        return {
            "affected": len(records.entities),
            "relationships": len(records.relationships),
        }

    async def write_observations(self, records: Any) -> dict[str, int]:
        self.observations.append(records.canonical_json())
        return {"affected": len(records.entities), "relationships": 0}


def _build_context(
    monkeypatch: pytest.MonkeyPatch, writer: Any, services: dict[str, Any] | None = None
) -> Any:
    ctx = context(
        EngineDouble(),
        monkeypatch,
        services={"inventory_ingest": writer, **(services or {})},
    )
    return ctx


def _replay_params() -> dict[str, Any]:
    import medulla.engine as machine

    from tests.inventory._world import HOSTS_YAML, bundle

    digest = str(machine.machine_hosts_digest(HOSTS_YAML))
    return {"hosts_yaml": HOSTS_YAML, "replay": bundle(digest).dump()}


@pytest.mark.spec("ARBORA-OPS-R959.6")
def test_build_params_schema_bounds_and_extra_fields() -> None:
    params = inventory.InventoryBuildParams
    ok = params.model_validate({"hosts_yaml": "x"})
    assert ok.probes == ("system", "management", "orchestrator")
    assert (ok.allow_unreachable, ok.deadline_s, ok.replay) == (False, 60, None)
    for bad in (
        {"hosts_yaml": ""},
        {"hosts_yaml": "x" * 1_048_577},
        {"hosts_yaml": "x", "probes": []},
        {"hosts_yaml": "x", "probes": ["system", "bogus"]},
        {"hosts_yaml": "x", "deadline_s": 0},
        {"hosts_yaml": "x", "deadline_s": 601},
        {"hosts_yaml": "x", "surprise": 1},
    ):
        with pytest.raises(ValueError):
            params.model_validate(bad)
    assert BUILD.verb.name == "ACT" and BUILD.effect.name == "WRITE"
    assert BUILD.scopes == {"ingest:write", "mcp:delegate"}
    assert BUILD.idempotency.name == "NATURAL" and BUILD.audit.name == "EVENT"
    assert inventory.NATIVE_IDEMPOTENCY["inventory.build"] == "medulla:SourceIngest"


@pytest.mark.spec("ARBORA-OPS-R959.6")
@pytest.mark.asyncio
async def test_build_refuses_each_code_with_its_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.inventory.test_probes import Fleet

    async def refused(
        params: dict[str, Any], writer: Any = None, fleet: Any = None
    ) -> Any:
        if fleet is not None:
            monkeypatch.setattr(inventory._common, "FleetCaller", lambda _ctx: fleet)
        ctx = _build_context(monkeypatch, writer or RecordingWriter())
        with pytest.raises(OperationRefused) as caught:
            await inventory.handle_inventory_build(ctx, params, BUILD)
        return caught.value

    bad = await refused({"hosts_yaml": "schema: hosts/v9\nhosts: []\n"})
    assert bad.code == "HOSTS_FILE_INVALID" and "reason" in bad.details
    replay = _replay_params()
    stale = await refused(
        {**replay, "hosts_yaml": replay["hosts_yaml"] + "# changed\n"}
    )
    assert (
        stale.code == "SNAPSHOT_INVALID" and stale.details["reason"] == "hosts_changed"
    )
    ingest = await refused(replay, RecordingWriter("INGEST_REFUSED"))
    assert ingest.code == "INGEST_REFUSED" and ingest.details == {
        "engine_code": "SHAPE_VIOLATION"
    }
    live = {"hosts_yaml": replay["hosts_yaml"], "deadline_s": 1}
    missing = await refused(live, fleet=Fleet(servers=set()))
    assert missing.code == "CONNECTOR_MISSING"
    down = await refused(live, fleet=Fleet(down={"alpha.example.org"}))
    assert down.code == "HOST_UNREACHABLE" and down.details == {"hosts": ["alpha"]}

    class Slow(Fleet):
        async def call(self, server: str, tool: str, arguments: dict[str, Any]) -> Any:
            import asyncio

            await asyncio.sleep(5)

    slow = await refused(live, fleet=Slow())
    assert slow.code == "TIMEOUT" and slow.details == {"deadline_s": 1}


@pytest.mark.spec("ARBORA-OPS-R959.6")
@pytest.mark.asyncio
async def test_replay_makes_no_fleet_call(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(_ctx: Any) -> Any:
        raise AssertionError("a replay build called the fleet")

    monkeypatch.setattr(inventory._common, "FleetCaller", forbidden)
    writer = RecordingWriter()
    answer = await inventory.handle_inventory_build(
        _build_context(monkeypatch, writer), _replay_params(), BUILD
    )
    assert answer["mode"] == "replay"
    assert [m["name"] for m in answer["machines"]] == ["alpha", "beta"]
    assert answer["entities"] and answer["records_digest"].startswith("sha256:")
    assert answer["snapshot"].probes and len(writer.batches) == 1
    assert answer["written"]["affected"] == answer["entities"]


@pytest.mark.spec("ARBORA-OPS-R959.10")
def test_registry_lists_both_operations_with_their_scopes() -> None:
    ops = {o.id: o for o in get_registry() if o.id.startswith("inventory.")}
    assert set(ops) == {"inventory.build", "inventory.describe"}
    assert ops["inventory.build"].scopes == {"ingest:write", "mcp:delegate"}
    assert ops["inventory.describe"].scopes == {"sparql:read"}
    from arbora.api.errors import ArboraErrorCode

    for code in (
        "HOSTS_FILE_INVALID",
        "CONNECTOR_MISSING",
        "HOST_UNREACHABLE",
        "PROBE_SHAPE_INVALID",
        "SNAPSHOT_INVALID",
        "IDENTITY_CONFLICT",
        "IDENTITY_DUPLICATE",
        "MACHINE_NOT_FOUND",
        "INGEST_REFUSED",
    ):
        assert ArboraErrorCode(code)
