"""Connector sources through the composed SDK sync runner (ARBORA-OPS-R020.6.1-R020.6.5).

The served handlers (``arbora.api.domain.ingest.service``) run over a real
:class:`ConnectorIngestRunner`, the real SDK runner and checkpoint store, and
the real WorkItem seam. Only the edges are fakes: the fleet gateway (one
declared connector), the engine KV and WorkItem methods, and the ingest submit.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from medulla import EngineResponseError
from pydantic import ValidationError
from scion_sdk.ingest.errors import ContractNotAcceptedError
from scion_sdk.ingest.source_sync import SourceSyncError

from arbora.api.domain.ingest import service
from arbora.api.domain.ingest.service import IngestSourceRecord, IngestSourceState
from arbora.api.invoke.pipeline import OperationRefused
from arbora.epistemic import EpistemicClientPool
from arbora.ingest import connector_sources
from arbora.ingest.connector_sources import (
    SOURCE_SYNC_KIND,
    ConnectorIngestRunner,
    FleetSourceSession,
)
from arbora.security.actor_context import ActorType
from arbora.security.person_reading import (
    RightsEvent,
    RightsState,
    RightsWithdrawn,
)
from arbora.security.session import current_session

DECLARATION = {
    "connector": "fixture-mcp",
    "sources": [
        {
            "source_id": "items",
            "record_type": "FixtureItem",
            "tools": ["fixture_list_items"],
            "records_path": "data",
            "id_field": "id",
            "cursor_field": "updated",
            "incremental": True,
        }
    ],
}
SYNC = {"source_id": "fixture/items", "mode": "full"}
ITEMS = [{"id": i, "updated": f"2026-01-0{i}"} for i in (1, 2, 3)]


class _Fleet:
    def __init__(self, *, fail_tool: bool = False) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.reads: list[tuple[str, str]] = []
        self.fail_tool = fail_tool
        #: What the admitted pack of each server declares; None without such a pack.
        self.held: dict[str, str | None] = {"fixture": json.dumps(DECLARATION)}
        self.looks = 0
        #: The connections that ``fleet.status`` shows.
        self.connections: dict[str, str] = {}

    def connection_states(self, caller: Any) -> dict[str, str]:
        return dict(self.connections)

    async def declarations(self, caller: Any) -> dict[str, str | None]:
        self.looks += 1
        return dict(self.held)

    async def resources_read(
        self, caller: Any, *, server: str, uri: str
    ) -> dict[str, Any]:
        self.reads.append((server, uri))
        assert (server, uri) == ("fixture", "connector://resources")
        return {
            "uri": uri,
            "text": json.dumps(DECLARATION),
            "mimeType": "application/json",
        }

    async def call(
        self,
        caller: Any,
        server: str,
        tool: str,
        arguments: Any,
        *,
        expected_effect: Any,
    ) -> Any:
        self.calls.append((server, tool, expected_effect))
        if self.fail_tool:
            raise PermissionError("fleet call denied by policy")
        return {"data": ITEMS}


def _space(params: Mapping[str, Any]) -> str:
    """The engine keeps the keys of each identity apart, and the shared ones too."""
    return "shared" if params.get("shared") else _who()


class _Engine:
    """Engine KV (``_send``) and WorkItem (``work_items``) edges."""

    def __init__(self) -> None:
        self.kv: dict[tuple[str, str, str], tuple[bytes, int]] = {}
        self.items: dict[str, dict[str, Any]] = {}
        self.claims: list[Mapping[str, Any]] = []
        self.asked: list[str] = []
        self.page = 1000
        self.work_items = SimpleNamespace(
            submit=self._submit,
            cas_metadata=lambda **_: {"applied": True},
            get=lambda tenant, work_item_id, **_: self.items.get(work_item_id),
            claim=self._claim,
            renew=self._renew,
            commit_result=self._commit,
        )

    async def _send(self, method: str, params: Any, graph: Any, **_: Any) -> Any:
        self.asked.append(method)
        return self._scan(params) if method == "KvScan" else self._one(method, params)

    def _one(self, method: str, params: Any) -> Any:
        key = (params["namespace"], params["key"], _space(params))
        if method == "KvGet":
            row = self.kv.get(key)
            return None if row is None else {"value": row[0], "version": row[1]}
        version = self.kv.get(key, (b"", 0))[1]
        if params["expected_version"] != version:
            return {"swapped": False, "version": version}
        self.kv[key] = (params["new"], version + 1)
        return {"swapped": True, "version": version + 1}

    def _scan(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """One page of the rows after the cursor, as the engine bounds it."""
        assert 1 <= params["limit"] <= 1000
        rows = [
            {"key": key, "value": value, "version": version}
            for (name, key, whose), (value, version) in sorted(self.kv.items())
            if (name, whose) == (params["namespace"], _space(params))
            and key.startswith(params["prefix"])
            and key > params.get("cursor", "")
        ]
        more = rows[self.page - 1]["key"] if len(rows) > self.page else None
        return {"entries": rows[: self.page], "next_cursor": more}

    def _submit(self, request: Mapping[str, Any]) -> dict[str, Any]:
        for item_id, item in self.items.items():
            if item["idempotency_key"] == request["idempotency_key"]:
                return {"work_item_id": item_id, "created": False}
        item_id = f"wi-{len(self.items) + 1}"
        self.items[item_id] = {
            "kind": request["kind"],
            "metadata": request["metadata"],
            "idempotency_key": request["idempotency_key"],
            "status": "ready",
        }
        return {"work_item_id": item_id, "created": True}

    def _claim(self, request: Mapping[str, Any]) -> dict[str, Any]:
        self.claims.append(request)
        self.items[request["work_item_id"]]["status"] = "leased"
        return {
            "claimed": True,
            "lease_holder_ref": "w",
            "lease_epoch": 1,
            "fencing_token": 1,
        }

    def _renew(self, *, work_item_id: str, **_: Any) -> dict[str, Any]:
        asked = self.items[work_item_id].get("cancel_requested", False)
        return {"renewed": True, "cancel_requested": asked}

    def _commit(self, *, work_item_id: str, outcome: str, **kw: Any) -> dict[str, Any]:
        self.items[work_item_id].update(status=outcome, error_ref=kw.get("error_ref"))
        return {"outcome": outcome}


class _Ingest:
    def __init__(self) -> None:
        self.batches: list[Any] = []

    async def submit(self, binding: Any, changes: Any) -> Any:
        self.batches.append((binding, changes))
        return SimpleNamespace(batch_digest=f"d{len(self.batches)}")


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> Any:
    session = SimpleNamespace(
        tenant="tenant-a",
        policy_version="p",
        engine_verified_context=lambda: {"tenant_id": "tenant-a"},
    )
    monkeypatch.setattr("arbora.work_items._session", lambda: session)
    engine, ingest = _Engine(), _Ingest()

    async def _accepted(_client: Any, _tenant: str, _connector: str) -> Any:
        from scion_sdk.ingest.model import ContractSource

        return ContractSource(revision="1")

    def build(fleet: Any, **more: Any) -> ConnectorIngestRunner:
        return ConnectorIngestRunner(
            **{"data": engine, "control": engine, **more},
            fleet=fleet,
            ingest_for=lambda _client, _tenant: ingest,
            contract_for=_accepted,
        )

    return SimpleNamespace(engine=engine, ingest=ingest, build=build)


def _context(runner: Any, key: str | None = "idem-1") -> Any:
    caller = SimpleNamespace(tenant="tenant-a", principal="p", session=None)
    return SimpleNamespace(
        caller=caller, services={"ingest_runner": runner}, idempotency_key=key
    )


@pytest.mark.spec("ARBORA-OPS-R020.6.1")
def test_source_record_shape() -> None:
    record = IngestSourceRecord(
        source_id="fixture/items",
        tenant="t",
        state=IngestSourceState("active"),
        connector="c",
        records=2,
    )
    assert record.model_dump(exclude_none=True)["records"] == 2
    with pytest.raises(ValidationError):
        IngestSourceRecord(source_id="s", tenant="t", state="unknown")  # type: ignore[arg-type]


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_list_sync_status_compose_runner(wired: Any) -> None:
    fleet = _Fleet()
    runner = wired.build(fleet)
    listed = await service.list_sources(_context(runner), {}, None)
    (source,) = listed["value"]["sources"]
    assert source["source_id"] == "fixture/items"
    assert source["record_type"] == "FixtureItem" and source["sync_state"] == "never"
    params = {"source_id": "fixture/items", "mode": "incremental"}
    receipt = (await service.sync_source(_context(runner), params, None))["value"]
    assert receipt["status"] == "completed"
    (_binding, changes) = wired.ingest.batches[0]
    assert [e.id for e in changes.entities] == ["1", "2", "3"]
    from arbora.api.registry import Effect

    assert all(effect is Effect.READ for _, _, effect in fleet.calls)
    assert fleet.reads == []  # the admitted pack says it, no connector is asked
    status = (
        await service.get_source_status(
            _context(runner), {"source_id": "fixture/items"}, None
        )
    )["value"]
    assert status["records"] == 3 and status["cursor"] == "2026-01-03"
    assert status["state"] == "active" and status["sync_state"] == "completed"
    again = (await service.sync_source(_context(runner, "idem-2"), params, None))[
        "value"
    ]
    assert again["status"] == "completed" and len(wired.ingest.batches) == 1


@pytest.mark.spec("ARBORA-OPS-R020.6.7")
async def test_packs_list_serves_one_pack_per_declaring_connector(wired: Any) -> None:
    """Acceptance c18: ``ingest.packs.list`` answered 503 "not composed"."""
    runner = wired.build(_Fleet())
    listed = (await service.list_packs(_context(runner), {}, None))["value"]
    pack = {"pack_id": "fixture", "tenant": "tenant-a", "state": "active"}
    assert listed == {
        "packs": [pack | {"connector_state": None}],
        "unavailable": [],
    }
    failing = wired.build(_Fleet(fail_tool=True))
    params = {"source_id": "fixture/items", "mode": "full"}
    assert (await service.sync_source(_context(failing), params, None))["value"][
        "status"
    ] == "failed"
    (pack,) = (await service.list_packs(_context(failing), {}, None))["value"]["packs"]
    assert pack["state"] == "error"
    with pytest.raises(OperationRefused) as unbound:
        await service.list_packs(SimpleNamespace(caller=None, services={}), {}, None)
    assert unbound.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R020.6.3")
def test_served_invocation_binds_ingest_runner() -> None:
    from arbora.mcp_server.served_invocation import _with_ingest_runner

    fleet = object()
    bound = _with_ingest_runner({"fleet_gateway": fleet}, object(), "g")
    assert bound is not None
    assert isinstance(bound["ingest_runner"], ConnectorIngestRunner)
    assert _with_ingest_runner({}, object(), "g") == {}
    assert isinstance(FleetSourceSession(fleet, None, "s"), FleetSourceSession)


@pytest.mark.spec("ARBORA-OPS-R020.6.4")
async def test_refusals_fail_closed(wired: Any) -> None:
    runner = wired.build(_Fleet(fail_tool=True))
    for source_id in ("fixture/missing", "nope", "other/items"):
        with pytest.raises(OperationRefused) as refused:
            await service.get_source_status(
                _context(runner), {"source_id": source_id}, None
            )
        assert refused.value.code == "NOT_FOUND"
    with pytest.raises(OperationRefused) as unbound:
        await service.list_sources(SimpleNamespace(caller=None, services={}), {}, None)
    assert unbound.value.code == "UNAVAILABLE"
    params = {"source_id": "fixture/items", "mode": "full"}
    receipt = (await service.sync_source(_context(runner), params, None))["value"]
    assert receipt["status"] == "failed"
    (item,) = wired.engine.items.values()
    assert item["status"] == "failed" and item["kind"] == SOURCE_SYNC_KIND
    status = (
        await service.get_source_status(
            _context(runner), {"source_id": "fixture/items"}, None
        )
    )["value"]
    assert status["state"] == "error"


@pytest.mark.spec("ARBORA-OPS-R020.6.5")
async def test_receipt_binds_work_item(wired: Any) -> None:
    runner = wired.build(_Fleet())
    params = {"source_id": "fixture/items", "mode": "incremental"}
    receipt = (await service.sync_source(_context(runner), params, None))["value"]
    (item_id,) = wired.engine.items
    assert receipt["job_id"] == item_id
    assert wired.engine.items[item_id]["status"] == "succeeded"
    status = (
        await service.get_source_status(
            _context(runner), {"source_id": "fixture/items"}, None
        )
    )["value"]
    assert status["last_job_id"] == item_id
    assert "2026-01-01" not in str(receipt)
    job = await runner.get_job_status(tenant="tenant-a", job_id=item_id)
    assert job.status == "completed"


# spec: ARBORA-FLEET-R041.13
@pytest.mark.asyncio
async def test_for_each_fan_out_passes_through_the_declaration(wired: Any) -> None:
    """A source's ``for_each`` reaches the SDK runner as the connector declared it."""
    declaration = {
        **DECLARATION,
        "sources": [
            *DECLARATION["sources"],
            {
                "source_id": "details",
                "record_type": "FixtureDetail",
                "tools": ["fixture_get_item"],
                "records_path": "data",
                "id_field": "id",
                "for_each": {"source": "items", "argument": "item_id"},
            },
        ],
    }
    fleet = _Fleet()
    fleet.held["fixture"] = json.dumps(declaration)
    runner = wired.build(fleet)
    parsed = (await runner._declarations(None)).of["fixture"]
    child = parsed.source("details")
    assert child is not None and child.for_each is not None
    assert (child.for_each.source, child.for_each.argument, child.for_each.field) == (
        "items",
        "item_id",
        "id",
    )


@pytest.mark.spec("ARBORA-OPS-R020.6.8")
async def test_a_failed_sync_carries_its_cause_to_the_receipt_and_job(
    wired: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """G13: a failed job names why, never with a payload."""
    runner = wired.build(_Fleet(fail_tool=True))
    params = {"source_id": "fixture/items", "mode": "full"}
    with caplog.at_level("WARNING", logger="arbora.ingest.connector_sources"):
        receipt = (await service.sync_source(_context(runner), params, None))["value"]
    assert receipt["status"] == "failed"
    assert receipt["reason"] == "tool_failed"
    assert "fixture/items" in caplog.text and "tool_failed" in caplog.text
    (item_id,) = wired.engine.items
    job = (await service.get_job_status(_context(runner), {"job_id": item_id}, None))[
        "value"
    ]
    assert job["state"] == "failed" and job["reason"] == "tool_failed"
    assert "2026-01-0" not in str(job) + str(receipt)


@pytest.mark.spec("ARBORA-OPS-R020.6.8")
async def test_a_completed_sync_has_no_reason(wired: Any) -> None:
    runner = wired.build(_Fleet())
    params = {"source_id": "fixture/items", "mode": "full"}
    receipt = (await service.sync_source(_context(runner), params, None))["value"]
    assert receipt["status"] == "completed" and receipt.get("reason") is None


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_a_batch_runs_under_the_engines_accepted_pack_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The contract is the pack head the engine accepted, not the connector's name."""
    from arbora.ingest.accepted_contract import accepted_contract_source

    seen: list[tuple[str, str]] = []

    class _Pack:
        def __init__(self, _client: Any) -> None: ...

        async def status(self, *, tenant_id: str, connector: str) -> Any:
            seen.append((tenant_id, connector))
            head = (
                None
                if connector == "unaccepted"
                else SimpleNamespace(pack_digest="d" * 64, binding_revision=7)
            )
            return SimpleNamespace(head=head)

    monkeypatch.setattr("medulla.connector_pack.ConnectorPackClient", _Pack)

    accepted = await accepted_contract_source(object(), "tenant-a", "fixture-mcp")
    # The SDK takes no digest: the engine judges the batch against its own head.
    assert (accepted.digest, accepted.revision) == ("", "7")
    with pytest.raises(SourceSyncError, match="no accepted pack of unaccepted") as no:
        await accepted_contract_source(object(), "tenant-a", "unaccepted")
    assert no.value.reason == "contract_not_accepted"
    assert seen == [("tenant-a", "fixture-mcp"), ("tenant-a", "unaccepted")]


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_a_damaged_pack_record_is_a_named_refusal_that_ends_the_job(
    wired: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when the source status cannot be written, nothing stays claimed."""
    from arbora.ingest.accepted_contract import accepted_contract_source

    class _Pack:
        def __init__(self, _client: Any) -> None: ...

        async def status(self, **_: Any) -> Any:
            raise EngineResponseError("PACK_RECORD_UNDECODABLE", "row 4")

    async def conflict(*_args: Any) -> None:
        raise EngineResponseError("KV_VERSION_CONFLICT")

    monkeypatch.setattr("medulla.connector_pack.ConnectorPackClient", _Pack)
    fleet = _Fleet()
    runner = wired.build(fleet)
    runner._contract_for = accepted_contract_source
    monkeypatch.setattr(
        "arbora.ingest.connector_sources.KvSourceCheckpoints.store", conflict
    )
    params = {"source_id": "fixture/items", "mode": "incremental"}
    receipt = (await service.sync_source(_context(runner), params, None))["value"]
    assert (receipt["status"], receipt["reason"]) == ("failed", "contract_not_accepted")
    connector = DECLARATION["connector"]
    assert receipt["detail"] == (
        f"the stored pack of {connector} is not readable, onboard it again"
    )
    assert fleet.calls == [] and wired.ingest.batches == []
    (item,) = wired.engine.items.values()
    assert item["status"] == "failed"


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_a_connector_without_an_accepted_pack_is_refused_before_a_read(
    wired: Any,
) -> None:
    """No tool of the source runs; the answer names the reason and the connector."""

    async def none(_client: Any, _tenant: str, connector: str) -> Any:
        raise SourceSyncError(
            "contract_not_accepted", f"the engine has no accepted pack of {connector}"
        )

    fleet = _Fleet()
    runner = wired.build(fleet)
    runner._contract_for = none
    params = {"source_id": "fixture/items", "mode": "incremental"}
    receipt = (await service.sync_source(_context(runner), params, None))["value"]
    assert (receipt["status"], receipt["reason"]) == ("failed", "contract_not_accepted")
    connector = DECLARATION["connector"]
    assert receipt["detail"] == f"the engine has no accepted pack of {connector}"
    assert fleet.calls == [] and wired.ingest.batches == []
    (item,) = wired.engine.items.values()
    assert item["status"] == "failed"
    status = (
        await service.get_source_status(
            _context(runner), {"source_id": "fixture/items"}, None
        )
    )["value"]
    assert (status["state"], status["sync_reason"], status["last_job_id"]) == (
        "error",
        "contract_not_accepted",
        receipt["job_id"],
    )


@pytest.mark.spec("ARBORA-OPS-R020.6.8")
async def test_a_batch_the_accepted_pack_does_not_allow_names_the_gap(
    wired: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer says what the pack lacks, not only that the ingest was refused."""
    gap = "fixture 7: the accepted pack has no mapping for FixtureItem"

    async def refuse(_binding: Any, _changes: Any) -> Any:
        # The field names come from the source: no line break and no length is trusted.
        split = gap.replace(": ", ":\n")
        raise ContractNotAcceptedError(f"contract_not_accepted: {split} {'x' * 999}")

    monkeypatch.setattr(wired.ingest, "submit", refuse)
    params = {"source_id": "fixture/items", "mode": "incremental"}
    receipt = (
        await service.sync_source(_context(wired.build(_Fleet())), params, None)
    )["value"]
    assert receipt["reason"] == "contract_not_accepted"
    assert receipt["detail"][: len(gap)] == gap
    assert len(receipt["detail"]) == 300
    job = await wired.build(_Fleet()).get_job_status(
        tenant="tenant-a", job_id=receipt["job_id"]
    )
    assert job.reason == "contract_not_accepted"


def _asked_by(runner: Any, caller: Any, key: str = "one") -> Any:
    services = {"ingest_runner": runner}
    return SimpleNamespace(caller=caller, services=services, idempotency_key=key)


def _who() -> str:
    session = current_session()
    return "" if session is None else session.actor.actor_id


@pytest.fixture
def senders(wired: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Each step of a job with the identity that sent it."""
    from arbora.ingest import connector_sources

    sent: list[tuple[str, str]] = []

    def noted(name: str, call: Any) -> Any:
        def send(*args: Any, **asked: Any) -> Any:
            sent.append((name, _who()))
            return call(*args, **asked)

        return send

    calls = vars(wired.engine.work_items)
    for name in ("submit", "claim", "renew", "commit_result", "cas_metadata"):
        monkeypatch.setitem(calls, name, noted(name, calls[name]))
    store = noted("checkpoint", connector_sources.KvSourceCheckpoints.store)
    monkeypatch.setattr(connector_sources.KvSourceCheckpoints, "store", store)
    return sent


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_the_person_submits_the_job_and_the_host_works_on_it(
    wired: Any, senders: list[tuple[str, str]]
) -> None:
    host = _person("service:arbora").session
    runner = wired.build(_Fleet(), work_session=lambda: host)
    context = _asked_by(runner, _person("usr:ada"))
    await service.sync_source(context, SYNC, None)
    assert dict(senders) == {
        "submit": "usr:ada",
        **dict.fromkeys(
            ("claim", "renew", "checkpoint", "commit_result"), "service:arbora"
        ),
    }
    # The engine compares the person with the one who submitted the job.
    (claim,) = wired.engine.claims
    assert claim["expected_submitter"] == "usr:ada"
    assert current_session() is None


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_the_same_key_of_two_people_is_two_jobs(wired: Any) -> None:
    runner = wired.build(_Fleet())
    for name in ("usr:ada", "usr:ben", "usr:ada"):
        await service.sync_source(_asked_by(runner, _person(name)), SYNC, None)
    assert len(wired.engine.items) == 2


@pytest.mark.spec("ARBORA-OPS-R020.6.14")
async def test_a_cancelled_sync_stops_before_its_next_batch(wired: Any) -> None:
    class Cancelled(_Fleet):
        async def call(self, *args: Any, **asked: Any) -> Any:
            for item in wired.engine.items.values():
                item["cancel_requested"] = True
            return await super().call(*args, **asked)

    context = _asked_by(wired.build(Cancelled()), _person("usr:ada"))
    receipt = (await service.sync_source(context, SYNC, None))["value"]
    assert (receipt["status"], receipt["reason"]) == ("failed", "cancelled")
    assert wired.ingest.batches == []


@pytest.mark.spec("ARBORA-IDENTITY-R009.8")
async def test_a_sync_stops_when_its_person_lost_a_right(wired: Any) -> None:
    async def withdrawn() -> None:
        raise RightsWithdrawn(RightsState.HELD, RightsEvent.LOST)

    ada = _person("usr:ada")
    present: Any = SimpleNamespace(require=withdrawn)
    actor = replace(ada.session.actor, present_rights=present)
    ada.session = replace(ada.session, actor=actor)
    context = _asked_by(wired.build(_Fleet()), ada)
    receipt = (await service.sync_source(context, SYNC, None))["value"]
    assert (receipt["status"], receipt["reason"]) == ("failed", "rights_withdrawn")
    assert wired.ingest.batches == []


@pytest.mark.spec("ARBORA-OPS-R020.6.14")
@pytest.mark.parametrize(
    ("submitter", "sender"),
    [("usr:ada", "service:arbora"), ("usr:ben", "usr:ada"), (None, "usr:ada")],
)
async def test_the_host_sets_the_priority_only_for_the_submitter(
    wired: Any, senders: list[tuple[str, str]], submitter: str | None, sender: str
) -> None:
    """Anybody else asks the engine themselves, which admits an administrator."""
    named = submitter and {"principal": submitter, "tenant": "tenant-a"}
    held = {"kind": SOURCE_SYNC_KIND, "status": "ready", "submitter": named}
    wired.engine.items["job"] = held
    host = _person("service:arbora").session
    runner = wired.build(_Fleet(), work_session=lambda: host)
    asked = {"tenant": "tenant-a", "job_id": "job", "caller": _person("usr:ada")}
    assert (await runner.prioritize_job(**asked, bucket=1)).applied is True
    assert senders == [("cas_metadata", sender)]


@pytest.mark.spec("ARBORA-OPS-R971")
async def test_a_job_shows_its_source_or_leaves_the_field_out(wired: Any) -> None:
    runner = wired.build(_Fleet())
    ada = _asked_by(runner, _person("usr:ada"))
    job = (await service.sync_source(ada, SYNC, None))["value"]["job_id"]
    seen = (await service.get_job_status(ada, {"job_id": job}, None))["value"]
    assert seen["source_id"] == "fixture/items"
    # The engine keeps the metadata from everybody who neither sent it nor administers.
    del wired.engine.items[job]["metadata"]
    seen = (await service.get_job_status(ada, {"job_id": job}, None))["value"]
    assert "source_id" not in seen
    wired.engine.items[job]["status"] = "cancelled"
    seen = (await service.get_job_status(ada, {"job_id": job}, None))["value"]
    assert (seen["state"], seen["reason"]) == ("failed", "cancelled")


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_a_person_without_the_fleet_rights_is_told_which(wired: Any) -> None:
    context = _context(wired.build(_Fleet()))
    context.caller.effective_scopes = frozenset({"ingest:read", "mcp:discover"})
    with pytest.raises(OperationRefused) as refused:
        await service.list_sources(context, {}, None)
    assert refused.value.code == "SCOPE_REQUIRED"
    assert refused.value.details == {"missing_scopes": ["mcp:delegate"]}


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_a_connector_that_is_still_read_is_named_in_the_lists(wired: Any) -> None:
    """The catalog does not hold it yet: an empty list alone would say it has nothing."""
    runner = wired.build(_Fleet(), not_known=lambda: ("fixture", "importing"))
    for listed in (service.list_sources, service.list_packs):
        found = (await listed(_context(runner), {}, None))["value"]
        assert found["unavailable"] == ["importing"]


@pytest.mark.spec("ARBORA-OPS-R020.6.2")
async def test_a_silent_connector_is_named_and_the_rest_is_shown(wired: Any) -> None:
    class Partly(_Fleet):
        async def resources_read(
            self, caller: Any, *, server: str, uri: str
        ) -> dict[str, Any]:
            if server == "silent":
                raise TimeoutError
            if server == "broken":
                return {"uri": uri, "text": "not a declaration"}
            return await super().resources_read(caller, server=server, uri=uri)

    fleet = Partly()
    fleet.held |= {"silent": None, "broken": None}
    context = _context(wired.build(fleet))
    sources = (await service.list_sources(context, {}, None))["value"]
    assert [s["source_id"] for s in sources["sources"]] == ["fixture/items"]
    assert sources["unavailable"] == ["broken", "silent"]
    packs = (await service.list_packs(context, {}, None))["value"]
    assert [p["pack_id"] for p in packs["packs"]] == ["fixture"]
    assert packs["unavailable"] == ["broken", "silent"]
    # The others still sync; the silent one says so, and not that it has no such source.
    params = {"source_id": "fixture/items", "mode": "full"}
    receipt = (await service.sync_source(context, params, None))["value"]
    assert receipt["status"] == "completed"
    with pytest.raises(OperationRefused) as silent:
        await service.get_source_status(context, {"source_id": "silent/items"}, None)
    assert silent.value.code == "UNAVAILABLE"
    assert silent.value.details["server"] == "silent"


def _large_fleet(count: int) -> _Fleet:
    fleet = _Fleet()
    fleet.held = {
        f"s{n:03}": json.dumps({**DECLARATION, "connector": f"c{n:03}"})
        for n in range(count)
    }
    return fleet


def _stored(engine: _Engine, connector: str, person: str = "", **state: Any) -> None:
    from scion_sdk.ingest.source_sync import SourceCheckpointState, checkpoint_key

    held = SourceCheckpointState(connector=connector, source_id="items", **state)
    space = connector_sources._checkpoint_namespace(person or None)
    key = (space, checkpoint_key(connector, "items"), "")
    engine.kv[key] = (held.model_dump_json().encode(), 1)


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_a_list_of_the_whole_fleet_is_one_look_and_one_question(
    wired: Any,
) -> None:
    fleet = _large_fleet(120)
    runner = wired.build(fleet, per_person=lambda _name: False)
    _stored(wired.engine, "c007", state="completed", records=7)
    _stored(wired.engine, "c100", state="failed")
    listed = (await service.list_sources(_context(runner), {}, None))["value"]
    assert (fleet.looks, fleet.reads, wired.engine.asked) == (1, [], ["KvScan"])
    by_id = {source["source_id"]: source for source in listed["sources"]}
    assert len(by_id) == 120 and by_id["s007/items"]["records"] == 7
    assert by_id["s100/items"]["state"] == "error"
    assert by_id["s008/items"]["sync_state"] == "never"
    wired.engine.asked.clear()
    packs = (await service.list_packs(_context(runner), {}, None))["value"]["packs"]
    assert [p["pack_id"] for p in packs if p["state"] == "error"] == ["s100"]
    assert (fleet.looks, wired.engine.asked) == (2, ["KvScan"])


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_a_list_shows_that_a_connector_is_down_without_asking_it(
    wired: Any,
) -> None:
    fleet = _large_fleet(3)
    fleet.connections = {"s000": "up", "s001": "failed"}
    runner = wired.build(fleet, per_person=lambda _name: False)
    listed = (await service.list_sources(_context(runner), {}, None))["value"]
    shown = [(s["state"], s.get("connector_state")) for s in listed["sources"]]
    assert shown == [("active", "up"), ("active", "failed"), ("active", None)]
    packs = (await service.list_packs(_context(runner), {}, None))["value"]["packs"]
    assert [p["connector_state"] for p in packs] == ["up", "failed", None]
    one = await runner.get_source_status(tenant="t", source_id="s001/items")
    assert one.connector_state == "failed"
    assert fleet.reads == []


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_a_list_reads_on_until_the_last_checkpoint(wired: Any) -> None:
    runner = wired.build(_large_fleet(7), per_person=lambda _name: False)
    wired.engine.page = 3
    for n in range(7):
        _stored(wired.engine, f"c{n:03}", state="completed", records=n)
    listed = (await service.list_sources(_context(runner), {}, None))["value"]
    assert [source["records"] for source in listed["sources"]] == list(range(7))
    assert wired.engine.asked == ["KvScan"] * 3


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_a_list_keeps_own_and_common_checkpoints_apart(
    wired: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connector_sources, "_principal", lambda one: one.principal)
    runner = wired.build(_large_fleet(4), per_person=lambda name: name < "s002")
    for n in range(4):
        _stored(wired.engine, f"c{n:03}", state="completed", records=10)
        _stored(wired.engine, f"c{n:03}", "p", state="completed", records=1)
        _stored(wired.engine, f"c{n:03}", "other", state="completed", records=5)
    listed = (await service.list_sources(_context(runner), {}, None))["value"]
    assert [source["records"] for source in listed["sources"]] == [1, 1, 10, 10]
    assert wired.engine.asked == ["KvScan"] * 2


@pytest.mark.spec("ARBORA-OPS-R020.6.16")
async def test_one_source_asks_only_its_own_server(wired: Any) -> None:
    fleet = _Fleet()
    fleet.held = {"fixture": None, "silent": None}
    runner = wired.build(fleet)
    params = {"source_id": "fixture/items"}
    await service.get_source_status(_context(runner), params, None)
    assert await runner.sources_of(None, "fixture") == ["items"]
    assert await runner.sources_of(None, "gone") == []
    assert {server for server, _ in fleet.reads} == {"fixture"}


class _Connection:
    """One connection of the pool: it notes under whose claims each request leaves."""

    authenticated = True

    def __init__(self, claims: Mapping[str, Any], items: dict[str, Any]) -> None:
        self._claims = ContextVar("claims", default=claims)
        self.asked: list[tuple[str, str]] = []
        self.work_items = SimpleNamespace(
            get=self._noted("get", lambda work_item_id, **_: items.get(work_item_id)),
            cancel=self._noted("cancel", lambda **_: {"outcome": "cancelled"}),
            cas_metadata=self._noted("cas_metadata", lambda **_: {"applied": True}),
        )

    def _noted(self, name: str, answer: Any) -> Any:
        async def send(**asked: Any) -> Any:
            await asyncio.sleep(0)  # the others go on in between
            self.asked.append((name, self._claims.get()["principal"]))
            return answer(**asked)

        return send

    @contextmanager
    def use_verified_context(self, claims: Mapping[str, Any]) -> Iterator[Any]:
        token = self._claims.set(claims)
        try:
            yield self
        finally:
            self._claims.reset(token)


def _person(name: str) -> Any:
    from tests._eg_fakes import service_session

    host = service_session("tenant-a", "graph")
    actor = replace(host.actor, actor_id=name, actor_type=ActorType.HUMAN)
    session = replace(host, actor=actor, scopes=frozenset({"ingest:write"}))
    return SimpleNamespace(tenant="tenant-a", principal=name, session=session)


async def _over_one_connection(wired: Any, item: dict[str, Any]) -> tuple[Any, Any]:
    """The runner over the real pool, which the host has opened first."""
    from arbora.mcp_server.served_engine import SessionRoutedClient, _session_context

    opened: list[_Connection] = []

    async def connect(**asked: Any) -> Any:
        opened.append(_Connection(asked["verified_context"], {"job": item}))
        return opened[-1]

    pool = EpistemicClientPool(connect)
    host = _person("service:arbora").session
    await pool.connected_client(_session_context(host), "control")
    routed = SessionRoutedClient(pool, "control")
    [connection] = opened
    return wired.build(_Fleet(), data=routed, control=routed), connection


@pytest.mark.spec("ARBORA-OPS-R020.6.14")
async def test_twenty_people_ask_for_a_job_each_as_themselves(wired: Any) -> None:
    item = {"kind": SOURCE_SYNC_KIND, "status": "ready"}
    runner, engine = await _over_one_connection(wired, item)
    people = [f"usr:p{number}" for number in range(20)]

    async def all_of_it(name: str) -> None:
        asked = {"tenant": "tenant-a", "job_id": "job", "caller": _person(name)}
        assert (await runner.get_job_status(**asked)).status == "queued"
        assert (await runner.cancel_job(**asked)).applied is True
        assert (await runner.prioritize_job(**asked, bucket=1)).applied is True

    await asyncio.gather(*map(all_of_it, people))
    for name in people:
        calls = [call for call, who in engine.asked if who == name]
        assert calls.count("cancel") == calls.count("cas_metadata") == 1
        assert calls.count("get") >= 3
    assert {who for _call, who in engine.asked} == set(people)


@pytest.mark.spec("ARBORA-OPS-R020.6.14")
async def test_other_work_is_no_ingest_job(wired: Any) -> None:
    item = {"kind": "orchestrator_task", "status": "ready"}
    runner, engine = await _over_one_connection(wired, item)
    asked = {"tenant": "tenant-a", "job_id": "job", "caller": _person("usr:ada")}
    for operation, more in (
        (runner.get_job_status, {}),
        (runner.cancel_job, {}),
        (runner.prioritize_job, {"bucket": 1}),
    ):
        with pytest.raises(OperationRefused) as refused:
            await operation(**asked, **more)
        assert refused.value.code == "NOT_FOUND"
    assert {call for call, _who in engine.asked} == {"get"}


@pytest.mark.spec("ARBORA-OPS-R020.6.14")
async def test_a_cancel_that_the_engine_does_not_admit_is_refused(wired: Any) -> None:
    """The engine answers ``missing`` for a job that is not this person's to cancel."""
    item = {"kind": SOURCE_SYNC_KIND, "status": "ready"}
    runner, engine = await _over_one_connection(wired, item)
    engine.work_items.cancel = engine._noted(
        "cancel", lambda **_: {"outcome": "missing"}
    )
    asked = {"tenant": "tenant-a", "job_id": "job", "caller": _person("usr:bo")}
    with pytest.raises(OperationRefused) as refused:
        await runner.cancel_job(**asked)
    assert refused.value.code == "NOT_FOUND"
