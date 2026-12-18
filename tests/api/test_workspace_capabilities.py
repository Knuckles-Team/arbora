"""Workspace capabilities (ARBORA-OPS-R946.6)."""

from __future__ import annotations

import json

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from tests.api._workspace_support import FakeHost, caller, context, refusal, run

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.6")

HOST_RECORD = {
    "schema_version": 1,
    "workspace_id": "ws-1",
    "session_id": "s-1",
    "keybinding_profiles": ["default", "vim"],
    "reserved_shortcuts": ["ctrl+w"],
    "focus_rules": ["terminal-captures-keys"],
    "lsp_version": "3.17",
    "dap_version": "1.65",
    "channel_kinds": ["watch", "terminal"],
    "features": ["search"],
    "max_message_bytes": 1048576,
    "max_file_bytes": 16777216,
    "max_channels": 32,
}


async def test_capabilities_hold_profiles_shortcuts_versions_and_limits_and_no_credential() -> (
    None
):
    host = FakeHost(workspace_capabilities_get=HOST_RECORD)
    ctx = context(host, caller("workspace:read"))
    value = (await run(ctx, "workspace.capabilities.get", {"workspace_id": "ws-1"}))[
        "value"
    ]
    assert value["keybinding_profiles"] == ["default", "vim"]
    assert value["reserved_shortcuts"] == ["ctrl+w"] and value["focus_rules"]
    assert (value["lsp_version"], value["dap_version"]) == ("3.17", "1.65")
    assert value["channel_kinds"] == ["watch", "terminal"]
    assert (
        value["max_message_bytes"],
        value["max_file_bytes"],
        value["max_channels"],
    ) == (1048576, 16777216, 32)
    assert "token" not in json.dumps(value).lower()


async def test_a_feature_the_host_does_not_declare_reads_as_absent() -> None:
    record = {"schema_version": 1, "workspace_id": "ws-1", "session_id": "s-1"}
    ctx = context(FakeHost(workspace_capabilities_get=record), caller("workspace:read"))
    value = (await run(ctx, "workspace.capabilities.get", {"workspace_id": "ws-1"}))[
        "value"
    ]
    assert (
        value["lsp_version"] is None
        and value["channel_kinds"] == []
        and value["max_channels"] is None
    )


async def test_a_credential_field_or_another_workspace_is_refused() -> None:
    ctx = context(
        FakeHost(workspace_capabilities_get={**HOST_RECORD, "api_token": "x"}),
        caller("workspace:read"),
    )
    assert (
        await refusal(run(ctx, "workspace.capabilities.get", {"workspace_id": "ws-1"}))
    ).code == "RECORD_INVALID"
    ctx = context(
        FakeHost(workspace_capabilities_get={**HOST_RECORD, "workspace_id": "ws-2"}),
        caller("workspace:read"),
    )
    assert (
        await refusal(run(ctx, "workspace.capabilities.get", {"workspace_id": "ws-1"}))
    ).code == "RECORD_INVALID"
    ctx = context(
        FakeHost(workspace_capabilities_get=OperationRefused("WORKSPACE_NOT_FOUND")),
        caller("workspace:read"),
    )
    assert (
        await refusal(run(ctx, "workspace.capabilities.get", {"workspace_id": "ws-9"}))
    ).code == "WORKSPACE_NOT_FOUND"


def test_the_retired_workbench_operations_are_gone() -> None:
    from arbora.api.ops.registry_factory import get_registry

    assert not [op.id for op in get_registry() if op.id.startswith("workbench.")]
