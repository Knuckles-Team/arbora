"""The start says when nobody could approve an operation (ARBORA-OPS-R918.15)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.mcp_server.approval_seed import report_missing_approver
from tests.api.approval_support import EngineLeases, approval_check, no_gate


@pytest.mark.spec("ARBORA-OPS-R918.15")
@pytest.mark.parametrize(
    ("people", "warned"),
    [({"kc:owner": ()}, True), ({"kc:owner": ("operator",)}, False)],
)
def test_the_start_names_the_missing_step_when_nobody_can_approve(
    people: dict, warned: bool, caplog: pytest.LogCaptureFixture
) -> None:
    check = approval_check(EngineLeases(lambda: 0), people, gate=no_gate)
    with caplog.at_level("WARNING", logger="arbora.mcp_server.approval_seed"):
        asyncio.run(report_missing_approver("tenant:one", check.host))
    assert bool(caplog.records) is warned
    if warned:
        assert "arbora-identity add-approver" in caplog.text
        assert "approver_absent" in caplog.text


@pytest.mark.spec("ARBORA-HOST-R051.3")
def test_approvers_that_cannot_be_read_stop_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Unreadable:
        async def missing_step(self, _tenant: str) -> None:
            raise OSError("the engine did not answer")

    for approvals in (None, Unreadable()):
        asyncio.run(report_missing_approver("tenant:one", approvals))
    assert "could not be read" in caplog.text
