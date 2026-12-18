"""Exec rights for terminals, tasks and servers (ARBORA-OPS-R946.3)."""

from __future__ import annotations

import contextlib
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import workspace_exec
from tests.api._workspace_support import (
    WORKSPACE,
    FakeHost,
    caller,
    context,
    refusal,
    run,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.3")
TASK = {"workspace_id": "ws-1", "task_id": "build"}
RAN = {"schema_version": 1, "run_id": "r1"}


class Leases:
    def __init__(self, active: bool) -> None:
        self._active, self.asked = active, []

    async def active(self, ctx: Any, workspace_id: str) -> bool:
        self.asked.append(workspace_id)
        return self._active


async def test_exec_needs_scope_trust_and_a_lease_for_a_foreign_workspace() -> None:
    exec_scopes = ("workspace:read", "workspace:exec")
    # No exec scope.
    host = FakeHost(workspace_tasks_run=RAN)
    refused = await refusal(
        run(context(host, caller("workspace:read")), "workspace.tasks.run", TASK)
    )
    assert (refused.code, dict(refused.details)) == (
        "SCOPE_REQUIRED",
        {"missing_scopes": ["workspace:exec"]},
    )
    assert host.calls == []
    # Untrusted workspace.
    host = FakeHost(
        workspace_tasks_run=RAN, workspace_get={**WORKSPACE, "trust": "Untrusted"}
    )
    refused = await refusal(
        run(context(host, caller(*exec_scopes)), "workspace.tasks.run", TASK)
    )
    assert refused.code == "WORKSPACE_TRUST_REQUIRED"
    assert [tool for _, tool, _ in host.calls] == ["workspace_get"]
    # Own workspace: no lease asked.
    leases = Leases(False)
    host = FakeHost(workspace_tasks_run=RAN)
    ok = await run(
        context(host, caller(*exec_scopes), workspace_leases=leases),
        "workspace.tasks.run",
        TASK,
    )
    assert ok["value"]["run_id"] == "r1" and leases.asked == []
    # Foreign workspace: a lease is required, then enough.
    foreign = {**WORKSPACE, "owner": "person:other"}
    host = FakeHost(workspace_tasks_run=RAN, workspace_get=foreign)
    refused = await refusal(
        run(
            context(host, caller(*exec_scopes), workspace_leases=Leases(False)),
            "workspace.tasks.run",
            TASK,
        )
    )
    assert refused.code == "TERMINAL_ELEVATION_REQUIRED"
    assert "workspace_tasks_run" not in [tool for _, tool, _ in host.calls]
    leased = Leases(True)
    ok = await run(
        context(host, caller(*exec_scopes), workspace_leases=leased),
        "workspace.tasks.run",
        TASK,
    )
    assert ok["value"]["run_id"] == "r1" and leased.asked == ["ws-1"]


async def test_the_default_lease_reads_the_callers_active_elevation_of_that_workspace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    views = [
        SimpleNamespace(
            status="active",
            remaining_ms=1000,
            scopes=[SimpleNamespace(graph="workspace:ws-1", action="write")],
        ),
    ]

    class Service:
        async def list_elevations(self) -> list[Any]:
            return views

    monkeypatch.setattr(
        "arbora.api.ops.access_service._elevations", lambda ctx: Service()
    )
    leases = workspace_exec.ElevationLeases()
    assert await leases.active(None, "ws-1") is True
    assert await leases.active(None, "ws-2") is False
    views[0].remaining_ms = 0
    assert await leases.active(None, "ws-1") is False
    views[0].remaining_ms, views[0].status = 5, "requested"
    assert await leases.active(None, "ws-1") is False


class Chain:
    def __init__(self) -> None:
        self.written: list[tuple[dict[str, Any], str]] = []

    async def write(self, ctx: Any, receipt: Any, event_id: str) -> None:
        self.written.append((dict(receipt), event_id))


async def test_terminal_events_become_one_receipt_each_with_no_input_or_output() -> (
    None
):
    pages = [
        {
            "events": [
                {
                    "kind": "terminal.open",
                    "event_id": "e1",
                    "principal": "person:one",
                    "input": "secret",
                },
                {"kind": "file.write", "event_id": "e2", "principal": "person:one"},
            ],
            "next_cursor": "c2",
        },
        {
            "events": [
                {
                    "kind": "terminal.close",
                    "event_id": "e3",
                    "principal": "person:one",
                    "exit_status": 0,
                }
            ],
            "next_cursor": None,
        },
    ]
    host = FakeHost(
        workspace_audit_list=lambda args: pages[1 if args.get("cursor") else 0]
    )
    chain = Chain()
    ctx = context(host, caller("workspace:exec"), workspace_receipts=chain)
    assert await workspace_exec.write_terminal_receipts(ctx, "ws-1") == 2
    assert [(r["event"], eid) for r, eid in chain.written] == [
        ("terminal.open", "e1"),
        ("terminal.close", "e3"),
    ]
    assert chain.written[1][0] == {
        "event": "terminal.close",
        "principal": "person:one",
        "workspace_id": "ws-1",
        "channel_kind": "terminal",
        "exit_status": 0,
    }
    assert "secret" not in repr(chain.written)


async def test_the_identity_chain_writes_one_audit_entry_per_event_id() -> None:
    appended: list[dict[str, Any]] = []

    class Admin:
        async def audit_append(self, **fields: Any) -> dict[str, Any]:
            appended.append(fields)
            return {
                "graph": "tenant:one",
                "seq": 1 if fields["status"] == "reserved" else 2,
                "reservation_seq": 1,
                "outcome_seq": None if fields["status"] == "reserved" else 2,
                "replayed": False,
                "entry_sha256": "a" * 64,
            }

    client = SimpleNamespace(
        admin=Admin(), use_verified_context=lambda *a, **k: contextlib.nullcontext()
    )
    from arbora.api.invoke.steps import VerifiedCaller

    caller_ = VerifiedCaller(
        principal="person:one",
        tenant="tenant:one",
        effective_scopes=frozenset(),
        engine_claims={},
        principal_kind="human",
        authenticated=True,
        delegated=False,
        credential_kind="jwt",
        policy_revision="p",
        request_id="req-1",
    )
    ctx = SimpleNamespace(caller=caller_, client=client, services={})
    receipt = {
        "event": "terminal.open",
        "principal": "person:one",
        "workspace_id": "ws-1",
        "channel_kind": "terminal",
        "exit_status": None,
    }
    await workspace_exec.IdentityAuditChain().write(ctx, receipt, "evt-1")
    assert [a["status"] for a in appended] == ["reserved", "ok"]
    assert {a["audit_class"] for a in appended} == {"identity_chain"}
    assert appended[0]["op"] == "workspace.terminal.open"
    assert appended[0]["request_id"] == appended[1]["request_id"]
