"""Hot-path proof for the served inventory operations (ARBORA-OPS-R959.12).

The build runs twice over the served surface — once live against the recorded
fleet payloads under ``tests/fixtures/inventory/`` over HTTP, and once as a
replay of the snapshot the first run returned over MCP. Both runs must write
byte-identical ingest batches and return one records digest. The description
of the recorded machine must match the golden file.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.mcp_server import effect_journal
from arbora.api.registry import Effect
from tests import test_served_operation_api
from tests._fleet_door import DecidingGateway
from tests.api._served_support import McpAsk, person, route_methods
from tests.api.test_invoke_contract import FixtureJournal
from tests.engine_wire import iri, literal, sparql_table
from tests.inventory import _declared
from tests.inventory._doubles import MACHINE_DOUBLES
from tests.inventory._world import HOSTS_YAML
from tests.test_served_operation_api import _call, _value

#: pytest discovers a fixture by the name it is bound to in the test module.
served = test_served_operation_api.served

FIXTURES = Path(__file__).parent.parent / "fixtures" / "inventory"
GOLDEN = FIXTURES / "golden" / "describe-alpha.md"
RECORDED = FIXTURES / "fleet-records.json"

MACHINE = "urn:machine:uuid:00000000000000000000000000000001"
CORE = "https://knuckles-team.github.io/ontology/core#"
PROBE_SERVERS = ("tunnel-manager-mcp", "fan-manager-mcp", "container-manager-mcp")


@pytest.fixture(autouse=True)
def machine_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    """The released machine functions the 3.3.5 pin lacks, stood in for."""
    import medulla.engine as engine

    for name, double in MACHINE_DOUBLES.items():
        monkeypatch.setattr(engine, name, double, raising=False)


class RecordedFleet:
    """The governed fleet gateway: the probe servers answer recorded payloads."""

    def __init__(self, recorded: dict[str, Any]) -> None:
        self.recorded = recorded
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def effect(self, call_op: Any, params: Any, caller: Any) -> Any:
        return SimpleNamespace(required_scopes=frozenset(), effect=Effect.READ)

    async def catalog(
        self, caller: Any, *, server: str = "", include_tools: bool = False
    ) -> Any:
        if server in PROBE_SERVERS:
            return {"server": server}
        raise LookupError(server)

    async def call(
        self,
        caller: Any,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        **_: Any,
    ) -> Any:
        self.calls.append((server, tool, arguments))
        if tool == "tm_system_get_hardware":
            address = str(arguments["remote_host"])
            key = "alpha" if address.startswith("alpha") else "beta"
            return {"data": self.recorded["systems"][key]}
        if tool == "fan_manager_ipmi_inventory":
            return json.dumps(self.recorded["management"])
        return self.recorded["membership"]


def _term(value: Any, *, predicate: bool = False) -> dict[str, Any]:
    """One recorded value as the typed SPARQL result term the engine returns."""
    if isinstance(value, int):
        return literal(str(value), datatype="http://www.w3.org/2001/XMLSchema#integer")
    if predicate or str(value).startswith(("urn:", "http")):
        return iri(str(value))
    return literal(str(value))


def _recorded_answer() -> dict[str, Any]:
    """The engine's answer for the recorded machine rows, terms included."""
    recorded = json.loads((FIXTURES / "describe-alpha-rows.json").read_text("utf-8"))
    rows: list[list[dict[str, Any] | None]] = [
        [_term(row["s"]), _term(row["p"], predicate=True), _term(row["o"])]
        for row in recorded
    ]
    return sparql_table(["s", "p", "o"], rows)


def _capturing(
    monkeypatch: pytest.MonkeyPatch, gateway: Any, captured: dict[str, Any]
) -> None:
    """The served fixture's composition, with the fleet gateway bound."""
    import tests.test_served_operation_api as harness

    compose = harness.compose_served_invocation

    def capturing(**kwargs: Any) -> Any:
        bindings = dict(kwargs.get("bindings") or {})
        if gateway is not None:
            bindings["fleet_gateway"] = gateway
            kwargs["fleet_effect"] = DecidingGateway(gateway).effect
            journal = FixtureJournal()
            monkeypatch.setattr(
                effect_journal, "EgEffectJournal", lambda *_a, **_k: journal
            )
            bindings["fleet_declarations"] = _declared.declarations()
        kwargs["bindings"] = bindings
        captured["invocation"] = compose(**kwargs)
        return captured["invocation"]

    monkeypatch.setattr(harness, "compose_served_invocation", capturing)


def _recorded_states(params: Any, principal: Any) -> dict[str, Any]:
    """The prior-state read answers: no machine has a stored lifecycle yet."""
    return {"vars": ["n", "s"], "rows": [], "proofs": []}


def _recorded_sparql(params: Any, principal: Any) -> dict[str, Any]:
    """The engine's answer for the recorded machine rows, terms included."""
    return _recorded_answer()


def _web(
    handlers: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    served: Any,
    actor: Any,
) -> tuple[Any, Any]:
    app, client = served
    route_methods(client, handlers, monkeypatch, {"fixture-verified": actor})
    return app, client


@pytest.fixture
def build_stack(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], list, Any]:
    """The recorded fleet, the recording ingest seam and the capture patch.

    The patch must be in place before the ``served`` fixture composes, so it
    lives in its own fixture that ``build_web`` requests first.
    """
    recorded = json.loads(RECORDED.read_text("utf-8"))
    fleet = RecordedFleet(recorded)
    batches: list[tuple[str, str]] = []

    class Ingest:
        def __init__(self, _transport: Any) -> None:
            pass

        async def submit(self, binding: Any, changes: Any) -> Any:
            body = json.dumps(dataclasses.asdict(changes), sort_keys=True, default=str)
            batches.append((binding.stream, body))
            return SimpleNamespace(affected_count=1, relationship_count=0)

    monkeypatch.setattr("scion_sdk.ingest.KnowledgeIngest", Ingest)
    captured: dict[str, Any] = {}
    _capturing(monkeypatch, fleet, captured)
    return captured, batches, fleet


@pytest.fixture
def build_web(
    build_stack: tuple[dict[str, Any], list, Any],
    served: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """The served stack: HTTP and MCP over one composition with the recorded fleet."""
    captured, batches, fleet = build_stack
    actor = person("one", extra_scopes=("ingest:write", "mcp:delegate"))
    app, client = _web({"Sparql": _recorded_states}, monkeypatch, served, actor)
    return app, client, captured, batches, fleet, actor, monkeypatch


@pytest.fixture
def describe_stack(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    captured: dict[str, Any] = {}
    _capturing(monkeypatch, None, captured)
    return captured


@pytest.fixture
def describe_web(
    describe_stack: dict[str, Any], served: Any, monkeypatch: pytest.MonkeyPatch
) -> Any:
    """The served stack whose engine answers the recorded machine rows."""
    actor = person("one", extra_scopes=("sparql:read",))
    app, client = _web({"Sparql": _recorded_sparql}, monkeypatch, served, actor)
    return app, client, describe_stack, actor, monkeypatch


@pytest.mark.spec("ARBORA-OPS-R959.12")
def test_served_build_twice_from_one_snapshot_writes_identical_records(
    build_web: Any,
) -> None:
    app, _client, captured, batches, fleet, actor, monkeypatch = build_web
    first = _value(_call(app, "inventory.build", {"hosts_yaml": HOSTS_YAML}))
    assert first["mode"] == "live"
    assert first["records_digest"].startswith("sha256:")
    # The live run read the recorded fleet, and the engine seam took the
    # machine reconcile batch and the observation batch.
    assert {tool for _, tool, _ in fleet.calls} == {
        "tm_system_get_hardware",
        "fan_manager_ipmi_inventory",
        "cm_swarm_operations_membership",
        "cm_k8s_cluster_membership",
    }
    assert [stream for stream, _ in batches] == ["machines", "machine-observations"]
    live_batches = list(batches)

    ask = McpAsk(captured["invocation"], monkeypatch, actor)
    second = ask(
        "act",
        "inventory.build",
        {"hosts_yaml": HOSTS_YAML, "replay": first["snapshot"]},
    )
    value = second["result"]
    assert value["mode"] == "replay"
    assert value["records_digest"] == first["records_digest"]
    assert value["entities"] == first["entities"]
    assert value["relationships"] == first["relationships"]
    # The replay wrote byte-identical batches: same streams, same bytes.
    assert batches[len(live_batches) :] == live_batches


@pytest.mark.spec("ARBORA-OPS-R959.12")
def test_served_describe_matches_the_golden_file(describe_web: Any) -> None:
    app, client, _captured, _actor, _monkeypatch = describe_web
    value = _value(_call(app, "inventory.describe", {"machine": "alpha"}))
    assert value["name"] == "alpha"
    assert value["machine_iri"] == MACHINE
    assert value["markdown"] == GOLDEN.read_text("utf-8")
