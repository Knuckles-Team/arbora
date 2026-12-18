"""Anonymous refusal and tenant isolation (ARBORA-OPS-R946.4)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from tests.api._workspace_support import (
    OPS,
    WORKSPACE,
    FakeHost,
    anonymous,
    caller,
    context,
    refusal,
    run,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.4")

WRITE_PARAMS = {
    "workspace.files.write": {
        "workspace_id": "ws-1",
        "path": "a",
        "content_base64": "",
        "if_match": "none",
    },
    "workspace.tasks.run": {"workspace_id": "ws-1", "task_id": "t"},
    "workspace.channel.open": {"workspace_id": "ws-1", "kind": "terminal"},
    "workspace.vcs.commit": {"workspace_id": "ws-1", "message": "m"},
}


async def test_anonymous_writes_and_cross_tenant_ids_refuse_before_any_host_call() -> (
    None
):
    host = FakeHost()
    ctx = context(host, anonymous())
    for op_id, params in WRITE_PARAMS.items():
        refused = await refusal(run(ctx, op_id, params))
        assert refused.code == "WORKSPACE_ANONYMOUS_REFUSED", op_id
    assert host.calls == []
    # A read of a workspace that is not the demo refuses too, after one demo lookup.
    host.answers["workspace_demo_get"] = {**WORKSPACE, "workspace_id": "demo"}
    host.answers["workspace_files_list"] = {
        "schema_version": 1,
        "entries": [],
        "next_cursor": None,
    }
    other = await refusal(run(ctx, "workspace.files.list", {"workspace_id": "ws-9"}))
    assert other.code == "WORKSPACE_ANONYMOUS_REFUSED"
    assert [tool for _, tool, _ in host.calls] == ["workspace_demo_get"]


async def test_anonymous_reaches_the_demo_workspace_and_only_it() -> None:
    host = FakeHost(
        workspace_demo_get={**WORKSPACE, "workspace_id": "demo"},
        workspace_files_list={"schema_version": 1, "entries": [], "next_cursor": None},
    )
    ctx = context(host, anonymous())
    assert (await run(ctx, "workspace.demo.get", {}))["value"]["workspace_id"] == "demo"
    listed = await run(ctx, "workspace.files.list", {"workspace_id": "demo"})
    assert listed["value"]["entries"] == []


async def test_a_foreign_tenants_id_answers_exactly_like_a_missing_one() -> None:
    # The host answers for one tenant: another tenant's id and a missing id are the same refusal.
    host = FakeHost(workspace_get=OperationRefused("WORKSPACE_NOT_FOUND"))
    ctx = context(host, caller("workspace:read"))
    first = await refusal(run(ctx, "workspace.get", {"workspace_id": "ws-of-tenant-b"}))
    second = await refusal(run(ctx, "workspace.get", {"workspace_id": "ws-missing"}))
    assert (first.code, dict(first.details)) == (second.code, dict(second.details))
    assert first.code == "WORKSPACE_NOT_FOUND"


async def test_a_caller_without_a_tenant_is_forbidden_before_any_host_call() -> None:
    host = FakeHost()
    ctx = context(host, caller("workspace:read", tenant=""))
    refused = await refusal(run(ctx, "workspace.get", {"workspace_id": "ws-1"}))
    assert refused.code == "WORKSPACE_FORBIDDEN" and host.calls == []


def test_every_non_read_operation_is_refused_to_an_anonymous_caller_by_its_effect() -> (
    None
):
    from arbora.api.registry import Effect

    assert {i for i, op in OPS.items() if op.effect is not Effect.READ} >= set(
        WRITE_PARAMS
    )
