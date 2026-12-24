"""Served inventory operations (ARBORA-OPS-R959.6, R959.10, R959.11, R961, R963, ARBORA-DEPLOY-R604.4)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import inventory
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import AuditClass, Confirm, Effect, Idempotency
from arbora.core.service_endpoints import inventory_digest
from arbora.inventory.describe import MACHINE_FACTS_QUERY, machine_query
from arbora.inventory.refusal import InventoryRefused
from tests import test_served_operation_api
from tests.api import _inventory_support, _loopback_engine
from tests.api._inventory_support import write_inventory
from tests.api._lane_double import EngineDouble, context
from tests.engine_wire import iri, literal, sparql_table
from tests.inventory import _declared

#: pytest discovers a fixture by the name it is bound to in the test module.
#: The served rows drive the shared loopback stack under ``served_engine``;
#: the stack itself resolves the served app under the name ``served``.
served = test_served_operation_api.served
served_engine = _loopback_engine.loopback

OP = inventory.operations()[0]
FIXTURES = Path(__file__).parent.parent / "fixtures" / "inventory"
GOLDEN = FIXTURES / "golden" / "describe-alpha.md"
CORE = "https://knuckles-team.github.io/ontology/core#"
MACHINE = "urn:machine:uuid:00000000000000000000000000000001"


def _term(value: Any, *, predicate: bool = False) -> dict[str, Any]:
    """One recorded value as the typed SPARQL result term the engine returns."""
    if isinstance(value, int):
        return literal(str(value), datatype="http://www.w3.org/2001/XMLSchema#integer")
    if predicate or str(value).startswith(("urn:", "http")):
        return iri(str(value))
    return literal(str(value))


def _answer() -> dict[str, Any]:
    recorded = json.loads((FIXTURES / "describe-alpha-rows.json").read_text("utf-8"))
    rows: list[list[dict[str, Any] | None]] = [
        [_term(r["s"]), _term(r["p"], predicate=True), _term(r["o"])] for r in recorded
    ]
    return sparql_table(["s", "p", "o"], rows)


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


PART = "urn:machine-part:cpu:1"
SNAPSHOT = "urn:snapshot:1"
STRANGER = "urn:note:1"
SECOND_MACHINE = "urn:machine:uuid:00000000000000000000000000000002"
STORED = "\n".join(
    f"{subject} {predicate} {obj} ."
    for subject, predicate, obj in (
        (f"<{MACHINE}>", "a", f"<{CORE}Machine>"),
        (f"<{MACHINE}>", f"<{CORE}identityTier>", '"uuid"'),
        (f"<{MACHINE}>", f"<{CORE}machineName>", '"alpha"'),
        (f"<{MACHINE}>", f"<{CORE}hasProcessor>", f"<{PART}>"),
        (f"<{PART}>", f"<{CORE}model>", '"EPYC"'),
        (f"<{SNAPSHOT}>", f"<{CORE}observes>", f"<{MACHINE}>"),
        (f"<{SNAPSHOT}>", f"<{CORE}observesMachine>", f"<{MACHINE}>"),
        (f"<{SECOND_MACHINE}>", "a", f"<{CORE}Machine>"),
        (f"<{SECOND_MACHINE}>", f"<{CORE}identityTier>", '"uuid"'),
        (f"<{SECOND_MACHINE}>", f"<{CORE}machineName>", '"beta"'),
        (f"<{STRANGER}>", f"<{CORE}mentions>", f"<{MACHINE}>"),
    )
)


def _run(query: str) -> list[tuple[str, ...]]:
    """The rows of ``query`` over the stored machines."""
    import pyoxigraph

    store = pyoxigraph.Store()
    store.load(STORED.encode(), format=pyoxigraph.RdfFormat.TURTLE)
    answer: Any = store.query(query)
    return [tuple(term.value for term in row) for row in answer]


@pytest.mark.spec("ARBORA-OPS-R959.11")
@pytest.mark.parametrize("machine", ["alpha", MACHINE])
def test_the_describe_query_reads_the_machine_and_what_belongs_to_it(
    machine: str,
) -> None:
    rows = _run(machine_query(machine))
    assert len(rows) == len(set(rows)) == 7
    assert {row[0] for row in rows} == {MACHINE, PART, SNAPSHOT}
    assert _run(machine_query("ghost")) == []


@pytest.mark.spec("ARBORA-OPS-R961")
def test_the_list_query_pages_machines_with_what_belongs_to_each() -> None:
    subjects = {(row[0], row[1]) for row in _run(inventory.machines_query(None, 500))}
    own = {(MACHINE, MACHINE), (MACHINE, PART), (MACHINE, SNAPSHOT)}
    other = {(SECOND_MACHINE, SECOND_MACHINE)}
    assert subjects == own | other
    first = _run(inventory.machines_query(None, 1))
    assert {(row[0], row[1]) for row in first} == own
    second = _run(inventory.machines_query(MACHINE, 1))
    assert {(row[0], row[1]) for row in second} == other


@pytest.mark.spec("ARBORA-OPS-R959.11")
def test_registry_lists_the_describe_operation_with_its_scope() -> None:
    op = next(o for o in get_registry() if o.id == "inventory.describe")
    assert op.scopes == {"sparql:read"} and op.effect.name == "READ"
    assert op.verb.name == "ASK"


# --------------------------------------------------------------------------- #
# ARBORA-DEPLOY-R604.4: the served endpoint check and transition operations
# --------------------------------------------------------------------------- #

CHECK = "inventory.endpoints.check"
MOVE = "inventory.endpoints.transition"


@pytest.fixture
def served_endpoints(
    served_engine: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, Path]:
    path = write_inventory(tmp_path)
    monkeypatch.setenv("INFRA_INVENTORY_PATH", str(path))
    served_engine.serve({}, "ops:read", "fleet:control")
    return served_engine, path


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


# ------------------------------------------------- the two-host estate fixture

TENANT = "tenant-a"
UUID_A = "123e4567-e89b-12d3-a456-426614174000"
UUID_B = "223e4567-e89b-12d3-a456-426614174000"
COLLECTED_AT = "2026-12-03T10:00:00.000Z"
IRIS = {"alpha": "urn:machine:uuid:" + "a" * 32, "beta": "urn:machine:uuid:" + "b" * 32}

HOSTS_YAML = f"""\
schema: hosts/v1
hosts:
  - name: beta
    addresses: [beta.example.org, 10.0.0.2]
    management_address: bmc-beta.example.org
    roles: [worker]
    groups: [rack-b]
    credentials:
      ssh: openbao://kv/hosts/beta/ssh
      management: openbao://kv/hosts/beta/bmc
    identity:
      system_uuid: {UUID_B}
  - name: alpha
    addresses: [alpha.example.org, 10.0.0.1]
    roles: [control, worker]
    groups: [rack-a]
    credentials:
      ssh: openbao://kv/hosts/alpha/ssh
    identity:
      system_uuid: {UUID_A}
"""

#: The normalized hosts file the ``normalize_hosts_file`` double answers with.
_HOSTS = [
    {
        "name": "beta",
        "addresses": ["beta.example.org", "10.0.0.2"],
        "management_address": "bmc-beta.example.org",
        "roles": ["worker"],
        "groups": ["rack-b"],
        "credentials": {
            "ssh": "openbao://kv/hosts/beta/ssh",
            "management": "openbao://kv/hosts/beta/bmc",
        },
        "identity": {
            "system_uuid": UUID_B,
            "system_serial": None,
            "management_mac": None,
        },
        "retired": False,
    },
    {
        "name": "alpha",
        "addresses": ["alpha.example.org", "10.0.0.1"],
        "management_address": None,
        "roles": ["control", "worker"],
        "groups": ["rack-a"],
        "credentials": {
            "ssh": "openbao://kv/hosts/alpha/ssh",
            "management": None,
        },
        "identity": {
            "system_uuid": UUID_A,
            "system_serial": None,
            "management_mac": None,
        },
        "retired": False,
    },
]


def system_payload(uuid: str | None, *, reachable: bool = True) -> dict[str, Any]:
    if not reachable:
        return {"schema": "inventory-probe-system/v1", "reachable": False}
    return {
        "schema": "inventory-probe-system/v1",
        "reachable": True,
        "system": {"uuid": uuid, "serial": None, "manufacturer": "Acme", "model": "R1"},
        "os": {
            "name": "Linux",
            "version": "6",
            "kernel": "6.8",
            "architecture": "x86_64",
        },
        "processors": [{"socket": 0, "model": "X", "cores": 8, "threads": 16}],
        "memory_modules": [
            {"slot": "A1", "size_bytes": 17179869184, "serial": None, "model": None}
        ],
        "memory_total_bytes": 17179869184,
        "storage_devices": [
            {
                "name": "sda",
                "model": None,
                "serial": "S1",
                "size_bytes": 1000,
                "used_bytes": 250,
                "medium": "ssd",
            }
        ],
        "network_interfaces": [
            {
                "name": "eth0",
                "mac": "aa:bb:cc:dd:ee:01",
                "speed_megabits": 1000,
                "link": "up",
            },
            {
                "name": "eth1",
                "mac": "aa:bb:cc:dd:ee:02",
                "speed_megabits": 1000,
                "link": "up",
            },
        ],
        "network_bonds": [
            {"name": "bond0", "mode": "802.3ad", "members": ["eth0", "eth1"]}
        ],
        "accelerators": [],
        "load1m": 0.5,
    }


def management_payload() -> dict[str, Any]:
    return {
        "schema": "inventory-probe-management/v1",
        "reachable": True,
        "controller": {
            "id": "aa:bb:cc:dd:ee:09",
            "address": "10.0.1.2",
            "firmware_version": "1.2",
            "model": None,
        },
        "power": "on",
        "thermal_critical": False,
        "sensors": {
            "fans": [{"rpm": 4200}, {"rpm": 4300}],
            "temperatures": [{"celsius": 41}, {"celsius": 55}],
        },
    }


def membership_payload(*, availability: str = "active", workloads: int = 3):
    return {
        "schema": "inventory-probe-membership/v1",
        "orchestrator": "kubernetes",
        "configured": True,
        "nodes": [
            {
                "name": "alpha",
                "addresses": ["10.0.0.1"],
                "system_uuid": UUID_A,
                "ready": True,
                "availability": availability,
                "workload_count": workloads,
                "disk_pressure": False,
                "memory_pressure": False,
            }
        ],
    }


def probe(kind: str, host: str | None, server: str, tool: str, payload: dict[str, Any]):
    from arbora.inventory.records import digest_of
    from arbora.inventory.snapshot import ProbeRecord

    return ProbeRecord.model_validate(
        {
            "kind": kind,
            "host": host,
            "connector": server,
            "tool": tool,
            "payload": payload,
            "digest": digest_of(payload),
        }
    )


def bundle(hosts_digest: str, *, prior: dict[str, str] | None = None):
    from arbora.inventory.snapshot import InventoryBundle

    probes = [
        probe(
            "system",
            "alpha",
            "tunnel-manager-mcp",
            "tm_system_get_hardware",
            system_payload(UUID_A),
        ),
        probe(
            "system",
            "beta",
            "tunnel-manager-mcp",
            "tm_system_get_hardware",
            system_payload(UUID_B),
        ),
        probe(
            "management",
            "beta",
            "fan-manager-mcp",
            "fan_manager_ipmi_inventory",
            management_payload(),
        ),
        probe(
            "orchestrator",
            None,
            "container-manager-mcp",
            "cm_k8s_cluster_membership",
            membership_payload(),
        ),
    ]
    return InventoryBundle(
        collected_at=COLLECTED_AT,
        hosts_digest=hosts_digest,
        prior=prior or {},
        probes=tuple(probes),
    )


# ------------------------------------------- medulla.engine machine doubles

#: The pinned release lacks all fourteen machine functions; these stand in for
#: the released ones so the served build runs its real logic under test.


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _normalize_hosts(text: str) -> str:
    if "hosts/v9" in text:
        raise ValueError("unsupported schema: hosts/v9")
    return json.dumps({"hosts": _HOSTS})


def _hosts_digest(text: str) -> str:
    if "hosts/v9" in text:
        raise ValueError("unsupported schema: hosts/v9")
    return _sha(text)


def _normalize_key(kind: str, raw: str) -> str:
    return json.dumps({"kind": kind, "value": str(raw).strip().lower()})


def _machine_iri(tenant: str, keys_json: str) -> str:
    for key in json.loads(keys_json):
        if key["kind"] == "host" and key["value"] in IRIS:
            return json.dumps({"iri": IRIS[key["value"]], "tier": "site"})
    raise ValueError("no machine for the identity keys")


def _key_ref(kind: str, value: str) -> str:
    return json.dumps(
        {"iri": f"urn:machinekey:{kind}:{value}", "key": f"{kind}:{value}"}
    )


def _host_entity(tenant: str, text: str, state: str) -> str:
    host = json.loads(text)
    return json.dumps(
        {"properties": {"machineName": host["name"], "machineLifecycleState": state}}
    )


def _component_ids(iri: str, kind: str, rows_json: str) -> str:
    count = len(json.loads(rows_json))
    return json.dumps([f"{iri}:{kind}:{i}" for i in range(count)])


def _lifecycle_derive(prior: str, facts_json: str) -> str:
    facts = json.loads(facts_json)
    if prior == "commissioned" and facts["ready"] and not facts["health_failing"]:
        return json.dumps({"event": "activate"})
    return json.dumps({})


def _lifecycle_apply(prior: str, event: str, facts_json: str) -> str:
    return json.dumps({"state": "active", "edge_id": f"{prior}-{event}"})


def _probe_id(iri: str, kind: str, digest: str) -> str:
    return f"{iri}:probe:{kind}:{digest}"


def _transition_id(iri: str, edge_id: str, evidence: str) -> str:
    return f"{iri}:transition:{evidence}"


def _identity(text: str) -> str:
    return text


_MACHINE_DOUBLES = {
    "canonical_digest": _sha,
    "normalize_hosts_file": _normalize_hosts,
    "machine_normalize_key": _normalize_key,
    "machine_iri": _machine_iri,
    "machine_key_ref": _key_ref,
    "machine_host_entity": _host_entity,
    "machine_component_ids": _component_ids,
    "machine_probe_id": _probe_id,
    "machine_transition_id": _transition_id,
    "machine_hosts_digest": _hosts_digest,
    "machine_lifecycle_derive": _lifecycle_derive,
    "machine_lifecycle_apply": _lifecycle_apply,
    "machine_check_shapes": _identity,
    "machine_canonical_json": _identity,
}


def _machine_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    import medulla.engine as engine

    for name, double in _MACHINE_DOUBLES.items():
        monkeypatch.setattr(engine, name, double, raising=False)


class Fleet:
    """The fleet-caller double: the three probe servers and their payloads."""

    def __init__(
        self, servers: set[str] | None = None, down: set[str] | None = None
    ) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.servers = (
            servers
            if servers is not None
            else {
                "tunnel-manager-mcp",
                "fan-manager-mcp",
                "container-manager-mcp",
            }
        )
        self.down = down or set()

    async def providers(self, capability: str) -> list[Any]:
        return await _declared.providers(self.servers, capability)

    async def call(
        self, server: str, tool: str, arguments: dict[str, Any], *, read_only: bool
    ) -> Any:
        assert read_only
        self.calls.append((server, tool, arguments))
        if tool == "tm_system_get_hardware":
            host = arguments["remote_host"]
            if host in self.down:
                return {"data": system_payload(None, reachable=False)}
            return {
                "data": system_payload(UUID_A if host.startswith("alpha") else UUID_B)
            }
        if tool == "fan_manager_ipmi_inventory":
            return json.dumps(management_payload())
        return membership_payload()


# ----------------------------------------------------------------- inventory.build

BUILD = next(o for o in inventory.operations() if o.id == "inventory.build")


class RecordingWriter:
    def __init__(self, refuse: str | None = None) -> None:
        self.batches: list[Any] = []
        self.observations: list[Any] = []
        self.refuse = refuse

    async def write(self, records: Any) -> dict[str, int]:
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
    return context(
        EngineDouble(),
        monkeypatch,
        services={"inventory_ingest": writer, **(services or {})},
    )


def _replay_params() -> dict[str, Any]:
    import medulla.engine as machine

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
        {"hosts_yaml": "x", "probes": ["system", "system"]},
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
    _sparql_serves(monkeypatch)
    _machine_functions(monkeypatch)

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
    # The live params carry the model's defaults exactly as the invoke
    # pipeline passes them to the handler (validated, dumped to JSON).
    live = {
        "hosts_yaml": replay["hosts_yaml"],
        "probes": ["system", "management", "orchestrator"],
        "allow_unreachable": False,
        "deadline_s": 1,
    }
    missing = await refused(live, fleet=Fleet(servers=set()))
    assert missing.code == "CAPABILITY_UNAVAILABLE"
    down = await refused(live, fleet=Fleet(down={"alpha.example.org"}))
    assert down.code == "HOST_UNREACHABLE" and down.details == {"hosts": ["alpha"]}

    times = iter([0.0, 100.0])
    monkeypatch.setattr(inventory, "_clock", lambda: next(times))
    expired = await refused(live, fleet=Fleet())
    assert expired.code == "TIMEOUT" and expired.details == {"deadline_s": 1}


@pytest.mark.spec("ARBORA-OPS-R959.6")
@pytest.mark.asyncio
async def test_replay_makes_no_fleet_call(monkeypatch: pytest.MonkeyPatch) -> None:
    _sparql_serves(monkeypatch)
    _machine_functions(monkeypatch)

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
    assert answer["snapshot"]["probes"] and len(writer.batches) == 1
    assert answer["written"]["affected"] == answer["entities"]
    assert answer["written"]["observations"] == 6


@pytest.mark.spec("ARBORA-OPS-R959.10")
def test_registry_lists_both_operations_with_their_scopes() -> None:
    ops = {o.id: o for o in get_registry() if o.id.startswith("inventory.")}
    assert "inventory.build" in ops and "inventory.describe" in ops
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


# ------------------------------------------------------ inventory.machines.list

MACHINE_LIST = next(
    o for o in inventory.operations() if o.id == "inventory.machines.list"
)
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
ALPHA_IRI = IRIS["alpha"]
BETA_IRI = IRIS["beta"]
CPU_PART = "urn:part:cpu:alpha"
ACC_PART = "urn:part:accel:alpha"
NIC_PART = "urn:part:nic:alpha"
OBS_NEW = "urn:obs:alpha-new"
OBS_OLD = "urn:obs:alpha-old"


def _mrow(
    machine: str, subject: str, predicate: str, obj: Any
) -> list[dict[str, Any] | None]:
    """One ``?m ?s ?p ?o`` row as the engine's result terms."""
    return [
        _term(machine),
        _term(subject),
        _term(predicate, predicate=True),
        _term(obj),
    ]


ALPHA_ROWS = [
    _mrow(ALPHA_IRI, ALPHA_IRI, RDF_TYPE, CORE + "Machine"),
    _mrow(ALPHA_IRI, ALPHA_IRI, CORE + "machineName", "alpha"),
    _mrow(ALPHA_IRI, ALPHA_IRI, CORE + "machineLifecycleState", "active"),
    _mrow(ALPHA_IRI, CPU_PART, RDF_TYPE, CORE + "CentralProcessor"),
    _mrow(ALPHA_IRI, CPU_PART, CORE + "model", "EPYC 9004"),
    _mrow(ALPHA_IRI, ACC_PART, RDF_TYPE, CORE + "Accelerator"),
    _mrow(ALPHA_IRI, ACC_PART, CORE + "model", "MI300X"),
    _mrow(ALPHA_IRI, NIC_PART, RDF_TYPE, CORE + "NetworkInterface"),
    _mrow(ALPHA_IRI, OBS_NEW, CORE + "observesMachine", ALPHA_IRI),
    _mrow(ALPHA_IRI, OBS_NEW, CORE + "observedAt", "2026-12-03T10:00:00Z"),
    _mrow(ALPHA_IRI, OBS_NEW, CORE + "diskUsedFraction", 0.25),
    _mrow(ALPHA_IRI, OBS_NEW, CORE + "fanRpm", 4200),
    _mrow(ALPHA_IRI, OBS_NEW, CORE + "fanRpm", 4300),
    _mrow(ALPHA_IRI, OBS_NEW, CORE + "temperatureC", 55),
    _mrow(ALPHA_IRI, OBS_OLD, CORE + "observesMachine", ALPHA_IRI),
    _mrow(ALPHA_IRI, OBS_OLD, CORE + "observedAt", "2026-12-01T09:00:00Z"),
    _mrow(ALPHA_IRI, OBS_OLD, CORE + "load1m", 0.5),
]

BETA_ROWS = [
    _mrow(BETA_IRI, BETA_IRI, RDF_TYPE, CORE + "Machine"),
    _mrow(BETA_IRI, BETA_IRI, CORE + "machineName", "beta"),
]


def _machines_answer(params: dict[str, Any]) -> dict[str, Any]:
    """The first page carries both machines; the cursor page carries beta alone."""
    rows = BETA_ROWS if "FILTER" in params["query"] else ALPHA_ROWS + BETA_ROWS
    return sparql_table(["m", "s", "p", "o"], rows)


@pytest.mark.spec("ARBORA-OPS-R961")
@pytest.mark.asyncio
async def test_machines_list_pages_by_iri_with_lifecycle_parts_and_newest_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sparql_serves(monkeypatch)
    assert MACHINE_LIST.verb.name == "ASK" and MACHINE_LIST.effect.name == "READ"
    assert MACHINE_LIST.scopes == {"sparql:read"}
    assert {o.id for o in get_registry()} >= {
        "inventory.describe",
        "inventory.machines.list",
    }

    client = EngineDouble(Sparql=_machines_answer)
    ctx = context(client, monkeypatch)
    first = await inventory.handle_inventory_machines_list(
        ctx, {"limit": 500}, MACHINE_LIST
    )
    method, sent, graph, _ = client.sent[0]
    assert method == "Sparql" and graph == "tenant-content"
    assert sent["query"] == inventory.machines_query(None, 500)
    assert "ORDER BY ?m" in sent["query"] and "FILTER" not in sent["query"]
    assert [m["id"] for m in first["machines"]] == [ALPHA_IRI, BETA_IRI]
    alpha, beta = first["machines"]
    assert alpha["name"] == "alpha" and alpha["lifecycle"] == "active"
    # The parts of one machine never leak into the other's row on the page.
    assert alpha["parts"] == [
        {"kind": "accelerator", "model": "MI300X"},
        {"kind": "nic", "model": None},
        {"kind": "processor", "model": "EPYC 9004"},
    ]
    assert beta["parts"] == []
    # The newest observation wins; metrics merge only from records at that time.
    assert alpha["observations"] == {
        "disk_used_fraction": 0.25,
        "fan_rpm": [4200, 4300],
        "temperature_c": 55.0,
        "load_1m": None,
        "observed_at": "2026-12-03T10:00:00Z",
    }
    assert beta["observations"] is None
    assert first["next"] is None

    second = await inventory.handle_inventory_machines_list(
        ctx, {"limit": 500, "after": ALPHA_IRI}, MACHINE_LIST
    )
    query = client.sent[1][1]["query"]
    assert query == inventory.machines_query(ALPHA_IRI, 500)
    assert f'FILTER(STR(?m) > "{ALPHA_IRI}")' in query
    assert [m["id"] for m in second["machines"]] == [BETA_IRI]
    assert second["machines"][0]["lifecycle"] == "commissioned"
    assert second["next"] is None

    # A full page points at the last machine; a short page ends the walk.
    full = EngineDouble(Sparql=_machines_answer)
    page = await inventory.handle_inventory_machines_list(
        context(full, monkeypatch), {"limit": 1}, MACHINE_LIST
    )
    assert page["next"] == BETA_IRI

    before = len(client.sent)
    for bad in ("alpha", "urn:machine:uuid:" + "g" * 32, ALPHA_IRI + '"> } UNION {'):
        with pytest.raises(OperationRefused) as refused:
            await inventory.handle_inventory_machines_list(
                ctx, {"after": bad}, MACHINE_LIST
            )
        assert refused.value.code == "INVALID_ARGUMENT"
        assert refused.value.details == {"field": "after"}
    assert len(client.sent) == before  # no refused cursor reached the engine

    empty = EngineDouble(
        Sparql={"vars": ["m", "s", "p", "o"], "rows": [], "proofs": []}
    )
    answer = await inventory.handle_inventory_machines_list(
        context(empty, monkeypatch), {}, MACHINE_LIST
    )
    assert answer == {"machines": [], "next": None}  # an empty page stays empty
    malformed = EngineDouble(Sparql={"vars": [], "rows": [["a", "b", "c"]]})
    with pytest.raises(OperationRefused) as unavailable:
        await inventory.handle_inventory_machines_list(
            context(malformed, monkeypatch), {}, MACHINE_LIST
        )
    assert unavailable.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R963")
@pytest.mark.asyncio
async def test_machines_list_carries_capacity_and_site_or_null(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sparql_serves(monkeypatch)
    rows = [
        _mrow(ALPHA_IRI, ALPHA_IRI, RDF_TYPE, CORE + "Machine"),
        _mrow(ALPHA_IRI, ALPHA_IRI, CORE + "machineName", "alpha"),
        _mrow(ALPHA_IRI, ALPHA_IRI, CORE + "coreCount", 96),
        _mrow(ALPHA_IRI, ALPHA_IRI, CORE + "memoryTotalBytes", 32985348835328),
        _mrow(ALPHA_IRI, ALPHA_IRI, CORE + "machineGroup", "rack-b"),
        _mrow(ALPHA_IRI, ALPHA_IRI, CORE + "machineGroup", "rack-a"),
        _mrow(ALPHA_IRI, ACC_PART, RDF_TYPE, CORE + "Accelerator"),
        _mrow(BETA_IRI, BETA_IRI, RDF_TYPE, CORE + "Machine"),
        _mrow(BETA_IRI, BETA_IRI, CORE + "machineName", "beta"),
    ]
    client = EngineDouble(
        Sparql={"vars": ["m", "s", "p", "o"], "rows": rows, "proofs": []}
    )
    answer = await inventory.handle_inventory_machines_list(
        context(client, monkeypatch), {}, MACHINE_LIST
    )
    # Capacity and site ride the one fixed query; the handler does no arithmetic.
    assert len(client.sent) == 1
    assert client.sent[0][1]["query"] == inventory.machines_query(None, 200)
    alpha, beta = answer["machines"]
    assert alpha["capacity"] == {
        "cpu_cores": 96,
        "memory_bytes": 32985348835328,
        "accelerators": 1,
    }
    assert alpha["site"] == "rack-a"  # the ontology names no site: the first group
    assert beta["capacity"] == {
        "cpu_cores": None,
        "memory_bytes": None,
        "accelerators": None,
    }
    assert beta["site"] is None
