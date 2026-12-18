"""Version control calls fetch the checkout ref and never expose the fence (ARBORA-OPS-R946.1)."""

from __future__ import annotations

import json

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from tests.api._workspace_support import FakeHost, caller, context, refusal, run

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.1")

FENCE = "fence-" + "x" * 12  # sanitizer:ignore - synthetic


def _host(**extra: object) -> FakeHost:
    answers: dict[str, object] = {
        "workspace_checkout_ref": {"checkout_id": "co-1", "fence_token": FENCE},
        "rm_workspace_vcs": {"schema_version": 1, "branch": "main", "clean": True},
    }
    return FakeHost(**{**answers, **extra})


async def test_vcs_calls_fetch_the_checkout_ref_and_never_expose_the_fence_token(
    caplog: pytest.LogCaptureFixture,
) -> None:
    host = _host()
    ctx = context(host, caller("workspace:read", "workspace:write"))
    with caplog.at_level("DEBUG"):
        status = await run(ctx, "workspace.vcs.status", {"workspace_id": "ws-1"})
        staged = await run(
            ctx, "workspace.vcs.stage", {"workspace_id": "ws-1", "paths": ["a.py"]}
        )
    sides = [(side, tool) for side, tool, _ in host.calls]
    assert sides == [
        ("host", "workspace_checkout_ref"),
        ("manager", "rm_workspace_vcs"),
        ("host", "workspace_checkout_ref"),
        ("manager", "rm_workspace_vcs"),
    ]
    first = host.calls[1][2]
    assert (
        first["action"] == "status"
        and first["checkout_id"] == "co-1"
        and first["fence_token"] == FENCE
    )
    assert host.calls[3][2]["action"] == "stage_hunks"
    assert FENCE not in json.dumps([status, staged]) and FENCE not in caplog.text


async def test_a_refused_or_malformed_ref_makes_no_manager_call() -> None:
    for bad in (OperationRefused("WORKSPACE_NOT_FOUND"), {"checkout_id": "co-1"}):
        host = _host(workspace_checkout_ref=bad)
        ctx = context(host, caller("workspace:read"))
        refused = await refusal(
            run(ctx, "workspace.vcs.status", {"workspace_id": "ws-1"})
        )
        assert refused.code in {"WORKSPACE_NOT_FOUND", "RECORD_INVALID"}
        assert [side for side, _, _ in host.calls] == ["host"]


async def test_a_stale_fence_passes_workspace_forbidden_through_without_the_token() -> (
    None
):
    host = _host(rm_workspace_vcs=OperationRefused("WORKSPACE_FORBIDDEN"))
    ctx = context(host, caller("workspace:write"))
    refused = await refusal(
        run(ctx, "workspace.vcs.commit", {"workspace_id": "ws-1", "message": "m"})
    )
    assert refused.code == "WORKSPACE_FORBIDDEN" and FENCE not in json.dumps(
        dict(refused.details)
    )


async def test_an_unset_vcs_server_refuses_configuration_missing_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.ops.workspace_host import FleetWorkspaceHost

    monkeypatch.delenv("ARBORA_WORKSPACE_VCS_SERVER", raising=False)
    with pytest.raises(OperationRefused) as refused:
        await FleetWorkspaceHost(object()).call_manager("rm_workspace_vcs", {})
    assert refused.value.code == "CONFIGURATION_MISSING"
    assert refused.value.details == {"setting": "workspace.vcs_server"}
