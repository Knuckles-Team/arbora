"""The served workspace operations register with explicit rights (ARBORA-OPS-R946.1)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import workspace
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import AuditClass, Confirm, Effect, Idempotency
from tests.api._workspace_support import (
    FakeHost,
    caller,
    context,
    refusal,
    run,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.1")

READS = {
    "workspace.list",
    "workspace.get",
    "workspace.capabilities.get",
    "workspace.files.list",
    "workspace.files.stat",
    "workspace.files.read",
    "workspace.search.text",
    "workspace.tasks.list",
    "workspace.tasks.get",
    "workspace.checks.list",
    "workspace.ports.list",
    "workspace.trust.get",
    "workspace.vcs.status",
    "workspace.vcs.diff",
    "workspace.changeset.list",
    "workspace.changeset.get",
    "workspace.changeset.impact",
    "workspace.demo.get",
}
WRITES = {
    "workspace.open",
    "workspace.close",
    "workspace.files.write",
    "workspace.files.create",
    "workspace.files.rename",
    "workspace.vcs.stage",
    "workspace.vcs.unstage",
    "workspace.vcs.branch",
    "workspace.vcs.switch",
    "workspace.changeset.propose",
    "workspace.changeset.discard",
    "workspace.trust.set",
}
DESTRUCTIVE = {
    "workspace.files.delete",
    "workspace.vcs.commit",
    "workspace.vcs.push",
    "workspace.changeset.accept_hunks",
}
EXEC = {
    "workspace.tasks.run",
    "workspace.tasks.cancel",
    "workspace.ports.forward",
    "workspace.ports.unforward",
    "workspace.channel.open",
}


def test_each_workspace_operation_registers_with_its_effect_confirm_idempotency_and_audit_class() -> (
    None
):
    declared = {op.id: op for op in workspace.operations()}
    assert set(declared) == READS | WRITES | DESTRUCTIVE | EXEC
    for op_id in READS:
        op = declared[op_id]
        assert (op.effect, op.confirm, op.idempotency, op.audit) == (
            Effect.READ,
            Confirm.NONE,
            Idempotency.NONE,
            AuditClass.NONE,
        ), op_id
        assert op.scopes == {"workspace:read"}
    for op_id in WRITES:
        op = declared[op_id]
        chain = (
            AuditClass.IDENTITY_CHAIN
            if op_id == "workspace.trust.set"
            else AuditClass.EVENT
        )
        assert (op.effect, op.confirm, op.idempotency, op.audit) == (
            Effect.WRITE,
            Confirm.NONE,
            Idempotency.KEY_REQUIRED,
            chain,
        ), op_id
        assert op.scopes == {"workspace:write"}
    for op_id in DESTRUCTIVE:
        op = declared[op_id]
        assert (op.effect, op.confirm, op.idempotency, op.audit) == (
            Effect.DESTRUCTIVE,
            Confirm.PLAN,
            Idempotency.KEY_REQUIRED,
            AuditClass.IDENTITY_CHAIN,
        ), op_id
    assert declared["workspace.changeset.accept_hunks"].scopes == {
        "workspace:write",
        "blob:write",
        "graph:write",
    }
    for op_id in EXEC - {"workspace.channel.open"}:
        op = declared[op_id]
        assert (op.effect, op.idempotency, op.audit) == (
            Effect.WRITE,
            Idempotency.KEY_REQUIRED,
            AuditClass.IDENTITY_CHAIN,
        ), op_id
        assert op.scopes == {"workspace:exec"}
    # The channel opens with the lowest scope; its kind decides the real one.
    assert declared["workspace.channel.open"].scopes == {"workspace:read"}
    assert set(workspace.NATIVE_IDEMPOTENCY) == WRITES | EXEC


def test_the_real_registry_serves_every_workspace_operation_and_no_workbench_one() -> (
    None
):
    registry = get_registry()
    served = {op.id for op in registry if op.id.startswith("workspace.")}
    assert served == READS | WRITES | DESTRUCTIVE | EXEC
    assert not [op.id for op in registry if op.id.startswith("workbench.")]
    # The exec scope is not in the pinned engine catalog yet: its operations are served and
    # refuse UNAVAILABLE, holding no scope (ARBORA-FLEET-R012.2).
    run_op = registry.get("workspace.tasks.run")
    assert run_op.binding.handler.endswith("refuse_unavailable")
    assert registry.get("workspace.files.write").binding.handler == workspace.HANDLER


async def test_a_read_calls_the_host_tool_and_returns_its_closed_record() -> None:
    page = {
        "schema_version": 1,
        "entries": [{"schema_version": 1, "path": "a.py", "kind": "file", "size": 3}],
        "next_cursor": None,
    }
    host = FakeHost(workspace_files_list=page)
    ctx = context(host, caller("workspace:read"))
    result = await run(
        ctx, "workspace.files.list", {"workspace_id": "ws-1", "path": "src"}
    )
    assert result["value"]["entries"][0]["path"] == "a.py"
    assert host.calls == [
        ("host", "workspace_files_list", {"workspace_id": "ws-1", "path": "src"})
    ]


async def test_a_write_forwards_the_idempotency_key_and_the_precondition() -> None:
    answer = {"schema_version": 1, "path": "a.py", "rev": "r2", "size": 2}
    host = FakeHost(workspace_files_write=answer)
    ctx = context(host, caller("workspace:write"))
    await run(
        ctx,
        "workspace.files.write",
        {
            "workspace_id": "ws-1",
            "path": "a.py",
            "content_base64": "aGk=",
            "if_match": "r1",
        },
    )
    _, tool, args = host.calls[0]
    assert tool == "workspace_files_write"
    assert (
        args["if_match"] == "r1"
        and args["idempotency_key"] == "key-1"
        and args["content"] == "aGk="
    )


async def test_a_host_answer_that_breaks_its_model_refuses_record_invalid() -> None:
    host = FakeHost(
        workspace_get={"schema_version": 1, "workspace_id": "ws-1", "extra": 1}
    )
    refused = await refusal(
        run(
            context(host, caller("workspace:read")),
            "workspace.get",
            {"workspace_id": "ws-1"},
        )
    )
    assert refused.code == "RECORD_INVALID"


async def test_a_host_that_declares_no_tool_and_a_host_refusal_pass_through() -> None:
    host = FakeHost()
    ctx = context(host, caller("workspace:read"))
    assert (
        await refusal(run(ctx, "workspace.tasks.list", {"workspace_id": "ws-1"}))
    ).code == "HOST_CONTRACT_UNSUPPORTED"
    host.answers["workspace_files_read"] = OperationRefused("FILE_NOT_FOUND")
    refused = await refusal(
        run(ctx, "workspace.files.read", {"workspace_id": "ws-1", "path": "x"})
    )
    assert refused.code == "FILE_NOT_FOUND"


async def test_changeset_ops_refuse_capability_absent_when_the_pinned_engine_lacks_the_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[str] = []

    async def engine_send(*args: object, **kw: object) -> dict[str, object]:
        sent.append("sent")
        return {}

    monkeypatch.setattr("arbora.api.ops.engine_calls.engine_send", engine_send)
    monkeypatch.setattr("medulla.generated.METHOD_IDS", frozenset(), raising=False)
    ctx = context(FakeHost(), caller("workspace:read"))
    refused = await refusal(run(ctx, "workspace.changeset.list", {}))
    assert refused.code == "CAPABILITY_ABSENT"
    assert sent == []


async def test_changeset_impact_takes_exactly_one_of_draft_and_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def engine_send(*args: object, **kw: object) -> dict[str, object]:
        return {}

    monkeypatch.setattr("arbora.api.ops.engine_calls.engine_send", engine_send)
    monkeypatch.setattr(
        "medulla.generated.METHOD_IDS", frozenset({"PreviewImpact"}), raising=False
    )
    ctx = context(FakeHost(), caller("workspace:read"))
    both = {"draft_id": "d", "paths": [{"path": "a", "op": "modify"}]}
    for params in ({}, both):
        refused = await refusal(run(ctx, "workspace.changeset.impact", params))
        assert refused.code == "INVALID_ARGUMENT"
    ok = await run(ctx, "workspace.changeset.impact", {"draft_id": "d"})
    assert ok["value"] == {"schema_version": 1}


def test_a_tool_answer_is_read_from_its_structured_or_text_content() -> None:
    from arbora.api.ops.workspace_host import tool_value

    record = {"schema_version": 1, "workspace_id": "ws-1"}
    assert tool_value({"structuredContent": record}) == record
    assert tool_value(
        {"content": [{"type": "text", "text": '{"schema_version": 1}'}]}
    ) == {"schema_version": 1}
    for broken in ({"content": [{"type": "text", "text": "not json"}]}, {}, "x"):
        with pytest.raises(OperationRefused) as refused:
            tool_value(broken)
        assert refused.value.code == "RECORD_INVALID"


async def test_the_fleet_client_passes_registry_codes_and_maps_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.errors import FleetRefusal
    from arbora.api.ops import _common
    from arbora.api.ops.workspace_host import FleetWorkspaceHost

    outcomes: list[object] = [
        FleetRefusal("FILE_CONFLICT", "host", "t"),
        FleetRefusal("UNKNOWN_TOOL", "host", "t"),
        ConnectionError("down"),
        {"structuredContent": {"schema_version": 1}},
    ]

    class Caller:
        def __init__(self, context: object) -> None:
            pass

        async def call(
            self, server: str, tool: str, arguments: dict[str, object]
        ) -> object:
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

    monkeypatch.setattr(_common, "FleetCaller", Caller)
    monkeypatch.setenv("ARBORA_WORKSPACE_HOST_SERVER", "host")
    client = FleetWorkspaceHost(object())
    for code in (
        "FILE_CONFLICT",
        "HOST_CONTRACT_UNSUPPORTED",
        "WORKSPACE_LOCATION_UNREACHABLE",
    ):
        with pytest.raises(OperationRefused) as refused:
            await client.call("workspace_files_write", {})
        assert refused.value.code == code
    assert await client.call("workspace_get", {}) == {"schema_version": 1}
