"""One served read of the running agents (ARBORA-CAPACITY-R755)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import capacity
from arbora.api.ops.ports import OperationPorts
from arbora.api.registry import Registry
from arbora.fleet.running_agents import EngineRunningAgents
from arbora.mcp_server.operation_ports import build_operation_ports
from tests.api._knowledge_support import NO_OP

SCHEMA = "a2a-schema"


class Identity:
    metadata_schema = SCHEMA

    def owner_ref(self, session: Any) -> str:
        return f"owner:{session.owner}"

    @staticmethod
    def opaque_work_item_id(run_id: str) -> str:
        return run_id.removeprefix("run-")

    @staticmethod
    def owned(item: Any, owner_ref: str) -> bool:
        meta = item["metadata"]
        return meta["a2a_schema"] == SCHEMA and meta["a2a_owner_ref"] == owner_ref


def _item(item_id: str, owner: str, status: str, **meta: Any) -> dict[str, Any]:
    return {
        "work_item_id": item_id,
        "kind": "orchestrator_task",
        "status": status,
        "metadata": {
            "a2a_schema": SCHEMA,
            "a2a_owner_ref": f"owner:{owner}",
            "a2a_run_id": f"run-{item_id}",
            **meta,
        },
    }


class WorkItemStore:
    """The tenant-scoped registry: list honours tenant, kind and metadata_match."""

    def __init__(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        self.rows = rows

    def list(self, *, tenant, kind, metadata_match, cursor, limit):
        rows = [
            r
            for r in self.rows.get(tenant, [])
            if all(r["metadata"].get(k) == v for k, v in metadata_match.items())
        ]
        start = int(cursor or 0)
        page = rows[start : start + limit]
        more = start + limit < len(rows)
        return {"items": page, "next_cursor": str(start + limit) if more else None}


def _lease(item_id: str, tenant: str, state: str = "running", **kw: Any) -> dict:
    return {
        "lease_id": f"lease-{item_id}",
        "work_item_id": item_id,
        "tenant_ref": tenant,
        "state": state,
        "amount": 1,
        **kw,
    }


def _context(monkeypatch, *, tenant, owner, rows, leases):
    sent: list[dict[str, Any]] = []

    async def engine_send(context, method, params, *, scope):
        # Arbora reads the leases with its own right: no person holds this one.
        assert scope == "capacity:read"
        sent.append({"method": method, **params["request"]})
        return {
            "leases": [
                lease
                for lease in leases
                if lease["tenant_ref"] == params["request"]["tenant_ref"]
            ],
            "next_cursor": None,
        }

    monkeypatch.setattr(
        "arbora.fleet.running_agents.engine_send_as_process", engine_send
    )
    session = SimpleNamespace(tenant=tenant, owner=owner)
    ports = OperationPorts(
        running_agents=EngineRunningAgents(), run_identity=Identity()
    )
    context = SimpleNamespace(
        caller=SimpleNamespace(tenant=tenant, session=session),
        services={
            "task_plan_work_engine": SimpleNamespace(work_items=WorkItemStore(rows)),
            "operation_ports": ports,
        },
    )
    return context, sent


@pytest.fixture(autouse=True)
def _ports_binding(monkeypatch):
    from arbora.api.ops import ports

    monkeypatch.setattr(ports, "PORTS_BINDING", "operation_ports")
    monkeypatch.setattr("arbora.fleet.running_agents.use_session", _noop_session)


def _noop_session(session):
    import contextlib

    return contextlib.nullcontext()


async def _read(context: Any) -> dict[str, Any]:
    out = await capacity.handle_running_agents(context, {}, NO_OP)
    return out["value"]


ROWS = {
    "t1": [
        _item(
            "w1",
            "alice",
            "running",
            a2a_route={"agent_name": "researcher"},
            run_budget={"tokens": 9},
        ),
        _item("w2", "alice", "leased"),
        _item("w3", "alice", "succeeded"),
        _item("w4", "bob", "running"),
    ],
    "t2": [_item("w9", "alice", "running")],
}
LEASES = [
    _lease("w1", "t1", cost_budget_micros=500, token_budget=64),
    _lease("w2", "t1", state="granted"),
    _lease("w4", "t1"),
    _lease("w9", "t2"),
]


@pytest.mark.spec("ARBORA-CAPACITY-R755")
async def test_one_read_lists_every_running_agent_with_run_stage_and_budget(
    monkeypatch,
) -> None:
    context, sent = _context(
        monkeypatch, tenant="t1", owner="alice", rows=ROWS, leases=LEASES
    )
    value = await _read(context)
    assert value["schema_version"] == "1"
    assert value["count"] == 2
    first, second = value["agents"]
    assert (first["agent_id"], first["run_id"], first["stage"]) == (
        "researcher",
        "run-w1",
        "running",
    )
    assert (first["state"], first["controls"]) == ("running", ["pause", "stop"])
    assert first["budget_draw"] == {
        "slots": 1,
        "cost_budget_micros": 500,
        "token_budget": 64,
        "declared_budget": {"tokens": 9},
        "declared_usage": None,
    }
    assert (second["run_id"], second["stage"], second["agent_id"]) == (
        "run-w2",
        "leased",
        None,
    )
    assert second["budget_draw"]["slots"] == 1
    assert [call["tenant_ref"] for call in sent] == ["t1"]


@pytest.mark.spec("ARBORA-CAPACITY-R755")
async def test_an_empty_fleet_answers_the_empty_set(monkeypatch) -> None:
    context, sent = _context(
        monkeypatch, tenant="t1", owner="carol", rows=ROWS, leases=LEASES
    )
    assert await _read(context) == {
        "schema_version": "1",
        "count": 0,
        "agents": [],
        "model_limits": [],
    }
    assert sent == []


@pytest.mark.spec("ARBORA-CAPACITY-R755")
async def test_a_caller_sees_only_the_agents_its_identity_and_tenant_may_see(
    monkeypatch,
) -> None:
    seen: dict[tuple[str, str], list[str]] = {}
    for tenant, owner in (("t1", "alice"), ("t1", "bob"), ("t2", "alice")):
        context, _ = _context(
            monkeypatch, tenant=tenant, owner=owner, rows=ROWS, leases=LEASES
        )
        seen[(tenant, owner)] = [
            a["work_item_id"] for a in (await _read(context))["agents"]
        ]
    assert seen == {
        ("t1", "alice"): ["w1", "w2"],
        ("t1", "bob"): ["w4"],
        ("t2", "alice"): ["w9"],
    }


@pytest.mark.spec("ARBORA-CAPACITY-R755")
async def test_the_list_is_read_to_its_end_however_many_pages_it_has(
    monkeypatch,
) -> None:
    monkeypatch.setattr("arbora.fleet.running_agents._PAGE", 1)
    rows = {"t1": [_item(f"w{n}", "alice", "running") for n in range(150)]}
    context, _ = _context(monkeypatch, tenant="t1", owner="alice", rows=rows, leases=[])
    assert len((await _read(context))["agents"]) == 150


@pytest.mark.spec("ARBORA-CAPACITY-R755")
def test_the_read_is_registered_and_the_host_composes_its_port() -> None:
    from arbora.api.ops.registry_factory import get_registry

    op = Registry(capacity.operations())["capacity.agents.running"]
    assert op.scopes == {"work:read"} and op.params.model_fields == {}
    assert "capacity.agents.running" in {o.id for o in get_registry()}
    assert isinstance(build_operation_ports().running_agents, EngineRunningAgents)


@pytest.mark.spec("ARBORA-CAPACITY-R755")
async def test_a_paused_agent_lists_its_state_and_controls(monkeypatch) -> None:
    from arbora import work_items

    rows = {
        "t1": [
            _item("w1", "alice", "running"),
            _item("w2", "alice", "leased", **{work_items.PAUSE_KEY: {"w2": 1234}}),
        ]
    }
    context, _ = _context(monkeypatch, tenant="t1", owner="alice", rows=rows, leases=[])
    value = await _read(context)
    states = {a["run_id"]: (a["state"], a["controls"]) for a in value["agents"]}
    assert states == {
        "run-w1": ("running", ["pause", "stop"]),
        "run-w2": ("paused", ["resume", "stop"]),
    }
    # Nothing the engine admission decides (class, queued state) is served.
    assert all(
        set(a)
        == {
            "agent_id",
            "run_id",
            "work_item_id",
            "stage",
            "state",
            "controls",
            "budget_draw",
            "waits_for_model",
            "parent_run_id",
            "paused_by",
        }
        for a in value["agents"]
    )


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_the_read_names_each_endpoint_limit_and_its_source(
    monkeypatch, tmp_path
) -> None:
    import json

    from arbora.api.domain.fleet.throttle_service import ModelCapacity
    from arbora.core.settings import RuntimeConfig
    from arbora.fleet.model_slots import ModelObservations, ModelSlots

    declared = {
        "group": "gpu",
        "initial": 2,
        "min": 1,
        "ceiling": 16,
        "cell_ceiling": 16,
        "group_slots": 16,
    }
    monkeypatch.setenv(
        "CHAT_MODELS",
        json.dumps(
            [
                {"id": "local", "base_url": "http://m/v1", "capacity": declared},
                {"id": "bare", "base_url": "http://n/v1"},
                {"id": "fresh", "base_url": "http://o/v1", "capacity": declared},
            ]
        ),
    )
    config = RuntimeConfig()

    class Gate:
        async def limit_for(self, endpoint):
            return ModelCapacity(12, "closed", 16, "engine")

    gate: Any = Gate()
    slots = ModelSlots(gate, ModelObservations())
    async with slots.slot("local"):
        pass
    context, _ = _context(
        monkeypatch, tenant="t1", owner="carol", rows=ROWS, leases=LEASES
    )
    context.services.update({"config": config, "model_slots": slots})
    limits = {m["endpoint"]: m for m in (await _read(context))["model_limits"]}
    idle = {"in_use": 0, "waiting": 0}
    assert limits["local"] == {
        "endpoint": "local",
        "limit": 12,
        "source": "engine",
        "reason": None,
        **idle,
    }
    assert limits["bare"]["limit"] == 1 and limits["bare"]["source"] == "fallback"
    assert limits["bare"]["reason"] == "no capacity declared"
    assert limits["fresh"]["source"] == "unasked"
