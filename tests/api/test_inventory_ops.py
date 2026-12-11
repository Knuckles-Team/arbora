"""Served inventory operations (ARBORA-OPS-R959.11, ARBORA-DEPLOY-R604.4)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import inventory
from arbora.api.ops.registry_factory import get_registry
from arbora.inventory.describe import MACHINE_FACTS_QUERY
from tests.api._lane_double import EngineDouble, context

OP = inventory.operations()[0]
FIXTURES = Path(__file__).parent.parent / "fixtures" / "inventory"
GOLDEN = FIXTURES / "golden" / "describe-alpha.md"
CORE = "https://knuckles-team.github.io/ontology/core#"
MACHINE = "urn:machine:uuid:00000000000000000000000000000001"


def _term(value: Any, *, predicate: bool = False) -> str:
    """One recorded value as the SPARQL result term the engine returns."""
    if isinstance(value, int):
        return f'"{value}"^^<http://www.w3.org/2001/XMLSchema#integer>'
    if predicate or str(value).startswith(("urn:", "http")):
        return f"<{value}>"
    return f'"{value}"'


def _answer() -> dict[str, Any]:
    recorded = json.loads((FIXTURES / "describe-alpha-rows.json").read_text("utf-8"))
    rows = [
        [_term(r["s"]), _term(r["p"], predicate=True), _term(r["o"])] for r in recorded
    ]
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
    assert by_name["markdown"] == GOLDEN.read_text("utf-8")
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


# --------------------------------------------------------------------------- #
# ARBORA-DEPLOY-R604.4: the served endpoint check and transition operations
# --------------------------------------------------------------------------- #

from arbora.api.registry import AuditClass, Confirm, Effect, Idempotency  # noqa: E402
from arbora.core.service_endpoints import inventory_digest  # noqa: E402
from tests.api import _inventory_support  # noqa: E402
from tests.api._inventory_support import write_inventory  # noqa: E402
from tests.api._loopback_engine import loopback  # noqa: E402,F401
from tests.test_served_operation_api import served  # noqa: E402,F401

CHECK = "inventory.endpoints.check"
MOVE = "inventory.endpoints.transition"


@pytest.fixture
def served_endpoints(
    loopback: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, Path]:
    path = write_inventory(tmp_path)
    monkeypatch.setenv("INFRA_INVENTORY_PATH", str(path))
    loopback.serve({}, "ops:read", "fleet:control")
    return loopback, path


@pytest.mark.spec("ARBORA-DEPLOY-R604.4")
def test_transition_preview_apply_and_each_refusal_writes_nothing(
    served_endpoints: tuple[Any, Path],
) -> None:
    engine, path = served_endpoints
    before = path.read_bytes()
    digest = inventory_digest(before)

    # The registry declares the write gate the row names: plan confirmation,
    # a required idempotency key, event audit and the fleet:control scope.
    move = next(o for o in get_registry() if o.id == MOVE)
    assert move.effect is Effect.WRITE
    assert move.confirm is Confirm.PLAN
    assert move.scopes == frozenset({"fleet:control"})
    assert move.idempotency is Idempotency.KEY_REQUIRED
    assert move.audit is AuditClass.EVENT

    # A bare check lists every endpoint entry without any endpoint value,
    # the routing violations and the digest of the file as it stands.
    checked = engine.value(engine.call(CHECK, {}, "check-all"))
    assert checked["inventory_digest"] == digest
    assert checked["preview"] is None
    assert [entry["service"] for entry in checked["entries"]] == [
        "embed-main",
        "embed-next",
    ]
    for entry in checked["entries"]:
        assert set(entry) == {
            "host",
            "service",
            "kind",
            "state",
            "state_since",
            "role",
            "endpoint_set",
        }
    assert path.read_bytes() == before

    # The check previews one transition: current state, next state, the
    # violations of the result and the digest apply must carry.
    previewed = engine.value(
        engine.call(
            CHECK,
            {"host": "host-b", "service": "embed-next", "event": "deploy"},
            "check-preview",
        )
    )
    assert previewed["preview"] == {
        "current_state": "planned",
        "next_state": "deploying",
        "violations": [],
        "inventory_digest": digest,
    }
    assert path.read_bytes() == before

    # The apply moves the entry along the machine and writes the two lines.
    done = engine.value(
        engine.confirmed(
            MOVE,
            {
                "host": "host-b",
                "service": "embed-next",
                "event": "deploy",
                "inventory_digest": digest,
            },
            "apply-1",
        )
    )
    assert done["state"] == "deploying"
    assert done["previous_state"] == "planned"
    moved = path.read_bytes()
    assert "state: deploying" in moved.decode().split("embed-next")[1]

    # Every refusal writes nothing: each compares against the file as the
    # successful apply left it.
    for refusal, params, key in (
        # An entry the file does not hold.
        (
            "ENDPOINT_NOT_FOUND",
            {"host": "host-z", "service": "ghost", "event": "deploy"},
            "ref-use",
        ),
        # An event the state does not allow: deploying refuses drain.
        (
            "ENDPOINT_TRANSITION_ILLEGAL",
            {"host": "host-b", "service": "embed-next", "event": "drain"},
            "ref-edge",
        ),
        # A digest that differs from the file the apply re-read.
        (
            "INVENTORY_STALE",
            {
                "host": "host-b",
                "service": "embed-next",
                "event": "verify",
                "inventory_digest": "sha256:" + "0" * 64,
            },
            "ref-stale",
        ),
        # The drain of the only primary breaks the routing rule.
        (
            "ROUTING_RULE_BROKEN",
            {"host": "host-a", "service": "embed-main", "event": "drain"},
            "ref-rule",
        ),
    ):
        stated = dict(params)
        stated.setdefault("inventory_digest", inventory_digest(moved))
        refused = engine.confirmed(MOVE, stated, key)
        assert refused.json()["error"]["code"] == refusal, refused.text
        assert path.read_bytes() == moved, refusal

    # With no inventory configured, the check refuses and writes nothing.
    engine.monkeypatch.delenv("INFRA_INVENTORY_PATH")
    unconfigured = engine.call(CHECK, {}, "check-none")
    assert unconfigured.json()["error"]["code"] == "INVENTORY_UNCONFIGURED"
    assert path.read_bytes() == moved


@pytest.mark.spec("ARBORA-DEPLOY-R604.4")
def test_apply_changes_only_the_two_state_lines(
    served_endpoints: tuple[Any, Path],
) -> None:
    engine, path = served_endpoints
    # A past state_since date on the moved entry so the rewritten line
    # always differs from it; the untouched entry keeps its quoted line.
    path.write_text(_inventory_support.INVENTORY.replace("2026-02-01", "2020-02-01"))
    before = path.read_text().split("\n")
    digest = inventory_digest(path.read_bytes())

    for event, key in (("deploy", "two-lines-1"), ("verify", "two-lines-2")):
        done = engine.value(
            engine.confirmed(
                MOVE,
                {
                    "host": "host-b",
                    "service": "embed-next",
                    "event": event,
                    "inventory_digest": digest,
                },
                key,
            )
        )
        digest = done["inventory_digest"]
    assert done["state"] == "serving"

    after = path.read_text().split("\n")
    assert len(after) == len(before)
    changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
    # Exactly the two state lines of the moved entry change; the comment, the
    # key order and the quoting of every other line stay.
    assert len(changed) == 2, changed
    assert any(old.strip() == "state: planned" for old, _ in changed)
    assert any("state_since" in old and "2020-02-01" in old for old, _ in changed)
    text = path.read_text()
    assert "# Host inventory: edited by operators, never by scripts." in text
    assert 'state_since: "2026-01-01"' in text  # the untouched quoted line
    assert "state: serving" in text.split("embed-next")[1]
    assert 'endpoint: "http://embed-next.invalid/v1"' in text
